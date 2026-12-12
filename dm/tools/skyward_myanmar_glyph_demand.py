#!/usr/bin/env python3
"""Estimate Myanmar grapheme-cluster glyph demand in the Skyward Sword draft catalog.

Metadata-only feasibility check; it never reads or modifies game assets.
Requires the third-party 'regex' package for Unicode grapheme segmentation (\X).
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import regex

MYANMAR = regex.compile(r"[\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f]")
CONTROL = re.compile(r"⟦(?:CTRL|END)(?::[^⟧]*)?⟧")


def collect_texts(catalog: Path) -> tuple[list[str], int, int]:
    texts: list[str] = []
    source_files = 0
    records = 0
    for path in sorted(catalog.rglob("*-draft.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        translations = doc.get("translations")
        if isinstance(translations, dict):
            values = [v for v in translations.values() if isinstance(v, str)]
            texts.extend(values)
            records += len(values)
            source_files += 1
    translation_dir = catalog / "translations"
    if translation_dir.exists():
        for path in sorted(translation_dir.glob("*.jsonl")):
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    value = row.get("translation_text")
                    if isinstance(value, str):
                        texts.append(value)
                        records += 1
            source_files += 1
    return texts, source_files, records


def analyze(texts: list[str], capacity: int) -> dict:
    cleaned = [CONTROL.sub("", value) for value in texts]
    myanmar_strings = [value for value in cleaned if MYANMAR.search(value)]
    codepoints = Counter(
        ch for value in myanmar_strings for ch in value if MYANMAR.fullmatch(ch)
    )
    clusters: Counter[str] = Counter()
    for value in myanmar_strings:
        for cluster in regex.findall(r"\X", value):
            if MYANMAR.search(cluster):
                clusters[cluster] += 1
    by_length = Counter(len(cluster) for cluster in clusters)
    return {
        "translation_record_count": len(texts),
        "records_with_myanmar": len(myanmar_strings),
        "unique_myanmar_codepoint_count": len(codepoints),
        "unique_myanmar_grapheme_cluster_count": len(clusters),
        "total_myanmar_grapheme_cluster_occurrences": sum(clusters.values()),
        "max_codepoints_in_one_grapheme_cluster": max(by_length, default=0),
        "cluster_codepoint_length_distribution": {
            str(k): by_length[k] for k in sorted(by_length)
        },
        "candidate_glyph_capacity": capacity,
        "capacity_shortfall_if_one_glyph_per_unique_cluster": max(0, len(clusters) - capacity),
        "capacity_sufficient_for_one_glyph_per_unique_cluster": len(clusters) <= capacity,
        "top_cluster_samples": [
            {"cluster": cluster, "occurrences": count,
             "codepoints": [f"U+{ord(ch):04X}" for ch in cluster]}
            for cluster, count in clusters.most_common(32)
        ],
        "note": (
            "A grapheme cluster may require several positioned glyphs with a shaping engine. "
            "This count estimates a one-precomposed-glyph-per-cluster fallback only; it does "
            "not prove renderer compatibility or fit in the actual RFNT font."
        ),
    }


def self_test() -> None:
    sample = ["မြန်မာစာ", "ကျေးဇူးတင်ပါတယ်", "ကြိုးစားပါ", "A ခလုတ်ကို နှိပ်ပါ"]
    result = analyze(sample, 346)
    assert result["records_with_myanmar"] == 4
    assert result["unique_myanmar_codepoint_count"] > 0
    assert result["unique_myanmar_grapheme_cluster_count"] > 0
    assert result["max_codepoints_in_one_grapheme_cluster"] >= 2
    print("MYANMAR_GRAPHEME_DEMAND_SELF_TEST=PASS")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--capacity", type=int, default=346)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.catalog is None or args.out is None:
        parser.error("--catalog and --out are required unless --self-test is used")
    texts, source_files, records = collect_texts(args.catalog)
    report = {
        "schema_version": 1,
        "catalog_root": args.catalog.name,
        "catalog_source_file_count": source_files,
        **analyze(texts, args.capacity),
    }
    report["translation_record_count"] = records
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "catalog_source_file_count": source_files,
        "translation_record_count": records,
        "records_with_myanmar": report["records_with_myanmar"],
        "unique_myanmar_codepoint_count": report["unique_myanmar_codepoint_count"],
        "unique_myanmar_grapheme_cluster_count": report["unique_myanmar_grapheme_cluster_count"],
        "candidate_glyph_capacity": args.capacity,
        "capacity_sufficient": report["capacity_sufficient_for_one_glyph_per_unique_cluster"],
        "report": str(args.out),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
