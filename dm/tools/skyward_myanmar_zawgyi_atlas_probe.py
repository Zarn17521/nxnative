#!/usr/bin/env python3
"""Private whole-Zawgyi-syllable PUA atlas probe using the pinned Zawgyi-One font.

This is a synthetic-geometry raster gate only. It does not modify a real RFNT,
build a LayeredFS tree, or package an IPA. Mapping text, atlas bytes and metrics
must remain private on the ephemeral runner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from fontTools.ttLib import TTFont
from PIL import features

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_myanmar_glyph_atlas import rasterize


def validate_mapping(mapping: dict) -> tuple[list[dict], set[int]]:
    if mapping.get("encoding") != "zawgyi":
        raise ValueError("mapping encoding must be Zawgyi")
    if mapping.get("strategy") != "one-PUA-codepoint-per-Knayi-Zawgyi-syllable":
        raise ValueError("mapping is not the Knayi whole-syllable PUA strategy")
    entries = mapping.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("mapping has no syllable entries")
    expected = list(range(0xE000, 0xE000 + len(entries)))
    if [row.get("codepoint") for row in entries] != expected:
        raise ValueError("PUA entries must be contiguous and ordered from U+E000")
    if len(entries) > 0xF8FF - 0xE000 + 1:
        raise ValueError("PUA mapping exceeds BMP private-use capacity")
    used = set()
    for index, row in enumerate(entries):
        cluster = row.get("cluster")
        if not isinstance(cluster, str) or not cluster:
            raise ValueError(f"empty/invalid Zawgyi syllable at mapping entry {index}")
        if row.get("codepoint") != 0xE000 + index:
            raise ValueError("PUA codepoint sequence changed")
        used.update(ord(ch) for ch in cluster)
    return entries, used


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--font", type=Path, required=True)
    ap.add_argument("--alternate-font", type=Path, help="optional alternate Zawgyi font tested only for complete cmap coverage")
    ap.add_argument("--mapping", type=Path, required=True)
    ap.add_argument("--atlas-dir", type=Path, required=True)
    ap.add_argument("--metrics-out", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--cell-width", type=int, default=45)
    ap.add_argument("--cell-height", type=int, default=56)
    ap.add_argument("--cells-per-row", type=int, default=8)
    ap.add_argument("--cells-per-column", type=int, default=8)
    ap.add_argument("--sheet-width", type=int, default=360)
    ap.add_argument("--sheet-height", type=int, default=448)
    ap.add_argument("--baseline", type=int, default=43)
    ap.add_argument("--font-size", type=int, default=22)
    ap.add_argument("--supersample", type=int, default=4)
    args = ap.parse_args()

    if not features.check_feature("raqm") or not features.check_module("freetype2"):
        raise RuntimeError("Pillow RAQM and FreeType support are required")
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    entries, used_codepoints = validate_mapping(mapping)

    candidates = [("pinned-zawgyi-one", args.font)]
    if args.alternate_font:
        candidates.append(("alternate-zawgyi-font", args.alternate_font))
    selected = None
    coverage = []
    for label, candidate_path in candidates:
        candidate = TTFont(candidate_path, lazy=False)
        cmap = candidate.getBestCmap() or {}
        missing = sorted(cp for cp in used_codepoints if cp not in cmap or cmap[cp] == ".notdef")
        coverage.append({
            "candidate": label,
            "font_sha256": hashlib.sha256(candidate_path.read_bytes()).hexdigest(),
            "missing_codepoint_count": len(missing),
            "missing_codepoints": [f"U+{cp:04X}" for cp in missing],
        })
        if not missing and selected is None:
            selected = (label, candidate_path, candidate)
    if selected is None:
        raise ValueError(
            "No tested Zawgyi font covers every source codepoint: "
            + json.dumps(coverage, ensure_ascii=False)
        )
    selected_label, selected_path, font = selected
    font_sha = hashlib.sha256(selected_path.read_bytes()).hexdigest()

    atlas_report = rasterize(
        args.mapping, selected_path, args.atlas_dir, args.metrics_out, args.report,
        args.cell_width, args.cell_height, args.cells_per_row,
        args.cells_per_column, args.sheet_width, args.sheet_height,
        args.baseline, args.font_size, args.supersample, 0,
    )
    summary = {
        "schema_version": 1,
        "status": "PASS",
        "strategy": mapping["strategy"],
        "segmentation": mapping.get("segmentation"),
        "unique_zawgyi_syllables": len(entries),
        "source_codepoint_count": len(used_codepoints),
        "selected_font_candidate": selected_label,
        "source_font_sha256": font_sha,
        "font_candidate_coverage": coverage,
        "source_font_cmap_missing_count": 0,
        "pillow_raqm": True,
        "freetype": True,
        "synthetic_geometry_only": True,
        "cell": {"width": args.cell_width, "height": args.cell_height},
        "sheet": {
            "width": args.sheet_width,
            "height": args.sheet_height,
            "cells_per_row": args.cells_per_row,
            "cells_per_column": args.cells_per_column,
        },
        "atlas": {
            "glyph_count": atlas_report["glyph_count"],
            "sheet_count": atlas_report["sheet"]["sheets_needed"],
            "font_size_px": atlas_report["font_size_px"],
            "empty_glyph_count": atlas_report["empty_glyph_count"],
            "clipped_glyph_count": atlas_report["clipped_glyph_count"],
            "metric_range_error_count": atlas_report["metric_range_error_count"],
            "private_sheet_sha256_count": len(atlas_report["sheet_sha256"]),
        },
        "mapping_and_atlas_private": True,
        "real_rfnt_modified": False,
        "ipa_built": False,
        "in_game_rendering": "NOT_VERIFIED",
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": summary["status"],
        "unique_zawgyi_syllables": summary["unique_zawgyi_syllables"],
        "source_codepoint_count": summary["source_codepoint_count"],
        "source_font_cmap_missing_count": 0,
        "atlas_sheet_count": summary["atlas"]["sheet_count"],
        "font_size_px": summary["atlas"]["font_size_px"],
        "empty_glyph_count": summary["atlas"]["empty_glyph_count"],
        "clipped_glyph_count": summary["atlas"]["clipped_glyph_count"],
        "metric_range_error_count": summary["atlas"]["metric_range_error_count"],
        "synthetic_geometry_only": True,
        "real_rfnt_modified": False,
        "ipa_built": False,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
