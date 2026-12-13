#!/usr/bin/env python3
"""Build a deterministic private PUA map for precomposed Myanmar grapheme glyphs.

The mapping file contains Myanmar cluster text and stays private on the runner.
Only the count/range metadata report is suitable for CI artifact upload.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import regex

MYANMAR_RANGES = ((0x1000, 0x109F), (0xA9E0, 0xA9FF), (0xAA60, 0xAA7F))
PUA_START = 0xE000
PUA_END = 0xF8FF


def is_myanmar_cluster(value: str) -> bool:
    return any(any(lo <= ord(ch) <= hi for lo, hi in MYANMAR_RANGES)
               for ch in value)


def catalog_texts(catalog: Path):
    patterns = (
        "tutorial-*-draft.json", "desert-*-draft.json", "town2-*-draft.json",
        "pumpkin-*-draft.json", "demo-*-draft.json", "inpa-*-draft.json",
        "goron-*-draft.json", "centerfield-*-draft.json", "forest-*-draft.json",
        "mountain-*-draft.json", "itemget-*-draft.json", "item-name-*-draft.json",
        "dowsing-name-caption-draft.json", "system-*-draft.json",
        "speaker-*-draft.json", "map-*-draft.json", "kensei-*-draft.json",
    )
    seen = set()
    for pattern in patterns:
        for path in sorted(catalog.glob(pattern)):
            if path in seen:
                continue
            seen.add(path)
            doc = json.loads(path.read_text(encoding="utf-8"))
            translations = doc.get("translations", {})
            if isinstance(translations, dict):
                for value in translations.values():
                    if isinstance(value, str):
                        yield value
    action = catalog / "translations" / "action-001-Action.my-MM.jsonl"
    if action.is_file():
        for line in action.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            value = row.get("translation_text")
            if isinstance(value, str):
                yield value


def build_map(texts: list[str]) -> dict:
    clusters = set()
    codepoints = set()
    for text in texts:
        for cluster in regex.findall(r"\X", text):
            if is_myanmar_cluster(cluster):
                clusters.add(cluster)
                codepoints.update(ord(ch) for ch in cluster if is_myanmar_cluster(ch))
    ordered = sorted(clusters, key=lambda s: tuple(ord(c) for c in s))
    capacity = PUA_END - PUA_START + 1
    if len(ordered) > capacity:
        raise ValueError(f"PUA capacity exceeded: {len(ordered)} > {capacity}")
    entries = [
        {"pua": f"U+{PUA_START + i:04X}",
         "codepoint": PUA_START + i,
         "cluster": cluster}
        for i, cluster in enumerate(ordered)
    ]
    return {
        "schema_version": 1,
        "strategy": "one-PUA-codepoint-per-precomposed-grapheme-cluster",
        "pua_start": f"U+{PUA_START:04X}",
        "pua_end": f"U+{PUA_START + len(entries) - 1:04X}" if entries else None,
        "cluster_count": len(entries),
        "myanmar_codepoint_count": len(codepoints),
        "entries": entries,
    }


def transform_records(input_path: Path, output_path: Path, mapping: dict) -> dict:
    pua_by_cluster = {entry["cluster"]: chr(entry["codepoint"]) for entry in mapping["entries"]}
    transformed = 0
    remaining_myanmar = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with input_path.open(encoding="utf-8") as source, output_path.open("w", encoding="utf-8") as target:
        for line_no, line in enumerate(source, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            value = row.get("translation_text")
            if not isinstance(value, str):
                raise ValueError(f"{input_path}:{line_no}: missing translation_text")
            pieces = []
            for cluster in regex.findall(r"\\X", value):
                replacement = pua_by_cluster.get(cluster)
                if replacement is not None:
                    pieces.append(replacement)
                    transformed += 1
                else:
                    pieces.append(cluster)
                    if is_myanmar_cluster(cluster):
                        remaining_myanmar += 1
            row["translation_text"] = "".join(pieces)
            target.write(json.dumps(row, ensure_ascii=False) + "\\n")
    if remaining_myanmar:
        raise ValueError(f"unmapped Myanmar grapheme clusters remain: {remaining_myanmar}")
    return {"records_written": transformed, "remaining_myanmar_clusters": remaining_myanmar}


def self_test():
    sample = ["မြန်မာစာ", "မြန်မာစာ ⟦CTRL:0:3:0000⟧"]
    mapping = build_map(sample)
    assert mapping["cluster_count"] == 6, mapping["cluster_count"]
    assert mapping["myanmar_codepoint_count"] > 0
    assert mapping["entries"][0]["pua"] == "U+E000"
    by_cluster = {entry["cluster"]: chr(entry["codepoint"]) for entry in mapping["entries"]}
    sample_text = "မြန်မာစာ ⟦CTRL:0:3:0000⟧"
    converted = "".join(by_cluster.get(cluster, cluster) for cluster in regex.findall(r"\\X", sample_text))
    assert "⟦CTRL:0:3:0000⟧" in converted
    assert not any(is_myanmar_cluster(cluster) for cluster in regex.findall(r"\\X", converted))
    print("MYANMAR_PUA_MAP_SELF_TEST=PASS")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", type=Path)
    ap.add_argument("--mapping-out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--translations-in", type=Path)
    ap.add_argument("--translations-out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.catalog is None or args.mapping_out is None or args.report is None:
        ap.error("--catalog, --mapping-out and --report are required")
    texts = list(catalog_texts(args.catalog))
    mapping = build_map(texts)
    args.mapping_out.parent.mkdir(parents=True, exist_ok=True)
    args.mapping_out.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
    transform_summary = None
    if bool(args.translations_in) != bool(args.translations_out):
        ap.error("--translations-in and --translations-out must be used together")
    if args.translations_in:
        transform_summary = transform_records(args.translations_in, args.translations_out, mapping)
    report = {
        "schema_version": 1,
        "status": "PASS",
        "translation_text_count": len(texts),
        "unique_myanmar_grapheme_clusters": mapping["cluster_count"],
        "unique_myanmar_codepoints": mapping["myanmar_codepoint_count"],
        "pua_start": mapping["pua_start"],
        "pua_end": mapping["pua_end"],
        "pua_capacity": PUA_END - PUA_START + 1,
        "mapping_file_private": True,
        "translation_transform": transform_summary,
        "note": "Metadata only. The PUA-to-cluster mapping contains text and must not be uploaded.",
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "note"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
