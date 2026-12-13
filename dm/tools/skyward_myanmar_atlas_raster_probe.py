#!/usr/bin/env python3
"""Rasterize Myanmar grapheme clusters into synthetic RFNT-sized cells.

Uses the privately downloaded OFL Noto Sans Myanmar font and Pillow/RAQM.
Only aggregate metadata is emitted; no font, glyph bitmap, or translated text
is written to the repository or uploaded as an artifact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import regex
from PIL import Image, ImageDraw, ImageFont, features

from skyward_myanmar_glyph_demand import CONTROL, collect_texts

MYANMAR_CLUSTER = regex.compile(r"(?=\p{Script=Myanmar})\X")


def pillow_capabilities() -> tuple[bool, bool]:
    # Pillow exposes RAQM as a feature and FreeType as a compiled module.
    return features.check_feature("raqm"), features.check_module("freetype2")


def collect_clusters(catalog: Path) -> tuple[list[str], int]:
    texts, source_files, _ = collect_texts(catalog)
    clusters: set[str] = set()
    for raw in texts:
        cleaned = CONTROL.sub("", raw)
        for cluster in regex.findall(r"\X", cleaned):
            if MYANMAR_CLUSTER.search(cluster):
                clusters.add(cluster)
    return sorted(clusters), source_files


def raster_probe(font_path: Path, catalog: Path, cell_width: int = 45,
                 cell_height: int = 56, baseline: int = 43,
                 font_size: int = 42, supersample: int = 4) -> dict:
    raqm_available, freetype_available = pillow_capabilities()
    if not raqm_available or not freetype_available:
        raise RuntimeError(
            "Pillow lacks required support: "
            f"RAQM={raqm_available}, FreeType={freetype_available}"
        )
    clusters, source_file_count = collect_clusters(catalog)
    if not clusters:
        raise ValueError("no Myanmar grapheme clusters found")

    # Find the largest candidate size that keeps every cluster inside the
    # fixed RFNT cell. 42 px is the original reference size; step down to 16.
    selected_font_size = None
    selected_baseline = None
    font = None
    for candidate_size in range(font_size, 15, -1):
        candidate_font = ImageFont.truetype(
            str(font_path), candidate_size * supersample,
            layout_engine=ImageFont.Layout.RAQM,
        )
        fits = True
        for cluster in clusters:
            left, top, right, bottom = candidate_font.getbbox(
                cluster, anchor="ls", direction="ltr", language="my"
            )
            x_draw = max(0, -left)
            y_top = baseline * supersample + top
            y_bottom = baseline * supersample + bottom
            if (x_draw + (right - left)) > cell_width * supersample or y_top < 0 or y_bottom > cell_height * supersample:
                fits = False
                break
        if fits:
            selected_font_size = candidate_size
            selected_baseline = baseline
            font = candidate_font
            break
    if font is None:
        selected_font_size = 16
        selected_baseline = baseline
        font = ImageFont.truetype(
            str(font_path), selected_font_size * supersample,
            layout_engine=ImageFont.Layout.RAQM,
        )

    cell_hashes: set[str] = set()
    overflow_width = 0
    overflow_height = 0
    empty_renders = 0
    max_ink_width = 0
    max_ink_height = 0
    total_ink_pixels = 0
    rendered = 0

    for cluster in clusters:
        bbox = font.getbbox(cluster, anchor="ls", direction="ltr", language="my")
        left, top, right, bottom = bbox
        ink_width = max(0, right - left)
        ink_height = max(0, bottom - top)
        max_ink_width = max(max_ink_width, (ink_width + supersample - 1) // supersample)
        max_ink_height = max(max_ink_height, (ink_height + supersample - 1) // supersample)
        x_draw = max(0, -left)
        y_top = selected_baseline * supersample + top
        y_bottom = selected_baseline * supersample + bottom
        overflow_width += x_draw + ink_width > cell_width * supersample
        overflow_height += y_top < 0 or y_bottom > cell_height * supersample

        high = Image.new("L", (cell_width * supersample, cell_height * supersample), 0)
        draw = ImageDraw.Draw(high)
        draw.text(
            (x_draw, selected_baseline * supersample), cluster, font=font, fill=255,
            anchor="ls", direction="ltr", language="my",
        )
        cell = high.resize((cell_width, cell_height), Image.Resampling.LANCZOS)
        pixels = cell.tobytes()
        ink = sum(value > 0 for value in pixels)
        total_ink_pixels += ink
        empty_renders += ink == 0
        cell_hashes.add(hashlib.sha256(pixels).hexdigest())
        rendered += 1

    return {
        "schema_version": 1,
        "status": "PASS" if rendered == len(clusters) and empty_renders == 0 and overflow_width == 0 and overflow_height == 0 else "FAIL",
        "scope": "private Noto/RAQM rasterization into synthetic cells; not game renderer validation",
        "font_family": ImageFont.truetype(str(font_path), font_size).getname()[0],
        "font_size_px": selected_font_size,
        "font_size_search_range_px": [font_size, 16],
        "supersample_factor": supersample,
        "target_cell": {"width": cell_width, "height": cell_height, "baseline": selected_baseline},
        "catalog_source_file_count": source_file_count,
        "unique_myanmar_grapheme_clusters": len(clusters),
        "rendered_cluster_count": rendered,
        "unique_raster_pattern_count": len(cell_hashes),
        "empty_render_count": empty_renders,
        "clusters_exceeding_cell_width": overflow_width,
        "clusters_exceeding_cell_height": overflow_height,
        "max_ink_width_px": max_ink_width,
        "max_ink_height_px": max_ink_height,
        "aggregate_ink_pixel_count": total_ink_pixels,
        "raqm_available": raqm_available,
        "freetype_available": freetype_available,
        "game_assets_read_or_modified": False,
        "game_runtime_modified": False,
        "note": "Rasterization is a font-source feasibility probe only. It does not validate RFNT glyph ordering, texture upload, in-game shaping, or display.",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", type=Path, required=True)
    ap.add_argument("--font", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cell-width", type=int, default=45)
    ap.add_argument("--cell-height", type=int, default=56)
    ap.add_argument("--baseline", type=int, default=43)
    ap.add_argument("--font-size", type=int, default=42)
    args = ap.parse_args()
    report = raster_probe(
        args.font, args.catalog, args.cell_width, args.cell_height,
        args.baseline, args.font_size,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
