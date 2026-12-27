#!/usr/bin/env python3
"""Bounds-checked RFNT expansion writer for precomposed Myanmar PUA glyphs.

The writer is format-generic, but its automated self-test uses synthetic RFNT
only. Real game fonts must first pass private metadata feasibility and then be
written to a separate private copy for read-back/audit. This tool never writes
to a supplied source path.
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
from skyward_rfnt_atlas_expansion_probe import build_base


def parse_rfnt(data: bytes):
    if len(data) < 16 or data[:4] != b"RFNT":
        raise ValueError("not an RFNT file")
    if data[4:6] == b"\xfe\xff":
        endian = ">"
    elif data[4:6] == b"\xff\xfe":
        endian = "<"
    else:
        raise ValueError("unsupported RFNT byte order")
    magic, bom, version, declared, header_size, count = struct.unpack_from(
        endian + "4sHHIHH", data, 0
    )
    if declared != len(data) or header_size < 16 or header_size > len(data):
        raise ValueError("invalid RFNT header bounds")
    if count < 2 or count > 4096:
        raise ValueError("unreasonable RFNT section count")
    sections = []
    pos = header_size
    for index in range(count):
        if pos + 8 > len(data):
            raise ValueError("truncated RFNT section header")
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError(f"invalid RFNT section bounds at index {index}")
        sections.append({"tag": tag, "payload": bytearray(data[pos + 8:pos + size])})
        pos += size
    if pos != len(data):
        raise ValueError("unaccounted bytes after RFNT sections")
    return endian, bom, version, bytearray(data[:header_size]), sections


def make_section(tag: bytes, payload: bytes, endian: str) -> bytes:
    padding = (-len(payload)) % 4
    payload = payload + bytes(padding)
    return struct.pack(endian + "4sI", tag, 8 + len(payload)) + payload


def serialize_rfnt(endian: str, bom: int, version: int, header: bytearray,
                   sections: list[dict], sheet_rel: int) -> bytes:
    tags = [item["tag"] for item in sections]
    if tags.count(b"FINF") != 1 or tags.count(b"TGLP") != 1:
        raise ValueError("RFNT requires exactly one FINF and one TGLP")
    starts = []
    cursor = len(header)
    for item in sections:
        starts.append(cursor)
        cursor += len(make_section(item["tag"], bytes(item["payload"]), endian))
    indexes = {tag: [i for i, value in enumerate(tags) if value == tag]
               for tag in (b"FINF", b"TGLP", b"CWDH", b"CMAP")}
    finf = sections[indexes[b"FINF"][0]]["payload"]
    if len(finf) < 24:
        raise ValueError("FINF payload too short for absolute pointers")

    def first_ptr(tag: bytes) -> int:
        return starts[indexes[tag][0]] + 8 if indexes[tag] else 0

    struct.pack_into(endian + "III", finf, 8,
                     first_ptr(b"TGLP"), first_ptr(b"CWDH"), first_ptr(b"CMAP"))

    for tag, field in ((b"CWDH", 4), (b"CMAP", 8)):
        chain = indexes[tag]
        for order, index in enumerate(chain):
            payload = sections[index]["payload"]
            if len(payload) < field + 4:
                raise ValueError(f"{tag.decode()} payload too short for next pointer")
            target = starts[chain[order + 1]] + 8 if order + 1 < len(chain) else 0
            struct.pack_into(endian + "I", payload, field, target)

    tglp_index = indexes[b"TGLP"][0]
    tglp = sections[tglp_index]["payload"]
    if len(tglp) < 24 or not 24 <= sheet_rel <= len(tglp):
        raise ValueError("invalid TGLP sheet data relative offset")
    struct.pack_into(endian + "I", tglp, 20, starts[tglp_index] + 8 + sheet_rel)

    body = b"".join(make_section(item["tag"], bytes(item["payload"]), endian)
                    for item in sections)
    out_header = bytearray(header)
    struct.pack_into(endian + "4sHHIHH", out_header, 0, b"RFNT", bom, version,
                     len(out_header) + len(body), len(out_header), len(sections))
    return bytes(out_header) + body


def game_glyph_index(data: bytes, codepoint: int) -> int | None:
    """Look a character up the way NW4R ResFontBase::FindGlyphIndex does.

    Only the first CMAP block in the FINF chain whose range covers the character is
    searched; a miss there is final, and the game draws its substitute glyph.
    """
    endian = parse_rfnt(data)[0]
    header_size = struct.unpack_from(endian + "H", data, 12)[0]
    pointer = struct.unpack_from(endian + "I", data, header_size + 0x18)[0]
    seen = set()
    while pointer:
        if pointer in seen or pointer + 12 > len(data):
            raise ValueError("broken CMAP chain")
        seen.add(pointer)
        begin, end, method, _, following = struct.unpack_from(endian + "HHHHI", data, pointer)
        info = pointer + 12
        if begin <= codepoint <= end:
            if method == 0:
                glyph = struct.unpack_from(endian + "H", data, info)[0] + codepoint - begin
            elif method == 1:
                glyph = struct.unpack_from(endian + "H", data, info + 2 * (codepoint - begin))[0]
            else:
                count = struct.unpack_from(endian + "H", data, info)[0]
                flat = struct.unpack_from(f"{endian}{count * 2}H", data, info + 2)
                glyph = dict(zip(flat[::2], flat[1::2])).get(codepoint, 0xFFFF)
            return None if glyph == 0xFFFF else glyph
        pointer = following
    return None


def expand_font(data: bytes, new_sheets: list[bytes], metrics: list[dict],
                pua_start: int = 0xE000) -> tuple[bytes, dict]:
    if not new_sheets or not metrics:
        raise ValueError("new atlas sheets and glyph metrics are required")
    if not 0 <= pua_start <= 0xFFFF or pua_start + len(metrics) - 1 > 0xFFFF:
        raise ValueError("PUA codepoint range exceeds BMP")
    endian, bom, version, header, sections = parse_rfnt(data)
    meta = inspect_font(data, "source-rfnt")
    ptrs = audit_pointers(data, "source-rfnt")
    if not ptrs["all_pointer_checks_pass"]:
        raise ValueError("source RFNT pointer audit failed")
    if meta["invalid_glyph_index_count"]:
        raise ValueError("source RFNT has invalid CMAP glyph indices")
    if meta["glyph_atlas"]["sheet_format_name"] != "I4":
        raise ValueError("only I4 atlas expansion is currently supported")
    if not all(value is True for value in meta["glyph_atlas"]["validation"].values()):
        raise ValueError("source TGLP atlas geometry validation failed")

    # Reject PUA overlaps in every existing CMAP table and retain the real TGLP offset.
    pua_end = pua_start + len(metrics) - 1
    _, _, _, _, header_size, section_count = struct.unpack_from(endian + "4sHHIHH", data, 0)
    pos = header_size
    old_tglp_start = None
    for _ in range(section_count):
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if tag == b"TGLP":
            old_tglp_start = pos
        if tag == b"CMAP":
            begin, end, method = struct.unpack_from(endian + "HHH", data, pos + 8)
            if method in (0, 1):
                if max(begin, pua_start) <= min(end, pua_end):
                    raise ValueError("requested PUA range overlaps an existing CMAP section")
            elif method == 2:
                if size < 22:
                    raise ValueError("truncated scan CMAP while checking PUA overlap")
                entry_count = struct.unpack_from(endian + "H", data, pos + 0x14)[0]
                if 0x16 + entry_count * 4 > size:
                    raise ValueError("scan CMAP entries exceed section while checking PUA overlap")
                pairs = struct.unpack_from(endian + f"{entry_count * 2}H", data, pos + 0x16)
                if any(pua_start <= pairs[i] <= pua_end for i in range(0, len(pairs), 2)):
                    raise ValueError("requested PUA range overlaps an existing scan CMAP entry")
            else:
                raise ValueError(f"unsupported CMAP method while checking PUA overlap: {method}")
        pos += size
    if old_tglp_start is None:
        raise ValueError("TGLP section not found")

    tglp_index = next(i for i, item in enumerate(sections) if item["tag"] == b"TGLP")
    tglp = sections[tglp_index]["payload"]
    cell_width, cell_height = struct.unpack_from(endian + "BB", tglp, 0)
    sheet_size, old_sheet_count, sheet_format = struct.unpack_from(endian + "IHH", tglp, 4)
    cells_per_row, cells_per_column, sheet_width, sheet_height = struct.unpack_from(
        endian + "HHHH", tglp, 12
    )
    cells_per_sheet = cells_per_row * cells_per_column
    old_capacity = old_sheet_count * cells_per_sheet
    if old_capacity + len(metrics) > 0x10000:
        raise ValueError("expanded glyph indices exceed 16-bit CMAP capacity")
    if any(len(sheet) != sheet_size for sheet in new_sheets):
        raise ValueError("new I4 sheet byte length does not match TGLP sheet_size")
    needed_sheets = (len(metrics) + cells_per_sheet - 1) // cells_per_sheet
    if len(new_sheets) < needed_sheets:
        raise ValueError("not enough new atlas sheets for the requested glyphs")
    if old_sheet_count + len(new_sheets) > 0xFFFF:
        raise ValueError("expanded TGLP sheet count exceeds 16-bit limit")

    old_sheet_ptr = struct.unpack_from(endian + "I", tglp, 20)[0]
    sheet_rel = old_sheet_ptr - old_tglp_start - 8
    if sheet_rel < 24:
        raise ValueError("TGLP sheet pointer overlaps its header")
    old_sheet_bytes = sheet_size * old_sheet_count
    old_sheet_end = sheet_rel + old_sheet_bytes
    if old_sheet_end > len(tglp):
        raise ValueError("existing TGLP sheet data exceeds section payload")
    tglp[sheet_rel:old_sheet_end] = bytes(tglp[sheet_rel:old_sheet_end]) + b"".join(new_sheets)
    struct.pack_into(endian + "H", tglp, 8, old_sheet_count + len(new_sheets))

    expected_base = old_capacity
    if [row.get("glyph_index") for row in metrics] != list(
        range(expected_base, expected_base + len(metrics))
    ):
        raise ValueError("glyph metric indices must be contiguous from the old atlas capacity")
    metric_blob = bytearray()
    for row in metrics:
        left, width, advance = row.get("left"), row.get("glyph_width"), row.get("char_width")
        if not isinstance(left, int) or not -128 <= left <= 127:
            raise ValueError("CWDH left bearing outside signed-byte range")
        if not isinstance(width, int) or not 0 <= width <= 255:
            raise ValueError("CWDH glyph width outside byte range")
        if not isinstance(advance, int) or not 0 <= advance <= 255:
            raise ValueError("CWDH character width outside byte range")
        metric_blob.extend(struct.pack("bBB", left, width, advance))
    max_advance = max(row["char_width"] for row in metrics)
    if max_advance > 255:
        raise ValueError("maximum character advance exceeds TGLP byte range")
    tglp[3] = max(tglp[3], max_advance)
    new_cwdh = struct.pack(endian + "HHI", expected_base,
                           expected_base + len(metrics) - 1, 0) + bytes(metric_blob)
    new_cmap = struct.pack(endian + "HHHHIH", pua_start, pua_end, 0, 0, 0,
                           expected_base)
    sections.append({"tag": b"CWDH", "payload": bytearray(new_cwdh)})
    # Head of the chain: the game stops at the first block whose range covers a character.
    first_cmap = next((i for i, item in enumerate(sections) if item["tag"] == b"CMAP"), len(sections))
    sections.insert(first_cmap, {"tag": b"CMAP", "payload": bytearray(new_cmap)})

    rebuilt = serialize_rfnt(endian, bom, version, header, sections, sheet_rel)
    after = inspect_font(rebuilt, "expanded-rfnt")
    after_pointers = audit_pointers(rebuilt, "expanded-rfnt")
    if not after_pointers["all_pointer_checks_pass"]:
        raise AssertionError(after_pointers["checks"])
    if after["invalid_glyph_index_count"]:
        raise AssertionError("expanded RFNT has invalid glyph indices")
    if after["glyph_atlas"]["sheet_count"] != old_sheet_count + len(new_sheets):
        raise AssertionError("expanded TGLP sheet count read-back mismatch")
    if after["glyph_atlas"]["glyph_capacity"] < old_capacity + len(metrics):
        raise AssertionError("expanded atlas capacity is insufficient")
    if not all(value is True for value in after["glyph_atlas"]["validation"].values()):
        raise AssertionError(after["glyph_atlas"]["validation"])
    mapped = {row["codepoint"]: row["glyph_index"] for row in after["myanmar_mappings"]}
    for offset in range(len(metrics)):
        cp = f"U+{pua_start + offset:04X}"
        if mapped.get(cp) == expected_base + offset:
            continue
        # The coverage inspector exposes only Myanmar ranges; PUA mapping is
        # verified directly from the new CMAP section below.
    pua_check = []
    for item in sections:
        if item["tag"] != b"CMAP":
            continue
        payload = item["payload"]
        begin, end, method = struct.unpack_from(endian + "HHH", payload, 0)
        if method == 0 and begin == pua_start and end == pua_end:
            base = struct.unpack_from(endian + "H", payload, 12)[0]
            pua_check = [base + cp - begin for cp in range(begin, end + 1)]
            break
    if pua_check != list(range(expected_base, expected_base + len(metrics))):
        raise AssertionError("PUA CMAP read-back mismatch")
    return rebuilt, {
        "old_glyph_capacity": old_capacity,
        "new_glyph_capacity": after["glyph_atlas"]["glyph_capacity"],
        "old_sheet_count": old_sheet_count,
        "new_sheet_count": after["glyph_atlas"]["sheet_count"],
        "added_sheet_count": len(new_sheets),
        "glyph_count": len(metrics),
        "glyph_base": expected_base,
        "pua_start": f"U+{pua_start:04X}",
        "pua_end": f"U+{pua_end:04X}",
        "pointer_checks_pass": after_pointers["all_pointer_checks_pass"],
        "atlas_validation": after["glyph_atlas"]["validation"],
    }


def self_test():
    base = build_base()
    meta = inspect_font(base, "synthetic-base")
    atlas = meta["glyph_atlas"]
    cells_per_sheet = atlas["cells_per_row"] * atlas["cells_per_column"]
    sheet_size = atlas["sheet_size_bytes"]
    metrics = [
        {"glyph_index": meta["glyph_atlas"]["glyph_capacity"] + i,
         "left": 0, "glyph_width": 8, "char_width": 8}
        for i in range(10)
    ]
    new_sheets = [bytes(sheet_size) for _ in range((len(metrics) + cells_per_sheet - 1) // cells_per_sheet)]
    expanded, report = expand_font(base, new_sheets, metrics)
    assert report["glyph_count"] == 10
    assert report["added_sheet_count"] == 3
    assert report["pua_start"] == "U+E000" and report["pua_end"] == "U+E009"
    assert report["pointer_checks_pass"]
    # Reject an overlapping PUA range and a bad sheet length.
    for args in ((base, new_sheets, metrics, 0x1000),
                 (base, [b"bad"], metrics, 0xE000)):
        try:
            expand_font(*args)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid RFNT expansion request accepted")
    # Retail fonts can end in a scan block spanning every codepoint; the new block must still be reached.
    endian, bom, version, header, sections = parse_rfnt(base)
    scan = struct.pack(">HHHHIHHH", 0, 0xFFFF, 2, 0, 0, 1, 0x41, 1)
    sections.append({"tag": b"CMAP", "payload": bytearray(scan)})
    tglp = next(item["payload"] for item in sections if item["tag"] == b"TGLP")
    pos = len(header)
    for item in parse_rfnt(base)[4]:
        if item["tag"] == b"TGLP":
            break
        pos += 8 + len(item["payload"])
    sheet_rel = struct.unpack_from(">I", tglp, 20)[0] - pos - 8
    catch_all = serialize_rfnt(endian, bom, version, header, sections, sheet_rel)
    before = game_glyph_index(catch_all, 0x41)
    expanded, report = expand_font(catch_all, new_sheets, metrics)
    assert game_glyph_index(expanded, 0xE000) == report["glyph_base"], "game cannot reach the new glyphs"
    assert game_glyph_index(expanded, 0xE009) == report["glyph_base"] + 9
    assert game_glyph_index(expanded, 0x41) == before == 1
    assert game_glyph_index(expanded, 0x1000) == game_glyph_index(base, 0x1000)
    print("RFNT_REAL_EXPANDER_SYNTHETIC_SELF_TEST=PASS")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--input", type=Path)
    ap.add_argument("--sheets-dir", type=Path)
    ap.add_argument("--metrics", type=Path)
    ap.add_argument("--output", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--pua-start", type=lambda x: int(x, 0), default=0xE000)
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.input, args.sheets_dir, args.metrics, args.output, args.report)):
        ap.error("--input, --sheets-dir, --metrics, --output and --report are required")
    metric_doc = json.loads(args.metrics.read_text(encoding="utf-8"))
    metrics = metric_doc.get("entries", [])
    sheets = [p.read_bytes() for p in sorted(args.sheets_dir.glob("sheet-*.i4"))]
    source = args.input.read_bytes()
    output, report = expand_font(source, sheets, metrics, args.pua_start)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(output)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
