#!/usr/bin/env python3
"""Synthetic-only RFNT atlas expansion and Private Use Area mapping probe.

No game font, atlas pixels, RomFS, or proprietary asset is read or modified.
The probe models adding whole I4 sheets and mapping pre-shaped grapheme slots
through a contiguous Unicode Private Use Area range.
"""
from __future__ import annotations

import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_synthetic_writer_probe import (
    HEADER, SECTION, make_section, extract_sections, serialize_rfnt,
)
from skyward_rfnt_pointer_audit import audit as audit_pointers


def serialize_with_relocated_pointers(sections: list[tuple[bytes, bytes]], tglp_sheet_relative: int = 32) -> bytes:
    """Serialize RFNT and rebuild every FINF/chain/TGLP absolute pointer."""
    payloads = [(tag, bytearray(payload)) for tag, payload in sections]
    starts = []
    cursor = HEADER.size
    for tag, payload in payloads:
        starts.append(cursor)
        cursor += len(make_section(tag, bytes(payload)))
    by_tag = {tag: [i for i, item in enumerate(payloads) if item[0] == tag]
              for tag in (b"FINF", b"TGLP", b"CWDH", b"CMAP")}
    if len(by_tag[b"FINF"]) != 1 or len(by_tag[b"TGLP"]) != 1:
        raise ValueError("exactly one FINF and TGLP section is required")
    finf = payloads[by_tag[b"FINF"][0]][1]
    if len(finf) < 24:
        raise ValueError("FINF payload too short for pointer fields")
    def first_ptr(tag: bytes) -> int:
        return starts[by_tag[tag][0]] + 8 if by_tag[tag] else 0
    struct.pack_into(">III", finf, 8, first_ptr(b"TGLP"), first_ptr(b"CWDH"), first_ptr(b"CMAP"))
    for tag, field in ((b"CWDH", 4), (b"CMAP", 8)):
        indexes = by_tag[tag]
        for order, index in enumerate(indexes):
            payload = payloads[index][1]
            if len(payload) < field + 4:
                raise ValueError(f"{tag.decode()} payload too short for chain pointer")
            target = starts[indexes[order + 1]] + 8 if order + 1 < len(indexes) else 0
            struct.pack_into(">I", payload, field, target)
    tglp_index = by_tag[b"TGLP"][0]
    tglp = payloads[tglp_index][1]
    if len(tglp) < 24 or tglp_sheet_relative < 32 or tglp_sheet_relative > 0xFFFFFFFF:
        raise ValueError("invalid TGLP sheet-relative offset")
    struct.pack_into(">I", tglp, 20, starts[tglp_index] + tglp_sheet_relative)
    rebuilt = serialize_rfnt([(tag, bytes(payload)) for tag, payload in payloads])
    result = audit_pointers(rebuilt, "synthetic-relocated-rfnt")
    if not result["all_pointer_checks_pass"]:
        raise AssertionError(result["checks"])
    return rebuilt


def build_base() -> bytes:
    finf = bytearray(24)
    finf[7] = 1
    finf_section = make_section(b"FINF", bytes(finf))
    tglp_start = HEADER.size + len(finf_section)
    # Two synthetic 16x16 I4 sheets, each holding four 8x8 cells.
    sheet_count, sheet_size = 2, 128
    tglp = bytearray(24 + sheet_count * sheet_size)
    struct.pack_into(">4B", tglp, 0, 8, 8, 6, 8)
    struct.pack_into(">IHHHHHHI", tglp, 4, sheet_size, sheet_count, 0,
                     2, 2, 16, 16, tglp_start + 32)
    tglp_section = make_section(b"TGLP", bytes(tglp))
    cwdh = struct.pack(">HHI", 0, 3, 0) + bytes(8) + bytes([8, 0, 8] * 4)
    cmap = struct.pack(">HHHHIH", 0x1000, 0x1003, 0, 0, 0, 0)
    return serialize_with_relocated_pointers([
        (b"FINF", bytes(finf)),
        (b"TGLP", bytes(tglp)),
        (b"CWDH", cwdh),
        (b"CMAP", cmap),
    ])


def read_pua_map(data: bytes) -> dict[str, int]:
    result = {}
    for tag, payload in extract_sections(data):
        if tag != b"CMAP":
            continue
        begin, end, method = struct.unpack_from(">HHH", payload, 0)
        if method == 0:
            base = struct.unpack_from(">H", payload, 12)[0]
            for cp in range(begin, end + 1):
                if 0xE000 <= cp < 0xF900:
                    result[f"U+{cp:04X}"] = base + cp - begin
    return result


