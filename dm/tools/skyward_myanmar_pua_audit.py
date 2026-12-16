#!/usr/bin/env python3
"""Offline audit that Myanmar translation text is fully converted to mapped PUA codepoints."""
from __future__ import annotations
import argparse, json
from pathlib import Path

PUA_START, PUA_END = 0xE000, 0xE239
MYANMAR_RANGES = ((0x1000, 0x109F), (0xA9E0, 0xA9FF), (0xAA60, 0xAA7F))

def is_myanmar(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in MYANMAR_RANGES)

def load_mapping(path: Path) -> dict[int, str]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError("PUA mapping has no entries")
    result, clusters = {}, set()
    for row in entries:
        cp, cluster = row.get("codepoint"), row.get("cluster")
        if not isinstance(cp, int) or not PUA_START <= cp <= PUA_END:
            raise ValueError(f"PUA codepoint outside expected range: {cp!r}")
        if not isinstance(cluster, str) or not cluster or not any(is_myanmar(c) for c in cluster):
            raise ValueError(f"invalid Myanmar cluster for U+{cp:04X}")
        if cp in result or cluster in clusters:
            raise ValueError("duplicate PUA codepoint or Myanmar cluster")
        result[cp], _ = cluster, clusters.add(cluster)
    ordered = sorted(result)
    if ordered != list(range(PUA_START, PUA_START + len(ordered))):
        raise ValueError("PUA mapping must be contiguous from U+E000")
    if doc.get("cluster_count") != len(result):
        raise ValueError("mapping cluster_count does not match entries")
    return result

def audit(mapping_path: Path, translations_path: Path) -> dict:
    mapping = load_mapping(mapping_path)
    records = pua_count = 0
    used, failures = set(), []
    with translations_path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip(): continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("translation_text"), str):
                raise ValueError(f"{translations_path}:{line_no}: missing translation_text")
            records += 1
            for ch in row["translation_text"]:
                cp = ord(ch)
                if is_myanmar(ch):
                    failures.append({"line": line_no, "kind": "unconverted_myanmar", "codepoint": f"U+{cp:04X}"})
                elif PUA_START <= cp <= PUA_END:
                    if cp not in mapping:
                        failures.append({"line": line_no, "kind": "unmapped_pua", "codepoint": f"U+{cp:04X}"})
                    else:
                        used.add(cp); pua_count += 1
                if len(failures) >= 50: break
            if len(failures) >= 50: break
    return {"schema_version": 1, "status": "PASS" if records and not failures else "FAIL",
            "translation_record_count": records, "pua_mapping_count": len(mapping),
            "pua_range": f"U+{PUA_START:04X}..U+{max(mapping):04X}",
            "pua_characters_in_translations": pua_count, "distinct_pua_codepoints_used": len(used),
            "unconverted_myanmar_or_unmapped_pua_count": len(failures), "failures": failures,
            "private_translation_text_exported": False}

def self_test() -> None:
    mapping = {PUA_START: "မြ", PUA_START + 1: "န်"}
    sample = chr(PUA_START) + chr(PUA_START + 1) + " Zelda"
    assert not any(is_myanmar(ch) for ch in sample)
    assert all(ord(ch) in mapping for ch in sample if PUA_START <= ord(ch) <= PUA_END)
    assert any(is_myanmar(ch) for ch in "မြန်မာ")
    print("SKYWARD_MYANMAR_PUA_AUDIT_SELF_TEST=PASS")

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mapping", type=Path); ap.add_argument("--translations", type=Path)
    ap.add_argument("--report", type=Path); ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test: self_test(); return 0
    if not args.mapping or not args.translations or not args.report:
        ap.error("--mapping, --translations and --report are required")
    report = audit(args.mapping, args.translations)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "failures"}, ensure_ascii=False))
    if report["status"] != "PASS":
        print(json.dumps({"failures": report["failures"]}, ensure_ascii=False)); return 1
    return 0

if __name__ == "__main__": raise SystemExit(main())
