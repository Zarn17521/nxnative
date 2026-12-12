#!/usr/bin/env python3
"""Metadata-only HarfBuzz shaping probe for the Skyward Sword HD Myanmar draft.

The Noto font is supplied at runtime and is never copied into the repository or
uploaded as an artifact. The report contains glyph IDs/positions and codepoints,
not translated text or font/atlas data.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import regex
import uharfbuzz as hb
from fontTools.ttLib import TTFont

from skyward_myanmar_glyph_demand import CONTROL, collect_texts

MYANMAR_RUN = regex.compile(r"(?:\p{Script=Myanmar}|\u200c|\u200d)+")


def font_features(path: Path) -> tuple[str, int, list[str]]:
    tt = TTFont(path, lazy=True)
    name = tt["name"].getDebugName(4) or tt["name"].getDebugName(1) or path.name
    upem = tt["head"].unitsPerEm
    features: list[str] = []
    for tag in ("GSUB", "GPOS"):
        if tag in tt:
            feature_list = getattr(tt[tag].table, "FeatureList", None)
            if feature_list is not None:
                features.extend(record.FeatureTag for record in feature_list.FeatureRecord)
    tt.close()
    return name, upem, sorted(set(features))


def shape_runs(texts: list[str], font_path: Path) -> dict:
    font_data = font_path.read_bytes()
    face = hb.Face(font_data)
    font = hb.Font(face)
    hb.ot_font_set_funcs(font)
    upem = face.upem
    font.scale = (upem, upem)

    glyph_ids: set[int] = set()
    missing_glyphs = 0
    shaped_glyph_count = 0
    run_count = 0
    unique_runs: set[str] = set()
    run_glyph_histogram: Counter[int] = Counter()
    offset_nonzero_count = 0
    advances_zero_count = 0
    position_patterns: dict[int, set[tuple[int, int, int, int]]] = {}
    samples: list[dict] = []
    source_codepoints: set[int] = set()
    unique_clusters: set[str] = set()
    cluster_signatures: set[tuple] = set()
    cluster_glyph_ids: set[int] = set()
    multi_glyph_clusters = 0
    single_glyph_clusters = 0
    max_glyphs_per_cluster = 0
    clusters_with_offsets = 0
    cluster_samples: list[dict] = []

    def shape_one(value: str):
        buf = hb.Buffer()
        buf.add_str(value)
        buf.direction = "ltr"
        buf.script = "Mymr"
        buf.language = "my"
        hb.shape(font, buf)
        return buf.glyph_infos, buf.glyph_positions

    for raw in texts:
        cleaned = CONTROL.sub("", raw)
        for run in MYANMAR_RUN.findall(cleaned):
            run_count += 1
            unique_runs.add(run)
            source_codepoints.update(ord(ch) for ch in run)
            infos, positions = shape_one(run)
            ids = [info.codepoint for info in infos]
            glyph_ids.update(ids)
            shaped_glyph_count += len(ids)
            missing_glyphs += sum(gid == 0 for gid in ids)
            run_glyph_histogram[len(ids)] += 1
            for info, pos in zip(infos, positions):
                offset_nonzero_count += bool(pos.x_offset or pos.y_offset)
                advances_zero_count += pos.x_advance == 0
                position_patterns.setdefault(info.codepoint, set()).add(
                    (pos.x_advance, pos.y_advance, pos.x_offset, pos.y_offset)
                )
            if len(samples) < 32:
                samples.append({
                    "input_codepoints": [f"U+{ord(ch):04X}" for ch in run],
                    "glyph_ids": ids,
                    "positions": [
                        {"x_advance": p.x_advance, "y_advance": p.y_advance,
                         "x_offset": p.x_offset, "y_offset": p.y_offset}
                        for p in positions
                    ],
                })

            for cluster in regex.findall(r"\X", run):
                if not MYANMAR_RUN.fullmatch(cluster) or cluster in unique_clusters:
                    continue
                unique_clusters.add(cluster)
                c_infos, c_positions = shape_one(cluster)
                c_ids = [info.codepoint for info in c_infos]
                cluster_glyph_ids.update(c_ids)
                max_glyphs_per_cluster = max(max_glyphs_per_cluster, len(c_ids))
                if len(c_ids) == 1:
                    single_glyph_clusters += 1
                else:
                    multi_glyph_clusters += 1
                if any(p.x_offset or p.y_offset for p in c_positions):
                    clusters_with_offsets += 1
                signature = tuple(
                    (info.codepoint, p.x_advance, p.y_advance, p.x_offset, p.y_offset)
                    for info, p in zip(c_infos, c_positions)
                )
                cluster_signatures.add(signature)
                if len(cluster_samples) < 64:
                    cluster_samples.append({
                        "input_codepoints": [f"U+{ord(ch):04X}" for ch in cluster],
                        "glyph_ids": c_ids,
                        "positions": [
                            {"x_advance": p.x_advance, "y_advance": p.y_advance,
                             "x_offset": p.x_offset, "y_offset": p.y_offset}
                            for p in c_positions
                        ],
                    })

    name, _, features = font_features(font_path)
    pattern_counts = [len(v) for v in position_patterns.values()]
    return {
        "font_family": name,
        "font_file_name": font_path.name,
        "font_units_per_em": upem,
        "opentype_layout_features": features,
        "myanmar_run_count": run_count,
        "unique_myanmar_run_count": len(unique_runs),
        "unique_myanmar_codepoint_count": len(source_codepoints),
        "source_myanmar_codepoints": [f"U+{cp:04X}" for cp in sorted(source_codepoints)],
        "shaped_glyph_output_count": shaped_glyph_count,
        "unique_shaped_glyph_id_count": len(glyph_ids),
        "unique_shaped_glyph_ids": sorted(glyph_ids),
        "missing_glyph_output_count": missing_glyphs,
        "glyph_outputs_with_nonzero_position_offset": offset_nonzero_count,
        "glyph_outputs_with_zero_x_advance": advances_zero_count,
        "glyph_ids_with_multiple_position_patterns": sum(n > 1 for n in pattern_counts),
        "max_position_patterns_for_one_glyph_id": max(pattern_counts, default=0),
        "run_glyph_count_distribution": {
            str(k): run_glyph_histogram[k] for k in sorted(run_glyph_histogram)
        },
        "unique_grapheme_cluster_count": len(unique_clusters),
        "unique_cluster_shape_signature_count": len(cluster_signatures),
        "unique_cluster_output_glyph_id_count": len(cluster_glyph_ids),
        "unique_clusters_shaping_to_one_glyph": single_glyph_clusters,
        "unique_clusters_shaping_to_multiple_glyphs": multi_glyph_clusters,
        "max_glyph_outputs_for_one_cluster": max_glyphs_per_cluster,
        "unique_clusters_with_nonzero_position_offsets": clusters_with_offsets,
        "sample_runs_metadata_only": samples,
        "sample_clusters_metadata_only": cluster_samples,
        "note": (
            "HarfBuzz/Noto output is a shaping reference only. It does not prove the "
            "game's RFNT renderer implements OpenType GSUB/GPOS or can consume these "
            "positioned glyph runs. Cluster-level shaping is isolated per Unicode "
            "grapheme for a bounded feasibility estimate. The report contains no "
            "translation strings or font/atlas bytes."
        ),
    }

def self_test() -> None:
    assert MYANMAR_RUN.findall("Aမြန်မာစာ B") == ["မြန်မာစာ"]
    print("MYANMAR_SHAPING_PROBE_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", type=Path)
    ap.add_argument("--font", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.catalog is None or args.font is None or args.out is None:
        ap.error("--catalog, --font and --out are required unless --self-test is used")
    texts, source_files, records = collect_texts(args.catalog)
    result = {
        "schema_version": 1,
        "catalog_source_file_count": source_files,
        "translation_record_count": records,
        **shape_runs(texts, args.font),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "translation_record_count": records,
        "myanmar_run_count": result["myanmar_run_count"],
        "unique_myanmar_run_count": result["unique_myanmar_run_count"],
        "unique_myanmar_codepoint_count": result["unique_myanmar_codepoint_count"],
        "unique_shaped_glyph_id_count": result["unique_shaped_glyph_id_count"],
        "missing_glyph_output_count": result["missing_glyph_output_count"],
        "glyph_outputs_with_nonzero_position_offset": result["glyph_outputs_with_nonzero_position_offset"],
        "report": str(args.out),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