def expand_for_pua(data: bytes, cluster_count: int) -> bytes:
    if not 1 <= cluster_count <= 0x1900:
        raise ValueError("cluster_count must fit in BMP Private Use Area")
    sections = extract_sections(data)
    expanded = []
    seen = set()
    old_capacity = None
    new_capacity = None
    for tag, payload in sections:
        payload = bytearray(payload)
        if tag == b"TGLP":
            cells_per_sheet = struct.unpack_from(">HH", payload, 12)
            cells_per_sheet = cells_per_sheet[0] * cells_per_sheet[1]
            old_sheets = struct.unpack_from(">H", payload, 8)[0]
            old_capacity = old_sheets * cells_per_sheet
            needed = old_capacity + cluster_count
            new_sheets = (needed + cells_per_sheet - 1) // cells_per_sheet
            sheet_size = struct.unpack_from(">I", payload, 4)[0]
            payload[8:10] = struct.pack(">H", new_sheets)
            payload.extend(bytes((new_sheets - old_sheets) * sheet_size))
            new_capacity = new_sheets * cells_per_sheet
            seen.add(b"TGLP")
        elif tag == b"CWDH":
            first, last = struct.unpack_from(">HH", payload, 0)
            if first != 0 or last != 3:
                raise ValueError("unexpected base CWDH range")
            if old_capacity is None:
                raise ValueError("TGLP must precede CWDH for capacity calculation")
            new_last = old_capacity + cluster_count - 1
            missing_metrics = new_last - last
            struct.pack_into(">H", payload, 2, new_last)
            payload.extend(bytes([8, 0, 8] * missing_metrics))
            seen.add(b"CWDH")
        elif tag == b"CMAP":
            expanded.append((tag, bytes(payload)))
            pua_begin = 0xE000
            pua_end = pua_begin + cluster_count - 1
            if old_capacity is None:
                raise ValueError("TGLP must precede CMAP for glyph allocation")
            pua_map = struct.pack(">HHHHIH", pua_begin, pua_end, 0, 0, 0, old_capacity)
            expanded.append((b"CMAP", pua_map))
            seen.add(b"CMAP")
            continue
        expanded.append((tag, bytes(payload)))
    if seen != {b"TGLP", b"CWDH", b"CMAP"}:
        raise ValueError("base RFNT missing required sections")
    rebuilt = serialize_with_relocated_pointers(expanded, tglp_sheet_relative=32)
    parsed = inspect_font(rebuilt, "synthetic-expanded.brfnt")
    atlas = parsed["glyph_atlas"]
    if atlas["glyph_capacity"] != new_capacity:
        raise AssertionError((atlas["glyph_capacity"], new_capacity))
    if parsed["invalid_glyph_index_count"]:
        raise AssertionError("expanded font has invalid glyph references")
    pua = read_pua_map(rebuilt)
    if len(pua) != cluster_count:
        raise AssertionError((len(pua), cluster_count))
    if not all(atlas["validation"].values()):
        raise AssertionError(atlas["validation"])
    return rebuilt


def run_probe(cluster_count: int = 10) -> dict:
    base = build_base()
    before = inspect_font(base, "synthetic-base.brfnt")
    expanded = expand_for_pua(base, cluster_count)
    after = inspect_font(expanded, "synthetic-expanded.brfnt")
    before_capacity = before["glyph_atlas"]["glyph_capacity"]
    after_capacity = after["glyph_atlas"]["glyph_capacity"]
    new_sheets = after["glyph_atlas"]["sheet_count"] - before["glyph_atlas"]["sheet_count"]
    expected_pua = {f"U+{0xE000+i:04X}": 8+i for i in range(cluster_count)}
    actual_pua = read_pua_map(expanded)
    assert actual_pua == expected_pua, actual_pua
    assert after_capacity >= before_capacity + cluster_count
    assert after["invalid_glyph_index_count"] == 0
    return {
        "schema_version": 1,
        "status": "PASS",
        "scope": "synthetic RFNT whole-sheet expansion and PUA CMAP read-back only",
        "requested_precomposed_cluster_slots": cluster_count,
        "base_atlas_capacity": before_capacity,
        "expanded_atlas_capacity": after_capacity,
        "added_sheet_count": new_sheets,
        "pua_mapping_count": len(actual_pua),
        "pua_mapping_start": "U+E000",
        "pua_mapping_end": f"U+{0xE000+cluster_count-1:04X}",
        "invalid_glyph_index_count": after["invalid_glyph_index_count"],
        "pointer_relocation_checks": audit_pointers(expanded, "synthetic-expanded.brfnt")["checks"],
        "all_pointer_relocation_checks_pass": audit_pointers(expanded, "synthetic-expanded.brfnt")["all_pointer_checks_pass"],
        "atlas_validation": after["glyph_atlas"]["validation"],
        "game_assets_read_or_modified": False,
        "game_runtime_modified": False,
        "note": "Synthetic feasibility only; pointer relocation is tested on synthetic RFNT, not real font mutation, game PUA handling, readability, or renderer behavior."
    }


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--clusters", type=int, default=10)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    report = run_probe(args.clusters)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
