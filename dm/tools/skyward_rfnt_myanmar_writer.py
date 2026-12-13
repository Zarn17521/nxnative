#!/usr/bin/env python3
"""Private RFNT PUA-atlas writer with strict structural read-back.

This writer consumes externally rasterized GX I4 sheets and a private PUA map.
It is not invoked against real game fonts until the real-font metadata and
renderer-compatibility gates have passed. CI self-tests use synthetic fonts only.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_pointer_audit import audit as audit_pointers
from skyward_rfnt_atlas_slots import audit as audit_slots
from skyward_rfnt_atlas_expansion_probe import build_base

HEADER_SIZE = 16


def endian_of(data: bytes) -> str:
    if data[4:6] == b"\xfe\xff":
        return ">"
    if data[4:6] == b"\xff\xfe":
        return "<"
    raise ValueError("unsupported RFNT byte-order marker")


def extract_sections(data: bytes) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    if len(data) < HEADER_SIZE or data[:4] != b"RFNT":
        raise ValueError("not an RFNT file")
    endian = endian_of(data)
    magic, bom, version, declared, header_size, count = struct.unpack_from(endian + "4sHHIHH", data, 0)
    if declared != len(data) or header_size < HEADER_SIZE or header_size > len(data):
        raise ValueError("invalid RFNT header bounds")
    sections = []
    pos = header_size
    for _ in range(count):
        if pos + 8 > len(data):
            raise ValueError("truncated RFNT section header")
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError("invalid RFNT section bounds")
        sections.append((tag, data[pos + 8:pos + size]))
        pos += size
    if pos != len(data):
        raise ValueError("unaccounted bytes after RFNT sections")
    return data[:header_size], sections


def serialize(header_prefix: bytes, sections: list[tuple[bytes, bytes]], endian: str) -> bytes:
    if not sections:
        raise ValueError("RFNT requires sections")
    body = bytearray()
    for tag, payload in sections:
        if len(tag) != 4:
            raise ValueError("RFNT section tag must be four bytes")
        size = 8 + len(payload)
        body.extend(struct.pack(endian + "4sI", tag, size))
        body.extend(payload)
    header = bytearray(header_prefix)
    struct.pack_into(endian + "I", header, 8, len(header) + len(body))
    struct.pack_into(endian + "H", header, 14, len(sections))
    return bytes(header) + bytes(body)


def relocate(sections: list[tuple[bytes, bytes]], endian: str) -> bytes:
    """Rebuild FINF, CWDH/CMAP chains, and TGLP sheet absolute pointers."""
    items = [(tag, bytearray(payload)) for tag, payload in sections]
    starts = []
    cursor = HEADER_SIZE
    for tag, payload in items:
        starts.append(cursor)
        cursor += 8 + len(payload)
    by_tag = {tag: [i for i, item in enumerate(items) if item[0] == tag]
              for tag in (b"FINF", b"TGLP", b"CWDH", b"CMAP")}
    if len(by_tag[b"FINF"]) != 1 or len(by_tag[b"TGLP"]) != 1:
        raise ValueError("exactly one FINF and one TGLP section are required")
    finf_index = by_tag[b"FINF"][0]
    finf = items[finf_index][1]
    if len(finf) < 24:
        raise ValueError("FINF payload is too short for absolute pointers")

    def first(tag: bytes) -> int:
        return starts[by_tag[tag][0]] + 8 if by_tag[tag] else 0

    struct.pack_into(endian + "III", finf, 8,
                     first(b"TGLP"), first(b"CWDH"), first(b"CMAP"))

    for tag, field in ((b"CWDH", 4), (b"CMAP", 8)):
        indexes = by_tag[tag]
        for position, index in enumerate(indexes):
            payload = items[index][1]
            if len(payload) < field + 4:
                raise ValueError(f"{tag.decode()} payload too short for chain link")
            target = starts[indexes[position + 1]] + 8 if position + 1 < len(indexes) else 0
            struct.pack_into(endian + "I", payload, field, target)

    tglp_index = by_tag[b"TGLP"][0]
    tglp = items[tglp_index][1]
    if len(tglp) < 24:
        raise ValueError("TGLP payload is too short")
    sheet_relative = struct.unpack_from(endian + "I", tglp, 20)[0]
    # relocate() receives a payload-relative sheet offset in this field.
    if sheet_relative < 24 or sheet_relative >= len(tglp):
        raise ValueError("TGLP sheet data relative offset outside payload")
    struct.pack_into(endian + "I", tglp, 20, starts[tglp_index] + 8 + sheet_relative)
    return serialize_from_items(items, endian)


def serialize_from_items(items: list[tuple[bytes, bytearray]], endian: str) -> bytes:
    # All supported RFNT files use the standard 16-byte header. Preserve version/BOM.
    body = bytearray()
    for tag, payload in items:
        body.extend(struct.pack(endian + "4sI", tag, 8 + len(payload)))
        body.extend(payload)
    total = HEADER_SIZE + len(body)
    first_tag = items[0][0]
    del first_tag
    # RFNT header is assembled by caller-independent standard fields.
    # Version and BOM are preserved through module-level context below.
    raise RuntimeError("internal serializer context missing")


def _serialize_with_header(header_prefix: bytes, items: list[tuple[bytes, bytearray]], endian: str) -> bytes:
    return serialize(header_prefix, [(tag, bytes(payload)) for tag, payload in items], endian)


def expand_font(data: bytes, pua_mapping: dict, sheet_blobs: list[bytes],
                metrics: tuple[int, int, int] | None = None) -> bytes:
    header_prefix, sections = extract_sections(data)
    endian = endian_of(data)
    meta = inspect_font(data, "input")
    pointers = audit_pointers(data, "input")
    atlas = meta["glyph_atlas"]
    if not pointers.get("all_pointer_checks_pass"):
        raise ValueError("source RFNT pointer audit did not pass")
    if meta.get("invalid_glyph_index_count") != 0:
        raise ValueError("source RFNT has invalid glyph indices")
    if atlas.get("sheet_format_name") != "I4":
        raise ValueError("only validated GX I4 source atlases are supported")
    if not all(value is True for value in atlas.get("validation", {}).values()):
        raise ValueError("source TGLP geometry is not fully validated")
    entries = pua_mapping.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("PUA mapping has no entries")
    codepoints = [entry.get("codepoint") for entry in entries]
    expected = list(range(0xE000, 0xE000 + len(entries)))
    if codepoints != expected:
        raise ValueError("PUA entries must be contiguous and ordered from U+E000")
    if len(entries) > 0x1900:
        raise ValueError("PUA mapping exceeds BMP Private Use Area capacity")

    cell_count = atlas["cells_per_row"] * atlas["cells_per_column"]
    old_sheets = atlas["sheet_count"]
    old_capacity = atlas["glyph_capacity"]
    add_sheets = (len(entries) + cell_count - 1) // cell_count
    new_sheets = old_sheets + add_sheets
    new_capacity = new_sheets * cell_count
    if new_capacity > 0xFFFF:
        raise ValueError("expanded glyph capacity exceeds 16-bit glyph-index range")
    sheet_size = atlas["sheet_size_bytes"]
    if len(sheet_blobs) != add_sheets or any(len(blob) != sheet_size for blob in sheet_blobs):
        raise ValueError("provided GX I4 sheet count/size does not match TGLP geometry")
    if metrics is None:
        cell_width = atlas["cell_width"]
        metrics = (0, cell_width, cell_width)
    if any(not 0 <= value <= 255 for value in metrics):
        raise ValueError("CWDH metric values must fit in one byte")

    changed = []
    tglp_seen = False
    for tag, payload in sections:
        payload = bytearray(payload)
        if tag == b"TGLP":
            if tglp_seen:
                raise ValueError("multiple TGLP sections are unsupported")
            tglp_seen = True
            sheet_relative = struct.unpack_from(endian + "I", payload, 20)[0]
            absolute_ptr = struct.unpack_from(endian + "I", data,
                next(pos for pos in _section_offsets(data) if data[pos:pos+4] == b"TGLP") + 28)[0]
            tglp_start = next(pos for pos in _section_offsets(data) if data[pos:pos+4] == b"TGLP")
            relative = absolute_ptr - (tglp_start + 8)
            if relative < 24 or relative + old_sheets * sheet_size > len(payload):
                raise ValueError("TGLP sheet data bounds are invalid")
            insert_at = relative + old_sheets * sheet_size
            payload[insert_at:insert_at] = b"".join(sheet_blobs)
            struct.pack_into(endian + "H", payload, 8, new_sheets)
            # Relocation helper expects a payload-relative pointer until final serialization.
            struct.pack_into(endian + "I", payload, 20, relative)
        changed.append((tag, bytes(payload)))
    if not tglp_seen:
        raise ValueError("TGLP section missing")

    # Append a dedicated width-metric range for every allocated PUA glyph slot.
    first_new = old_capacity
    last_new = new_capacity - 1
    metric_payload = struct.pack(endian + "HHI", first_new, last_new, 0)
    metric_payload += bytes(metrics) * (last_new - first_new + 1)
    changed.append((b"CWDH", metric_payload))

    # Add one direct CMAP for the contiguous PUA range, mapping to appended glyph slots.
    pua_payload = struct.pack(endian + "HHHHIH",
                              0xE000, 0xE000 + len(entries) - 1,
                              0, 0, 0, old_capacity)
    changed.append((b"CMAP", pua_payload))

    items = [(tag, bytearray(payload)) for tag, payload in changed]
    starts = []
    cursor = len(header_prefix)
    for tag, payload in items:
        starts.append(cursor)
        cursor += 8 + len(payload)
    by_tag = {tag: [i for i, item in enumerate(items) if item[0] == tag]
              for tag in (b"FINF", b"TGLP", b"CWDH", b"CMAP")}
    if len(by_tag[b"FINF"]) != 1 or len(by_tag[b"TGLP"]) != 1:
        raise ValueError("RFNT must contain one FINF and one TGLP")
    finf = items[by_tag[b"FINF"][0]][1]
    if len(finf) < 24:
        raise ValueError("FINF pointer fields truncated")
    def first_ptr(tag):
        return starts[by_tag[tag][0]] + 8 if by_tag[tag] else 0
    struct.pack_into(endian + "III", finf, 8,
                     first_ptr(b"TGLP"), first_ptr(b"CWDH"), first_ptr(b"CMAP"))
    for tag, field in ((b"CWDH", 4), (b"CMAP", 8)):
        indexes = by_tag[tag]
        for n, idx in enumerate(indexes):
            payload = items[idx][1]
            if len(payload) < field + 4:
                raise ValueError(f"{tag.decode()} link field truncated")
            target = starts[indexes[n + 1]] + 8 if n + 1 < len(indexes) else 0
            struct.pack_into(endian + "I", payload, field, target)
    tglp_index = by_tag[b"TGLP"][0]
    tglp = items[tglp_index][1]
    sheet_relative = struct.unpack_from(endian + "I", tglp, 20)[0]
    struct.pack_into(endian + "I", tglp, 20, starts[tglp_index] + 8 + sheet_relative)

    output = bytearray(header_prefix)
    body = bytearray()
    for tag, payload in items:
        body.extend(struct.pack(endian + "4sI", tag, 8 + len(payload)))
        body.extend(payload)
    output.extend(body)
    struct.pack_into(endian + "I", output, 8, len(output))
    struct.pack_into(endian + "H", output, 14, len(items))

    rebuilt = bytes(output)
    check = inspect_font(rebuilt, "expanded")
    check_pointers = audit_pointers(rebuilt, "expanded")
    if not check_pointers.get("all_pointer_checks_pass"):
        raise ValueError("expanded RFNT pointer read-back failed")
    if check.get("invalid_glyph_index_count") != 0:
        raise ValueError("expanded RFNT contains invalid glyph indices")
    if check["glyph_atlas"]["sheet_count"] != new_sheets:
        raise ValueError("expanded TGLP sheet count read-back mismatch")
    if not all(value is True for value in check["glyph_atlas"]["validation"].values()):
        raise ValueError("expanded TGLP geometry read-back failed")
    actual = {x["codepoint"]: x["glyph_index"] for x in check["myanmar_mappings"]}
    for i in range(len(entries)):
        cp = f"U+{0xE000+i:04X}"
        if actual.get(cp) != old_capacity + i:
            raise ValueError(f"PUA CMAP read-back mismatch at {cp}")
    if not all(any(r["first_glyph"] <= g <= r["last_glyph"]
                   for r in check["width_metric_ranges"])
               for g in range(old_capacity, new_capacity)):
        raise ValueError("new glyph CWDH metrics read-back incomplete")
    return rebuilt


def _section_offsets(data: bytes) -> list[int]:
    endian = endian_of(data)
    header_size = struct.unpack_from(endian + "H", data, 12)[0]
    count = struct.unpack_from(endian + "H", data, 14)[0]
    offsets, pos = [], header_size
    for _ in range(count):
        offsets.append(pos)
        size = struct.unpack_from(endian + "I", data, pos + 4)[0]
        pos += size
    return offsets


def self_test() -> None:
    base = build_base()
    meta = inspect_font(base, "synthetic-base")
    sheet_size = meta["glyph_atlas"]["sheet_size_bytes"]
    pua = {"entries": [{"codepoint": 0xE000 + i} for i in range(5)]}
    sheets = [bytes([0x11]) * sheet_size]
    result = expand_font(base, pua, sheets)
    parsed = inspect_font(result, "synthetic-expanded")
    assert parsed["glyph_atlas"]["sheet_count"] == 3
    assert parsed["glyph_atlas"]["glyph_capacity"] == 12
    assert parsed["invalid_glyph_index_count"] == 0
    assert audit_pointers(result)["all_pointer_checks_pass"]
    assert parsed["myanmar_codepoint_count"] == 0
    cmap = {x["codepoint"]: x["glyph_index"] for x in parsed["myanmar_mappings"]}
    # The coverage parser exposes Myanmar ranges only; PUA mapping is checked from CMAP below.
    endian = endian_of(result)
    pua_section = next(pos for pos in _section_offsets(result) if result[pos:pos+4] == b"CMAP" and
                       struct.unpack_from(endian + "H", result, pos+8)[0] == 0xE000)
    assert struct.unpack_from(endian + "H", result, pua_section + 20)[0] == 8
    slots = audit_slots(result)
    assert slots["atlas_capacity"] == 12
    print("SKYWARD_RFNT_MYANMAR_WRITER_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--input", type=Path)
    ap.add_argument("--mapping", type=Path)
    ap.add_argument("--sheets-dir", type=Path)
    ap.add_argument("--output", type=Path)
    ap.add_argument("--metrics", default=None, help="comma-separated left,width,advance bytes")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.input, args.mapping, args.sheets_dir, args.output)):
        ap.error("--input, --mapping, --sheets-dir and --output are required")
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    sheet_files = sorted(args.sheets_dir.glob("sheet-*.i4"))
    sheet_blobs = [path.read_bytes() for path in sheet_files]
    metrics = tuple(int(x) for x in args.metrics.split(",")) if args.metrics else None
    if metrics is not None and len(metrics) != 3:
        ap.error("--metrics must contain left,width,advance")
    output = expand_font(args.input.read_bytes(), mapping, sheet_blobs, metrics)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(output)
    print(json.dumps({"status": "PASS", "input_bytes": args.input.stat().st_size,
                      "output_bytes": len(output), "private_output": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
