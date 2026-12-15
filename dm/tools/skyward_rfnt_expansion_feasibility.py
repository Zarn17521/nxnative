#!/usr/bin/env python3
"""Metadata-only feasibility audit for expanding real Skyward Sword RFNT fonts.

Reads private RFNT files on the CI runner. It does not modify or emit font
binaries, glyph pixels, RomFS data, archives, or IPA files.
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


def inspect(data: bytes, path: str, glyph_demand: int) -> dict:
    meta = inspect_font(data, path)
    pointers = audit_pointers(data, path)
    slots = audit_slots(data, path)
    atlas = meta["glyph_atlas"]
    cells_per_sheet = atlas["cells_per_row"] * atlas["cells_per_column"]
    free_empty = slots.get("empty_candidate_count", 0)
    # The current writer allocates one contiguous PUA range after the existing
    # glyph capacity. It does not reuse unmapped slots inside the original atlas.
    additional_sheets = (
        (glyph_demand + cells_per_sheet - 1) // cells_per_sheet
        if cells_per_sheet else None
    )
    section_rows = []
    endian = ">" if data[4:6] == b"\xfe\xff" else "<"
    header_size = struct.unpack_from(endian + "H", data, 12)[0]
    section_count = struct.unpack_from(endian + "H", data, 14)[0]
    pos = header_size
    for _ in range(section_count):
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        section_rows.append({"tag": tag.decode("ascii", "replace"),
                             "offset": pos, "size": size, "end": pos + size})
        pos += size

    validation = atlas.get("validation", {})
    supported_format = atlas.get("sheet_format_name") == "I4"
    geometry_ok = all(value is True for value in validation.values())
    pointer_ok = pointers.get("all_pointer_checks_pass") is True
    capacity_ok = cells_per_sheet > 0 and atlas.get("glyph_capacity", 0) > 0
    blockers = []
    if not supported_format:
        blockers.append("unsupported_atlas_format")
    if not pointer_ok:
        blockers.append("pointer_audit_failed")
    if not geometry_ok:
        blockers.append("atlas_geometry_invalid")
    if not capacity_ok:
        blockers.append("invalid_atlas_capacity")
    if meta.get("invalid_glyph_index_count") != 0:
        blockers.append("invalid_existing_glyph_indices")
    structural_ok = not blockers
    return {
        "path": path,
        "file_bytes": len(data),
        "rfnt_version": meta.get("version"),
        "encoding": meta.get("encoding"),
        "sections": section_rows,
        "atlas": {
            "format": atlas.get("sheet_format_name"),
            "cell_width": atlas.get("cell_width"),
            "cell_height": atlas.get("cell_height"),
            "sheet_width": atlas.get("sheet_width"),
            "sheet_height": atlas.get("sheet_height"),
            "sheet_size_bytes": atlas.get("sheet_size_bytes"),
            "sheet_count": atlas.get("sheet_count"),
            "cells_per_row": atlas.get("cells_per_row"),
            "cells_per_column": atlas.get("cells_per_column"),
            "cells_per_sheet": cells_per_sheet,
            "glyph_capacity": atlas.get("glyph_capacity"),
            "sheet_data_offset": atlas.get("sheet_data_offset"),
            "sheet_data_end_offset": atlas.get("sheet_data_end_offset"),
            "validation": validation,
        },
        "cmap_sections": meta.get("cmap_sections", []),
        "cwdh_ranges": meta.get("width_metric_ranges", []),
        "pointer_checks": pointers.get("checks", {}),
        "pointer_checks_pass": pointer_ok,
        "atlas_slot_audit": {
            "mapped_glyph_count": slots.get("mapped_glyph_count"),
            "width_metric_glyph_count": slots.get("width_metric_glyph_count"),
            "unmapped_without_width_count": slots.get("unmapped_without_width_count"),
            "empty_candidate_count": free_empty,
            "occupied_candidate_count": slots.get("occupied_candidate_count"),
            "out_of_bounds_count": slots.get("out_of_bounds_count"),
        },
        "requested_cluster_glyph_demand": glyph_demand,
        "allocation_strategy": "append_only_contiguous_PUA_range",
        "estimated_additional_sheets": additional_sheets,
        "metadata_structure_candidate": structural_ok,
        "blockers": blockers,
        "decision": (
            "METADATA_CANDIDATE_ONLY"
            if structural_ok else "NOT_SAFE_TO_ADVANCE"
        ),
        "limitations": [
            "Empty-slot count is conservative: only unmapped slots without CWDH metrics are counted.",
            "The report does not prove that the game renderer accepts expanded RFNT files or PUA mappings.",
            "No RFNT bytes are mutated; section relocation and writer validation remain separate gates.",
        ],
    }


def classify_container(data: bytes) -> str:
    if data[:4] == b"RFNT":
        return "RFNT"
    if data[:4] == b"RFNA":
        return "RFNA"
    return "OTHER"


def self_test() -> None:
    assert classify_container(b"RFNT" + bytes(20)) == "RFNT"
    assert classify_container(b"RFNA" + bytes(20)) == "RFNA"
    assert classify_container(b"NOPE" + bytes(20)) == "OTHER"
    # Append-only PUA allocation does not consume empty slots in the old atlas.
    def sheets(demand: int, per_sheet: int) -> int:
        if per_sheet <= 0:
            raise ValueError("invalid sheet capacity")
        return (demand + per_sheet - 1) // per_sheet
    assert sheets(570, 374) == 2
    assert sheets(570, 256) == 3
    assert sheets(1, 256) == 1
    print("RFNT_EXPANSION_FEASIBILITY_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("font_dir", nargs="?", type=Path)
    ap.add_argument("--glyph-demand", type=int, default=568)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.font_dir is None or args.out is None:
        ap.error("font_dir and --out are required unless --self-test")
    if args.glyph_demand < 1:
        ap.error("--glyph-demand must be positive")

    fonts, errors, skipped_non_rfnt = [], [], []
    for path in sorted(p for p in args.font_dir.rglob("*") if p.is_file()):
        try:
            data = path.read_bytes()
            rel = path.relative_to(args.font_dir).as_posix()
            kind = classify_container(data)
            if kind != "RFNT":
                skipped_non_rfnt.append({"path": rel, "signature": data[:4].decode("ascii", "replace"),
                                         "container_type": kind,
                                         "reason": "not an RFNT font; excluded from RFNT expansion feasibility"})
                continue
            fonts.append(inspect(data, rel, args.glyph_demand))
        except (OSError, ValueError, struct.error, KeyError) as exc:
            errors.append({"path": path.relative_to(args.font_dir).as_posix(),
                           "error": str(exc)})
    report = {
        "schema_version": 1,
        "format": "Real RFNT expansion feasibility metadata",
        "glyph_demand_assumption": args.glyph_demand,
        "font_count": len(fonts),
        "error_count": len(errors),
        "skipped_non_rfnt_count": len(skipped_non_rfnt),
        "skipped_non_rfnt": skipped_non_rfnt,
        "metadata_candidate_count": sum(x["metadata_structure_candidate"] for x in fonts),
        "not_safe_count": sum(not x["metadata_structure_candidate"] for x in fonts),
        "fonts": fonts,
        "errors": errors,
        "note": "Metadata only. No font binaries, atlas pixels, text strings, or game assets are exported.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    summary = {
        "font_count": report["font_count"],
        "error_count": report["error_count"],
        "skipped_non_rfnt_count": report["skipped_non_rfnt_count"],
        "metadata_candidate_count": report["metadata_candidate_count"],
        "not_safe_count": report["not_safe_count"],
        "fonts": [{
            "path": row["path"],
            "decision": row["decision"],
            "blockers": row["blockers"],
            "format": row["atlas"]["format"],
            "cell": [row["atlas"]["cell_width"], row["atlas"]["cell_height"]],
            "sheet": [row["atlas"]["sheet_width"], row["atlas"]["sheet_height"]],
            "cells_per_sheet": row["atlas"]["cells_per_sheet"],
            "glyph_capacity": row["atlas"]["glyph_capacity"],
            "empty_candidate_count": row["atlas_slot_audit"]["empty_candidate_count"],
            "estimated_additional_sheets": row["estimated_additional_sheets"],
        } for row in fonts],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
