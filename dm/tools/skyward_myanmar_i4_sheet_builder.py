#!/usr/bin/env python3
"""Rasterize private Myanmar PUA clusters into RFNT-compatible GX I4 sheets.

Outputs are runner-local .i4 sheet binaries for skyward_rfnt_myanmar_writer.py.
Only a metadata summary is written separately; never upload the sheet files.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont, features

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font


def encode_i4_sheet(image: Image.Image) -> bytes:
    gray = image.convert("L")
    width, height = gray.size
    if width % 8 or height % 8:
        raise ValueError("GX I4 sheet width and height must be multiples of 8")
    pixels = gray.load()
    out = bytearray()
    for tile_y in range(0, height, 8):
        for tile_x in range(0, width, 8):
            for y in range(8):
                for x in range(0, 8, 2):
                    a = round(pixels[tile_x + x, tile_y + y] * 15 / 255)
                    b = round(pixels[tile_x + x + 1, tile_y + y] * 15 / 255)
                    out.append((a << 4) | b)
    return bytes(out)


def build_sheets(font_rfnt: Path, mapping_path: Path, noto_font: Path,
                 output_dir: Path, font_size: int = 22,
                 reference_size: int = 42, supersample: int = 4) -> dict:
    if not features.check_feature("raqm") or not features.check_module("freetype2"):
        raise RuntimeError("Pillow RAQM and FreeType support are required")
    meta = inspect_font(font_rfnt.read_bytes(), font_rfnt.name)
    atlas = meta["glyph_atlas"]
    if atlas["sheet_format_name"] != "I4":
        raise ValueError("target RFNT atlas is not GX I4")
    if not all(value is True for value in atlas["validation"].values()):
        raise ValueError("target RFNT atlas geometry is not fully validated")
    cell_w, cell_h = atlas["cell_width"], atlas["cell_height"]
    sheet_w, sheet_h = atlas["sheet_width"], atlas["sheet_height"]
    cells_row, cells_col = atlas["cells_per_row"], atlas["cells_per_column"]
    if sheet_w % 8 or sheet_h % 8:
        raise ValueError("GX I4 sheet dimensions are not 8-pixel aligned")
    if cell_w * cells_row > sheet_w or cell_h * cells_col > sheet_h:
        raise ValueError("RFNT glyph cells exceed sheet geometry")

    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    entries = mapping.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("private PUA map contains no entries")
    expected = list(range(0xE000, 0xE000 + len(entries)))
    if [entry.get("codepoint") for entry in entries] != expected:
        raise ValueError("PUA entries are not contiguous from U+E000")

    font = ImageFont.truetype(str(noto_font), font_size * supersample,
                              layout_engine=ImageFont.Layout.RAQM)
    baseline = round(atlas["baseline_position"] * font_size / reference_size)
    baseline_hi = baseline * supersample
    per_sheet = cells_row * cells_col
    sheet_count = math.ceil(len(entries) / per_sheet)
    output_dir.mkdir(parents=True, exist_ok=True)

    empty = 0
    width_overflow = 0
    height_overflow = 0
    pattern_hashes = set()
    max_width = 0
    max_height = 0
    for sheet_index in range(sheet_count):
        sheet = Image.new("L", (sheet_w, sheet_h), 0)
        start = sheet_index * per_sheet
        stop = min(len(entries), start + per_sheet)
        for glyph_index in range(start, stop):
            cluster = entries[glyph_index].get("cluster")
            if not isinstance(cluster, str) or not cluster:
                raise ValueError(f"PUA entry {glyph_index} has no grapheme cluster")
            left, top, right, bottom = font.getbbox(
                cluster, anchor="ls", direction="ltr", language="my"
            )
            ink_w, ink_h = right - left, bottom - top
            max_width = max(max_width, math.ceil(ink_w / supersample))
            max_height = max(max_height, math.ceil(ink_h / supersample))
            if ink_w > cell_w * supersample:
                width_overflow += 1
            if ink_h > cell_h * supersample:
                height_overflow += 1
            x = (cell_w * supersample - ink_w) // 2 - left
            if x + left < 0 or x + right > cell_w * supersample:
                width_overflow += 1
                continue
            if baseline_hi + top < 0 or baseline_hi + bottom > cell_h * supersample:
                height_overflow += 1
                continue
            high = Image.new("L", (cell_w * supersample, cell_h * supersample), 0)
            draw = ImageDraw.Draw(high)
            draw.text((x, baseline_hi), cluster, font=font, fill=255,
                      anchor="ls", direction="ltr", language="my")
            cell = high.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            cell_pixels = cell.tobytes()
            if not any(cell_pixels):
                empty += 1
            pattern_hashes.add(hashlib.sha256(cell_pixels).hexdigest())
            local = glyph_index - start
            row, col = divmod(local, cells_row)
            sheet.paste(cell, (col * cell_w, row * cell_h))

        blob = encode_i4_sheet(sheet)
        if len(blob) != atlas["sheet_size_bytes"]:
            raise ValueError(
                f"sheet {sheet_index} encoded to {len(blob)} bytes; "
                f"RFNT expects {atlas['sheet_size_bytes']}"
            )
        (output_dir / f"sheet-{sheet_index:03d}.i4").write_bytes(blob)

    if width_overflow or height_overflow or empty:
        raise ValueError(json.dumps({
            "width_overflow": width_overflow,
            "height_overflow": height_overflow,
            "empty_renders": empty,
            "font_size_px": font_size,
            "baseline_px": baseline,
        }))
    report = {
        "schema_version": 1,
        "status": "PASS",
        "target_font": font_rfnt.name,
        "target_cell": [cell_w, cell_h],
        "target_sheet": [sheet_w, sheet_h],
        "target_sheet_size_bytes": atlas["sheet_size_bytes"],
        "font_size_px": font_size,
        "baseline_px": baseline,
        "supersample_factor": supersample,
        "pua_cluster_count": len(entries),
        "generated_sheet_count": sheet_count,
        "generated_sheet_bytes_total": sheet_count * atlas["sheet_size_bytes"],
        "unique_raster_patterns": len(pattern_hashes),
        "max_ink_width_px": max_width,
        "max_ink_height_px": max_height,
        "empty_render_count": empty,
        "width_overflow_count": width_overflow,
        "height_overflow_count": height_overflow,
        "sheet_files_private": True,
        "note": "Private glyph sheet data only. This does not validate real RFNT mutation or in-game renderer behavior.",
    }
    return report


def self_test() -> None:
    # Synthetic 8x8 grayscale sheet must encode to exactly one 32-byte GX I4 tile.
    image = Image.new("L", (8, 8), 0)
    draw = ImageDraw.Draw(image)
    draw.point((0, 0), fill=255)
    encoded = encode_i4_sheet(image)
    assert len(encoded) == 32
    assert encoded[0] == 0xF0
    assert all(value == 0 for value in encoded[1:])
    print("MYANMAR_GX_I4_SHEET_BUILDER_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--font-rfnt", type=Path)
    ap.add_argument("--mapping", type=Path)
    ap.add_argument("--noto-font", type=Path)
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--font-size", type=int, default=22)
    ap.add_argument("--reference-size", type=int, default=42)
    ap.add_argument("--supersample", type=int, default=4)
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.font_rfnt, args.mapping, args.noto_font, args.output_dir, args.report)):
        ap.error("--font-rfnt, --mapping, --noto-font, --output-dir and --report are required")
    report = build_sheets(args.font_rfnt, args.mapping, args.noto_font,
                          args.output_dir, args.font_size, args.reference_size,
                          args.supersample)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "note"},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
