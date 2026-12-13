#!/usr/bin/env python3
"""Expand the English Skyward Sword RFNT fonts with private Myanmar PUA glyphs.

Reads a private RomFS image and writes expanded font copies plus a replacement
manifest into a runner-local directory. It never modifies the source RomFS or
uploads font binaries, atlas sheets, metrics, or translated text.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import romfs
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_pointer_audit import audit as audit_pointers
from skyward_myanmar_glyph_atlas import rasterize
from skyward_rfnt_real_expander import expand_font

TARGET_FONTS = (
    "Font/normal_00_en.brfnt",
    "US/Font/en_US/normal_00.brfnt",
    "US/Font/en_US/special_00.brfnt",
)


def read_romfs_file(image_path: Path, guest_path: str) -> bytes:
    with romfs.open(str(image_path) + "/" + guest_path, "rb") as stream:
        return stream.read()


def expand_one(image_path: Path, guest_path: str, mapping_path: Path,
               noto_font: Path, output_root: Path, supersample: int = 4) -> dict:
    original = read_romfs_file(image_path, guest_path)
    before = inspect_font(original, guest_path)
    pointers = audit_pointers(original, guest_path)
    if not pointers.get("all_pointer_checks_pass"):
        raise ValueError(f"source font pointer audit failed: {guest_path}")
    if before.get("invalid_glyph_index_count") != 0:
        raise ValueError(f"source font contains invalid glyph references: {guest_path}")
    atlas = before["glyph_atlas"]
    if atlas.get("sheet_format_name") != "I4":
        raise ValueError(f"unsupported atlas format for {guest_path}: {atlas.get('sheet_format_name')}")
    if not all(value is True for value in atlas.get("validation", {}).values()):
        raise ValueError(f"invalid source atlas geometry: {guest_path}")

    safe_name = guest_path.replace("/", "__")
    work = output_root / "private-work" / safe_name
    sheet_dir = work / "sheets"
    metrics_path = work / "metrics.json"
    raster_report = work / "raster-report.json"
    raster = rasterize(
        mapping_path, noto_font, sheet_dir, metrics_path, raster_report,
        atlas["cell_width"], atlas["cell_height"],
        atlas["cells_per_row"], atlas["cells_per_column"],
        atlas["sheet_width"], atlas["sheet_height"],
        atlas["baseline_position"], 42, supersample,
        atlas["glyph_capacity"],
    )
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))["entries"]
    sheet_files = sorted(sheet_dir.glob("sheet-*.i4"))
    if not sheet_files:
        raise ValueError(f"atlas generator emitted no sheets for {guest_path}")
    sheets = [path.read_bytes() for path in sheet_files]
    expanded, write_report = expand_font(original, sheets, metrics, 0xE000)

    out_path = output_root / "expanded-fonts" / guest_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(expanded)
    after = inspect_font(expanded, guest_path + ".my-MM")
    after_pointers = audit_pointers(expanded, guest_path + ".my-MM")
    if not after_pointers.get("all_pointer_checks_pass"):
        raise AssertionError(f"expanded font pointer audit failed: {guest_path}")
    if after.get("invalid_glyph_index_count") != 0:
        raise AssertionError(f"expanded font has invalid glyph indices: {guest_path}")
    if not all(value is True for value in after["glyph_atlas"]["validation"].values()):
        raise AssertionError(f"expanded atlas geometry invalid: {guest_path}")

    return {
        "path": guest_path,
        "source_bytes": len(original),
        "expanded_bytes": len(expanded),
        "glyph_count": raster["glyph_count"],
        "font_size_px": raster["font_size_px"],
        "cell": [atlas["cell_width"], atlas["cell_height"]],
        "baseline": atlas["baseline_position"],
        "sheet_geometry": [atlas["sheet_width"], atlas["sheet_height"]],
        "cells_per_sheet": atlas["cells_per_row"] * atlas["cells_per_column"],
        "old_glyph_capacity": write_report["old_glyph_capacity"],
        "new_glyph_capacity": write_report["new_glyph_capacity"],
        "old_sheet_count": write_report["old_sheet_count"],
        "new_sheet_count": write_report["new_sheet_count"],
        "added_sheet_count": write_report["added_sheet_count"],
        "raster_empty_glyph_count": raster["empty_glyph_count"],
        "raster_clipped_glyph_count": raster["clipped_glyph_count"],
        "pointer_checks_pass": after_pointers["all_pointer_checks_pass"],
        "atlas_validation": after["glyph_atlas"]["validation"],
        "expanded_font_sha256": hashlib.sha256(expanded).hexdigest(),
        "replacement_path": str(out_path.resolve()),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--romfs-image", type=Path, required=True)
    ap.add_argument("--mapping", type=Path, required=True)
    ap.add_argument("--noto-font", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--replacements-out", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--supersample", type=int, default=4)
    args = ap.parse_args()

    for path in (args.romfs_image, args.mapping, args.noto_font):
        if not path.is_file():
            ap.error(f"required input file is missing: {path}")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    reports = []
    replacements = {"fonts": []}
    for guest_path in TARGET_FONTS:
        item = expand_one(args.romfs_image, guest_path, args.mapping,
                          args.noto_font, args.output_dir, args.supersample)
        reports.append(item)
        replacements["fonts"].append({
            "source_file": guest_path,
            "replacement_path": item["replacement_path"],
        })

    args.replacements_out.parent.mkdir(parents=True, exist_ok=True)
    args.replacements_out.write_text(
        json.dumps(replacements, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = {
        "schema_version": 1,
        "status": "PASS",
        "target_font_count": len(reports),
        "pua_glyph_count": reports[0]["glyph_count"] if reports else 0,
        "fonts": reports,
        "private_outputs_only": True,
        "note": "Metadata only. Expanded RFNT binaries, I4 atlas sheets and per-glyph metrics remain private.",
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "target_font_count": report["target_font_count"],
        "pua_glyph_count": report["pua_glyph_count"],
        "fonts": [{
            "path": x["path"], "font_size_px": x["font_size_px"],
            "old_glyph_capacity": x["old_glyph_capacity"],
            "new_glyph_capacity": x["new_glyph_capacity"],
            "added_sheet_count": x["added_sheet_count"],
            "pointer_checks_pass": x["pointer_checks_pass"],
        } for x in reports],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
