#!/usr/bin/env python3
"""Compare production BASIC atlas-cell glyphs, composed with CWDH metrics, to RAQM.

The CWDH composition is an explicit placement hypothesis, not a Nintendo runtime
oracle. This diagnostic does not establish Zawgyi semantic correctness.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dm" / "tools"))
from skyward_myanmar_zawgyi_glyph_builder import ZERO_ADVANCE, _fit_glyph_font


def production_cell(ch: str, font_path: Path, args):
    font, (left, top, right, bottom), raster_size = _fit_glyph_font(
        font_path, ch, args.font_size, args.supersample,
        args.cell_width, args.cell_height, args.baseline
    )
    ink_width = max(0, right - left)
    x = max(0, -left)
    y_top = args.baseline * args.supersample + top
    y_bottom = args.baseline * args.supersample + bottom
    if (x + right > args.cell_width * args.supersample or
            y_top < 0 or y_bottom > args.cell_height * args.supersample):
        raise ValueError(f"production cell clipping: U+{ord(ch):04X}")
    high = Image.new("L", (args.cell_width * args.supersample,
                           args.cell_height * args.supersample), 0)
    ImageDraw.Draw(high).text((x, args.baseline * args.supersample), ch,
                              font=font, fill=255, anchor="ls")
    cell = high.resize((args.cell_width, args.cell_height), Image.Resampling.LANCZOS)
    # Whitespace (notably U+0020) has no ink by design; preserve its
    # advance metric and let the CWDH composition move the pen normally.
    if cell.getbbox() is None and not ch.isspace():
        raise ValueError(f"unexpected empty production cell: U+{ord(ch):04X}")
    advance = 0 if ord(ch) in ZERO_ADVANCE else max(
        1, round(font.getlength(ch) / args.supersample)
    )
    metrics = {
        "left": round(left / args.supersample),
        "glyph_width": round(ink_width / args.supersample),
        "char_width": advance,
        "raster_font_size_hi_res": raster_size,
    }
    return cell, metrics


def compose_cwdh_hypothesis(cluster: str, cells: dict, args):
    placements = []
    pen = 0
    min_x, max_x = 0, 1
    for ch in cluster:
        cell, metric = cells[ch]
        x = pen + metric["left"]
        width = min(args.cell_width, metric["glyph_width"])
        placements.append((cell, x, width, metric))
        min_x = min(min_x, x)
        max_x = max(max_x, x + width, pen + metric["char_width"])
        pen += metric["char_width"]
    pad = 8
    canvas = Image.new("L", (max(1, max_x - min_x + pad * 2),
                             args.cell_height + pad * 2), 0)
    for cell, x, width, metric in placements:
        if width > 0:
            crop = cell.crop((0, 0, width, args.cell_height))
            canvas.paste(crop, (pad + x - min_x, pad))
    return canvas, {
        "advance_px": pen,
        "origin_shift_px": -min_x,
        "glyph_metrics": [item[3] for item in placements],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--font", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--summary", type=Path, required=True)
    p.add_argument("--font-size", type=int, default=22)
    p.add_argument("--supersample", type=int, default=4)
    p.add_argument("--cell-width", type=int, default=45)
    p.add_argument("--cell-height", type=int, default=56)
    p.add_argument("--baseline", type=int, default=23)
    p.add_argument("--raqm-font-size", type=int, default=22)
    args = p.parse_args()

    report = json.loads(args.report.read_text(encoding="utf-8"))
    entries = report["glyphs"]
    if not entries:
        raise ValueError("RAQM cluster report contains no glyphs")
    chars = sorted({ch for entry in entries for ch in entry["cluster"]})
    cells = {ch: production_cell(ch, args.font, args) for ch in chars}
    raqm = ImageFont.truetype(str(args.font),
        args.raqm_font_size * args.supersample,
        layout_engine=ImageFont.Layout.RAQM)

    columns, tile_w, tile_h = 2, 620, 190
    rows = (len(entries) + columns - 1) // columns
    preview = Image.new("RGB", (columns * tile_w, rows * tile_h), "white")
    draw = ImageDraw.Draw(preview)
    label = ImageFont.load_default()
    exact = differing = diff_pixels = total_pixels = 0
    details = []

    for i, entry in enumerate(entries):
        cluster = entry["cluster"]
        basic, layout = compose_cwdh_hypothesis(cluster, cells, args)
        raqm_bbox = raqm.getbbox(cluster, anchor="ls")
        raqm_canvas = Image.new("L", basic.size, 0)
        ImageDraw.Draw(raqm_canvas).text(
            (8 - raqm_bbox[0], 8 - raqm_bbox[1]), cluster,
            font=raqm, fill=255, anchor="ls"
        )
        diff = ImageChops.difference(basic, raqm_canvas)
        is_exact = diff.getbbox() is None
        exact += int(is_exact)
        differing += int(not is_exact)
        diff_pixels += sum(value > 0 for value in diff.getdata())
        total_pixels += basic.width * basic.height

        x, y = (i % columns) * tile_w, (i // columns) * tile_h
        for im, xx in ((basic, x + 8), (raqm_canvas, x + 316)):
            shown = im.copy()
            shown.thumbnail((290, 132))
            preview.paste(shown.convert("RGB"), (xx, y + 4))
        cps = " ".join(f"U+{ord(ch):04X}" for ch in cluster)
        draw.text((x + 8, y + 145), f"{entry['pua']}  {cps}",
                  fill="black", font=label)
        draw.text((x + 8, y + 162), "BASIC cells + CWDH placement hypothesis",
                  fill="black", font=label)
        draw.text((x + 316, y + 162), "RAQM whole cluster",
                  fill="black", font=label)
        details.append({
            "pua": entry["pua"],
            "source_codepoints": [f"U+{ord(ch):04X}" for ch in cluster],
            "cwdh_composition": layout,
            "raqm_bbox": list(raqm_bbox),
            "pixel_exact": is_exact,
        })

    args.out.parent.mkdir(parents=True, exist_ok=True)
    preview.save(args.out, optimize=True)
    summary = {
        "comparison": "production per-codepoint BASIC cells composed using emitted CWDH left/glyph_width/char_width metrics versus RAQM whole-cluster raster",
        "glyph_count": len(entries),
        "unique_source_codepoint_count": len(chars),
        "pixel_exact_matches": exact,
        "pixel_differing_glyphs": differing,
        "differing_pixel_ratio": diff_pixels / max(1, total_pixels),
        "production_layout": "PRODUCTION_CELL_RASTER_AND_CWDH_METRIC_PLACEMENT_HYPOTHESIS_NOT_GAME_RENDERED",
        "cwdh_placement": "left bearing offsets bitmap origin; glyph_width crops atlas cell; char_width advances pen; runtime semantics NOT_VERIFIED",
        "vertical_placement": "shared baseline approximation; TGLP/runtime baseline behavior NOT_VERIFIED",
        "semantic_correctness": "NOT_VERIFIED",
        "rfnt": "NOT_RUN",
        "ipa": "NOT_RUN",
        "in_game": "NOT_VERIFIED",
        "production_settings": {
            "font_size": args.font_size, "supersample": args.supersample,
            "cell_width": args.cell_width, "cell_height": args.cell_height,
            "baseline": args.baseline,
            "zero_advance_codepoints": len(ZERO_ADVANCE),
        },
        "note": "Uses production BASIC fitting, per-codepoint cell rasterization, and emitted metric formulas. The CWDH placement interpretation and vertical baseline remain hypotheses; comparison with RAQM does not prove Zawgyi semantic correctness or Nintendo runtime behavior.",
        "glyphs": details,
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"PRODUCTION_CELL_CWDH_VS_RAQM=CREATED count={len(entries)}")
    print(f"PIXEL_EXACT_MATCHES={exact}")
    print(f"PIXEL_DIFFERING_GLYPHS={differing}")
    print("CWDH_PLACEMENT=HYPOTHESIS_NOT_RUNTIME_VERIFIED")
    print("SEMANTIC_CORRECTNESS=NOT_VERIFIED")
    print("RFNT_BUILD=NOT_RUN")
    print("IPA_BUILD=NOT_RUN")


if __name__ == "__main__":
    main()
