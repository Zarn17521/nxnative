#!/usr/bin/env python3
"""Baseline/origin-normalized BASIC vs RAQM Zawgyi cluster comparison.

This is a diagnostic comparison, not a semantic oracle. It aligns both renderers
to the same text origin and baseline before comparing their ink masks.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--glyph-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()

    report = json.loads(args.report.read_text(encoding="utf-8"))
    size = int(report["font_px"])
    font = ImageFont.truetype(str(args.font), size, layout_engine=ImageFont.Layout.BASIC)
    entries = report["glyphs"]
    cols, cell_w, cell_h = 3, 360, 156
    rows = (len(entries) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), "white")
    draw = ImageDraw.Draw(sheet)
    label_font = ImageFont.load_default()
    exact = 0
    differing = 0
    diff_pixels = 0
    compared_pixels = 0
    details = []

    for i, entry in enumerate(entries):
        cluster = entry["cluster"]
        ref_bbox = font.getbbox(cluster, anchor="ls")
        gen_bbox = tuple(entry["bbox"])
        min_left = min(ref_bbox[0], gen_bbox[0])
        min_top = min(ref_bbox[1], gen_bbox[1])
        max_right = max(ref_bbox[2], gen_bbox[2])
        max_bottom = max(ref_bbox[3], gen_bbox[3])
        pad = 4
        width = max(1, max_right - min_left + pad * 2)
        height = max(1, max_bottom - min_top + pad * 2)
        origin = (pad - min_left, pad - min_top)

        ref = Image.new("L", (width, height), 0)
        ImageDraw.Draw(ref).text(origin, cluster, font=font, fill=255, anchor="ls")
        generated_src = Image.open(args.glyph_dir / entry["png"]).convert("L")
        generated = Image.new("L", (width, height), 0)
        # Prototype glyph PNGs were drawn with baseline at y=2 and x-origin 2.
        # Recover the original ink placement using the stored RAQM bbox.
        generated_origin = (pad - gen_bbox[0], pad - gen_bbox[1])
        # Re-render is intentionally avoided: translate the existing bitmap from
        # its original canvas coordinates into the shared origin/baseline frame.
        generated.paste(generated_src, (pad - 2 + gen_bbox[0] - min_left, pad - 2 + gen_bbox[1] - min_top))

        diff = ImageChops.difference(ref, generated)
        changed = diff.getbbox() is not None
        differing += int(changed)
        exact += int(not changed)
        values = list(diff.getdata())
        diff_pixels += sum(v != 0 for v in values)
        compared_pixels += len(values)

        # Display the two ink masks plus an amplified difference panel.
        x, y = (i % cols) * cell_w, (i // cols) * cell_h
        panels = []
        for src in (ref, generated):
            preview = src.copy()
            preview.thumbnail((104, 92))
            panels.append(preview)
        diff_preview = diff.copy()
        diff_preview.thumbnail((104, 92))
        for panel_index, panel in enumerate(panels):
            sheet.paste(panel.convert("RGB"), (x + 12 + panel_index * 116, y + 4))
        # Red pixels mark changed coverage; white means identical background.
        red = Image.new("RGB", diff_preview.size, (255, 0, 0))
        white = Image.new("RGB", diff_preview.size, (255, 255, 255))
        mask = diff_preview.point(lambda v: 255 if v else 0)
        sheet.paste(red, (x + 244, y + 4), mask)
        sheet.paste(white, (x + 244, y + 4), Image.eval(mask, lambda v: 255-v))
        codepoints = " ".join(f"{ord(ch):04X}" for ch in cluster)
        draw.text((x + 12, y + 104), f"PUA {entry['pua']}  SRC {codepoints}", fill="black", font=label_font)
        draw.text((x + 12, y + 122), f"Ref bbox {ref_bbox} | RAQM bbox {gen_bbox}", fill="black", font=label_font)
        details.append({
            "pua": entry["pua"],
            "source_codepoints": [f"U+{ord(ch):04X}" for ch in cluster],
            "reference_bbox": list(ref_bbox),
            "raqm_bbox": list(gen_bbox),
            "normalized_pixel_exact": not changed,
            "differing_pixels": sum(v != 0 for v in values),
            "compared_pixels": len(values),
        })

    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out, optimize=True)
    summary = {
        "comparison": "BASIC vs RAQM aligned to shared text origin and baseline",
        "glyph_count": len(entries),
        "normalized_exact_pixel_matches": exact,
        "normalized_differing_glyphs": differing,
        "differing_pixel_ratio": diff_pixels / max(1, compared_pixels),
        "semantic_correctness": "NOT_VERIFIED",
        "note": "This removes bbox-origin/baseline placement artifacts; differing pixels can still reflect valid rasterizer differences.",
        "glyphs": details,
    }
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"BASELINE_NORMALIZED_COMPARISON=CREATED count={len(entries)}")
    print(f"NORMALIZED_EXACT_PIXEL_MATCHES={exact}")
    print(f"NORMALIZED_DIFFERING_GLYPHS={differing}")
    print("SEMANTIC_CORRECTNESS=NOT_VERIFIED")
    print("RFNT_BUILD=NOT_RUN")
    print("IPA_BUILD=NOT_RUN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
