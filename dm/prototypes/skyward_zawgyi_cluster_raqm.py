#!/usr/bin/env python3
"""Experimental RAQM cluster rasterizer for Skyward Sword HD Zawgyi subtitles.

This is deliberately isolated from the production codepoint/PUA/RFNT pipeline.
It segments text with Unicode grapheme boundaries, assigns one PUA codepoint to
each distinct Myanmar-containing cluster, and rasterizes each whole cluster
through Pillow RAQM. Outputs are private test inputs; this prototype does not
build RFNT files or an IPA.

Important: Zawgyi is a legacy encoding, not standard Unicode Myanmar. RAQM may
not interpret every Zawgyi sequence as intended. A successful run proves only
that the prototype can segment, map, and rasterize with the selected font;
visual glyph correctness still requires inspecting the PNGs and testing in-game.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw, ImageFont, features

PUA_START = 0xE000
PUA_END = 0xF8FF
MYANMAR_RANGES = ((0x1000, 0x109F), (0xA9E0, 0xA9FF), (0xAA60, 0xAA7F))


def is_myanmar_cluster(value: str) -> bool:
    return any(lo <= ord(ch) <= hi for ch in value for lo, hi in MYANMAR_RANGES)


def require_raqm() -> None:
    if not features.check_feature("raqm") or not features.check_module("freetype2"):
        raise RuntimeError("Pillow must be built with both RAQM and FreeType support")


def read_rows(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row.get("translation_text"), str):
                raise ValueError(f"{path}:{line_no}: translation_text must be a string")
            rows.append(row)
    if not rows:
        raise ValueError("no translation rows were read")
    return rows


def grapheme_clusters(text: str) -> list[str]:
    try:
        import regex
    except ImportError as exc:
        raise RuntimeError("the 'regex' package is required for Unicode grapheme segmentation") from exc
    return regex.findall(r"\X", text)


def build_cluster_map(rows: list[dict]) -> dict:
    clusters = sorted({
        cluster
        for row in rows
        for cluster in grapheme_clusters(row["translation_text"])
        if is_myanmar_cluster(cluster)
    })
    capacity = PUA_END - PUA_START + 1
    if not clusters:
        raise ValueError("no Myanmar grapheme clusters found")
    if len(clusters) > capacity:
        raise ValueError(f"cluster count {len(clusters)} exceeds BMP PUA capacity {capacity}")
    entries = [
        {
            "cluster": cluster,
            "source_codepoints": [f"U+{ord(ch):04X}" for ch in cluster],
            "pua_codepoint": PUA_START + i,
            "pua": f"U+{PUA_START + i:04X}",
        }
        for i, cluster in enumerate(clusters)
    ]
    return {
        "schema_version": 1,
        "strategy": "one-PUA-per-grapheme-cluster-raqm-experimental",
        "cluster_count": len(entries),
        "pua_start": PUA_START,
        "pua_end": PUA_START + len(entries) - 1,
        "entries": entries,
        "limitations": [
            "Zawgyi is legacy/non-standard; RAQM shaping may not match Zawgyi rendering.",
            "Grapheme segmentation boundaries must be visually reviewed against real subtitle samples.",
            "This prototype does not emit Nintendo RFNT or prove in-game glyph positioning.",
        ],
    }


def transform_rows(rows: list[dict], mapping: dict, output: Path) -> dict:
    table = {entry["cluster"]: chr(entry["pua_codepoint"]) for entry in mapping["entries"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    replaced = 0
    with output.open("w", encoding="utf-8") as dst:
        for row in rows:
            parts = []
            for cluster in grapheme_clusters(row["translation_text"]):
                if is_myanmar_cluster(cluster):
                    pua = table.get(cluster)
                    if pua is None:
                        raise ValueError(f"cluster missing from map: {cluster!r}")
                    parts.append(pua)
                    replaced += 1
                else:
                    parts.append(cluster)
            converted = dict(row)
            converted["translation_text"] = "".join(parts)
            dst.write(json.dumps(converted, ensure_ascii=False) + "\n")
    return {"rows_written": len(rows), "clusters_replaced": replaced}


def rasterize(mapping: dict, font_path: Path, out_dir: Path, font_px: int) -> dict:
    require_raqm()
    out_dir.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(
        str(font_path), font_px, layout_engine=ImageFont.Layout.RAQM
    )
    manifest = []
    for entry in mapping["entries"]:
        cluster = entry["cluster"]
        bbox = font.getbbox(cluster, anchor="ls")
        left, top, right, bottom = bbox
        width, height = max(1, right - left), max(1, bottom - top)
        # Keep the baseline at -top so the whole shaped cluster is retained.
        canvas = Image.new("L", (width + 4, height + 4), 0)
        ImageDraw.Draw(canvas).text(
            (2 - left, 2 - top), cluster, font=font, fill=255, anchor="ls"
        )
        name = f"{entry['pua_codepoint']:04X}.png"
        target = out_dir / name
        canvas.save(target)
        if canvas.getbbox() is None:
            raise ValueError(f"RAQM produced an empty raster for {entry['pua']}")
        advance = float(font.getlength(cluster))
        manifest.append({
            "pua": entry["pua"],
            "cluster": cluster,
            "bbox": [left, top, right, bottom],
            "bitmap_size": [canvas.width, canvas.height],
            "advance_px": advance,
            "png": name,
            "png_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        })
    report = {
        "status": "RAQM_RASTERIZED_NOT_VISUALLY_VERIFIED",
        "raqm": bool(features.check_feature("raqm")),
        "freetype2": bool(features.check_module("freetype2")),
        "font": font_path.name,
        "font_sha256": hashlib.sha256(font_path.read_bytes()).hexdigest(),
        "font_px": font_px,
        "cluster_count": len(manifest),
        "glyphs": manifest,
        "rfnt_built": False,
        "ipa_built": False,
        "in_game_verified": False,
    }
    (out_dir / "cluster-raster-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def self_test() -> None:
    sample = "မြန်မာစာ English {0} %s"
    clusters = grapheme_clusters(sample)
    assert "".join(clusters) == sample
    assert any(is_myanmar_cluster(c) for c in clusters)
    assert any(not is_myanmar_cluster(c) for c in clusters)
    print("ZAWGYI_CLUSTER_SEGMENTATION_SELF_TEST=PASS")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--translations", action="append", type=Path)
    parser.add_argument("--font", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--transformed-out", type=Path)
    parser.add_argument("--font-px", type=int, default=28)
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return 0
    if not args.translations or not args.font or not args.out_dir or not args.transformed_out:
        parser.error("--translations, --font, --out-dir and --transformed-out are required")
    if args.font_px < 1 or args.font_px > 256:
        parser.error("--font-px must be between 1 and 256")

    rows = read_rows(args.translations)
    mapping = build_cluster_map(rows)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    mapping_path = args.out_dir / "cluster-pua-map.json"
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    transformed = transform_rows(rows, mapping, args.transformed_out)
    report = rasterize(mapping, args.font, args.out_dir / "glyphs", args.font_px)
    print(json.dumps({
        "mapping": str(mapping_path),
        "transformed": transformed,
        "raster_report": report,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
