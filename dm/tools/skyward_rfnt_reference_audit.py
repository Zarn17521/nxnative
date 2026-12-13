#!/usr/bin/env python3
"""Metadata-only match of layout font references to private RFNT inventories."""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def norm(value: str) -> str:
    return value.replace("\\", "/").strip("/").casefold()


def audit(layout_report: dict, direct_report: dict, nested_manifest: Path) -> dict:
    nested = []
    if nested_manifest.is_file():
        for line_no, line in enumerate(nested_manifest.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("source_file"), str):
                raise ValueError(f"invalid nested font manifest row {line_no}")
            nested.append(row["source_file"])
    candidates = []
    for row in direct_report.get("files", []):
        if row.get("kind") == "font_candidate":
            candidates.append(row.get("path", ""))
    candidates.extend(nested)
    candidates = sorted(set(x for x in candidates if isinstance(x, str) and x))
    refs = layout_report.get("font_references", [])
    results = []
    for ref in refs:
        reference = ref.get("font_reference", "")
        source = ref.get("source_file", "")
        target = norm(reference)
        exact = [x for x in candidates if norm(x) == target or norm(x).endswith("/" + target)]
        if not exact:
            base = target.rsplit("/", 1)[-1]
            exact = [x for x in candidates
                     if norm(x).split("::")[-1].rsplit("/", 1)[-1] == base]
        results.append({
            "layout_source": source,
            "font_reference": reference,
            "match_count": len(exact),
            "matched_sources": exact[:20],
            "status": "MATCH" if len(exact) == 1 else ("AMBIGUOUS" if exact else "UNMATCHED"),
        })
    counts = {key: sum(row["status"] == key for row in results)
              for key in ("MATCH", "AMBIGUOUS", "UNMATCHED")}
    return {
        "schema_version": 1,
        "reference_count": len(results),
        "candidate_font_count": len(candidates),
        "counts": counts,
        "references": results,
        "note": "Paths and match counts only; no font bytes, glyph data, or text strings are included.",
    }


def self_test():
    layout = {"font_references": [
        {"source_file": "layout.bflyt", "font_reference": "US/Font/en_US/main.brfnt"},
        {"source_file": "other.bflyt", "font_reference": "missing.brfnt"},
    ]}
    direct = {"files": [{"path": "US/Font/en_US/main.brfnt", "kind": "font_candidate"}]}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "manifest.jsonl"
        manifest.write_text("", encoding="utf-8")
        result = audit(layout, direct, manifest)
    assert result["counts"] == {"MATCH": 1, "AMBIGUOUS": 0, "UNMATCHED": 1}
    print("RFNT_REFERENCE_AUDIT_SELF_TEST=PASS")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--layouts", type=Path)
    ap.add_argument("--direct-inventory", type=Path)
    ap.add_argument("--nested-manifest", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.layouts, args.direct_inventory, args.nested_manifest, args.out)):
        ap.error("--layouts, --direct-inventory, --nested-manifest and --out are required")
    result = audit(json.loads(args.layouts.read_text(encoding="utf-8")),
                   json.loads(args.direct_inventory.read_text(encoding="utf-8")),
                   args.nested_manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"reference_count": result["reference_count"],
                      "candidate_font_count": result["candidate_font_count"],
                      "counts": result["counts"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
