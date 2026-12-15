#!/usr/bin/env python3
"""Rasterize private Myanmar PUA clusters into GX I4 sheets and CWDH metrics.

This generator writes only to a runner-local output directory. Its report is
aggregate metadata; the atlas bytes and per-glyph metrics remain private.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

import regex
from PIL import Image, ImageDraw, ImageFont, features

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_synthetic_writer_probe import encode_i4_tiles, decode_i4_tiles


def i4_sheet(image: Image.Image) -> bytes:
    if image.mode != "L":
        image = image.convert("L")
    width, height = image.size
    if width % 8 or height % 8:
        raise ValueError("GX I4 sheet dimensions must be multiples of 8")
    tiles = []
    pixels = image.load()
    for ty in range(0, height, 8):
        for tx in range(0, width, 8):
            tile = []
            for y in range(8):
                row = []
                for x in range(8):
                    row.append(max(0, min(15, round(pixels[tx + x, ty + y] / 17))))
                tile.append(row)
            tiles.append(tile)
    encoded = encode_i4_tiles(tiles)
    if len(encoded) != (width // 8) * (height // 8) * 32:
        raise AssertionError("GX I4 encoded size does not match sheet geometry")
    return encoded


def rasterize(mapping_path: Path, font_path: Path, atlas_dir: Path,
              metrics_out: Path, report_path: Path, cell_width: int,
              cell_height: int, cells_per_row: int, cells_per_column: int,
              sheet_width: int, sheet_height: int, baseline: int,
              font_size: int, supersample: int, glyph_base: int) -> dict:
    if not features.check_feature("raqm") or not features.check_module("freetype2"):
        raise RuntimeError("Pillow RAQM and FreeType are required")
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    entries = mapping.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("PUA mapping has no entries")
    cells_per_sheet = cells_per_row * cells_per_column
    if cells_per_sheet <= 0 or cell_width * cells_per_row > sheet_width or cell_height * cells_per_column > sheet_height:
        raise ValueError("glyph cells do not fit the supplied TGLP sheet geometry")
    if sheet_width % 8 or sheet_height % 8:
        raise ValueError("sheet dimensions must be GX I4 tile-aligned")
    expected_sheet_size = (sheet_width // 8) * (sheet_height // 8) * 32
    sheets_needed = (len(entries) + cells_per_sheet - 1) // cells_per_sheet
    selected_font_size = None
    font = None
    last_fit_diagnostics = None
    # Some compact game fonts use cells much smaller than the primary subtitle
    # font. Search a conservative readable range and retain the exact limiting
    # cluster dimensions in the private CI log when no common size fits.
    for candidate_size in range(font_size, 7, -1):
        candidate_font = ImageFont.truetype(
            str(font_path), candidate_size * supersample,
            layout_engine=ImageFont.Layout.RAQM,
        )
        fits = True
        max_width = max_height = 0
        worst = None
        for entry_index, entry in enumerate(entries):
            cluster = entry.get("cluster")
            if not isinstance(cluster, str) or not cluster:
                raise ValueError("invalid PUA cluster entry")
            left, top, right, bottom = candidate_font.getbbox(
                cluster, anchor="ls", direction="ltr", language="my"
            )
            width, height = max(0, right - left), max(0, bottom - top)
            max_width, max_height = max(max_width, width), max(max_height, height)
            x_draw = max(0, -left)
            y_top = baseline * supersample + top
            y_bottom = baseline * supersample + bottom
            if (x_draw + right > cell_width * supersample
                    or y_top < 0 or y_bottom > cell_height * supersample):
                fits = False
                if worst is None or width * height > worst["area"]:
                    worst = {
                        "entry_index": entry_index,
                        "width_px": round(width / supersample, 2),
                        "height_px": round(height / supersample, 2),
                        "cell_width_px": cell_width,
                        "cell_height_px": cell_height,
                        "baseline_px": baseline,
                        "area": width * height,
                    }
        last_fit_diagnostics = {
            "candidate_size_px": candidate_size,
            "max_cluster_width_px": round(max_width / supersample, 2),
            "max_cluster_height_px": round(max_height / supersample, 2),
            "worst_cluster": worst,
        }
        if fits:
            selected_font_size = candidate_size
            font = candidate_font
            break
    if font is None:
        raise ValueError(
            "no Myanmar font size >=8 px fits every glyph in target TGLP cell; "
            + json.dumps(last_fit_diagnostics, ensure_ascii=False)
        )
    atlas_dir.mkdir(parents=True, exist_ok=True)
    metric_rows = []
    empty = clipped = metric_range_errors = 0
    max_ink_width = max_ink_height = 0
    total_ink_pixels = 0
    sheet_hashes = []

    for sheet_index in range(sheets_needed):
        sheet = Image.new("L", (sheet_width, sheet_height), 0)
        start = sheet_index * cells_per_sheet
        end = min(len(entries), start + cells_per_sheet)
        for entry_index in range(start, end):
            entry = entries[entry_index]
            cluster = entry.get("cluster")
            if not isinstance(cluster, str) or not cluster:
                raise ValueError(f"invalid cluster entry {entry_index}")
            pua = entry.get("codepoint")
            if not isinstance(pua, int) or pua != 0xE000 + entry_index:
                raise ValueError(f"non-contiguous PUA mapping at entry {entry_index}")
            bbox = font.getbbox(cluster, anchor="ls", direction="ltr", language="my")
            left, top, right, bottom = bbox
            ink_width = max(0, right - left)
            ink_height = max(0, bottom - top)
            max_ink_width = max(max_ink_width, (ink_width + supersample - 1) // supersample)
            max_ink_height = max(max_ink_height, (ink_height + supersample - 1) // supersample)
            x_draw = max(0, -left)
            y_top = baseline * supersample + top
            y_bottom = baseline * supersample + bottom
            if x_draw + right > cell_width * supersample or y_top < 0 or y_bottom > cell_height * supersample:
                clipped += 1
            cell_hi = Image.new("L", (cell_width * supersample, cell_height * supersample), 0)
            draw = ImageDraw.Draw(cell_hi)
            draw.text((x_draw, baseline * supersample), cluster, font=font,
                      fill=255, anchor="ls", direction="ltr", language="my")
            cell = cell_hi.resize((cell_width, cell_height), Image.Resampling.LANCZOS)
            ink = sum(value > 0 for value in cell.tobytes())
            empty += ink == 0
            total_ink_pixels += ink
            local = entry_index - start
            row, col = divmod(local, cells_per_row)
            x0, y0 = col * cell_width, row * cell_height
            sheet.paste(cell, (x0, y0))

            left_metric = round(left / supersample)
            glyph_width = round(ink_width / supersample)
            advance = max(1, round(font.getlength(cluster, direction="ltr", language="my") / supersample))
            if not -128 <= left_metric <= 127 or not 0 <= glyph_width <= 255 or not 0 <= advance <= 255:
                metric_range_errors += 1
            metric_rows.append({
                "pua_codepoint": pua,
                "glyph_index": glyph_base + entry_index,
                "left": left_metric,
                "glyph_width": glyph_width,
                "char_width": advance,
                "cluster_sha256": hashlib.sha256(cluster.encode("utf-8")).hexdigest(),
            })
        encoded = i4_sheet(sheet)
        if len(encoded) != expected_sheet_size:
            raise AssertionError("sheet byte length mismatch")
        sheet_path = atlas_dir / f"sheet-{sheet_index:03d}.i4"
        sheet_path.write_bytes(encoded)
        sheet_hashes.append(hashlib.sha256(encoded).hexdigest())

    if empty or clipped or metric_range_errors:
        raise ValueError(
            f"atlas raster validation failed: empty={empty}, clipped={clipped}, "
            f"metric_range_errors={metric_range_errors}"
        )
    metrics_out.parent.mkdir(parents=True, exist_ok=True)
    metrics_out.write_text(json.dumps({
        "schema_version": 1,
        "glyph_base": glyph_base,
        "entries": metric_rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {
        "schema_version": 1,
        "status": "PASS",
        "glyph_count": len(entries),
        "glyph_base": glyph_base,
        "cell": {"width": cell_width, "height": cell_height},
        "sheet": {
            "width": sheet_width, "height": sheet_height,
            "format": "I4", "bytes_per_sheet": expected_sheet_size,
            "cells_per_row": cells_per_row, "cells_per_column": cells_per_column,
            "cells_per_sheet": cells_per_sheet, "sheets_needed": sheets_needed,
            "total_atlas_bytes": sheets_needed * expected_sheet_size,
        },
        "font_size_px": selected_font_size,
        "baseline_px": baseline,
        "empty_glyph_count": empty,
        "clipped_glyph_count": clipped,
        "metric_range_error_count": metric_range_errors,
        "max_ink_width_px": max_ink_width,
        "max_ink_height_px": max_ink_height,
        "aggregate_ink_pixel_count": total_ink_pixels,
        "sheet_sha256": sheet_hashes,
        "private_outputs_only": True,
        "note": "Atlas sheet bytes and per-glyph metrics are private; report contains aggregate metadata only.",
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    return report


def self_test():
    sample = Image.new("L", (8, 8), 0)
    sample.putpixel((0, 0), 255)
    sample.putpixel((1, 0), 136)
    encoded = i4_sheet(sample)
    decoded = decode_i4_tiles(encoded, 1)
    assert decoded[0][0][0] == 15
    assert decoded[0][0][1] == 8
    assert len(encoded) == 32
    print("MYANMAR_GLYPH_ATLAS_SELF_TEST=PASS")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mapping", type=Path)
    ap.add_argument("--font", type=Path)
    ap.add_argument("--atlas-dir", type=Path)
    ap.add_argument("--metrics-out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--cell-width", type=int, default=45)
    ap.add_argument("--cell-height", type=int, default=56)
    ap.add_argument("--cells-per-row", type=int, required=False)
    ap.add_argument("--cells-per-column", type=int, required=False)
    ap.add_argument("--sheet-width", type=int, required=False)
    ap.add_argument("--sheet-height", type=int, required=False)
    ap.add_argument("--baseline", type=int, default=23)
    ap.add_argument("--font-size", type=int, default=22)
    ap.add_argument("--supersample", type=int, default=4)
    ap.add_argument("--glyph-base", type=int, default=0)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    required = (args.mapping, args.font, args.atlas_dir, args.metrics_out,
                args.report, args.cells_per_row, args.cells_per_column,
                args.sheet_width, args.sheet_height)
    if not all(required):
        ap.error("mapping, font, atlas-dir, metrics-out, report and all TGLP geometry options are required")
    report = rasterize(
        args.mapping, args.font, args.atlas_dir, args.metrics_out, args.report,
        args.cell_width, args.cell_height, args.cells_per_row, args.cells_per_column,
        args.sheet_width, args.sheet_height, args.baseline, args.font_size,
        args.supersample, args.glyph_base,
    )
    print(json.dumps({k: report[k] for k in (
        "status", "glyph_count", "glyph_base", "sheet", "empty_glyph_count",
        "clipped_glyph_count", "metric_range_error_count"
    )}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
