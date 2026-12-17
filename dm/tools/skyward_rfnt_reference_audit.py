#!/usr/bin/env python3
"""Metadata-only match of layout font references to private RFNT inventories."""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def norm(value: str) -> str:
    return value.replace("\\", "/").strip("/").casefold()


def read_manifest(path: Path | None, label: str) -> list[dict]:
    if path is None or not path.is_file():
        return []
    rows = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or not isinstance(row.get("source_file"), str):
            raise ValueError(f"invalid {label} font manifest row {line_no}")
        rows.append(row)
    return rows


def audit(layout_report: dict, direct_report: dict, nested_manifest: Path,
          alias_manifest: Path | None = None) -> dict:
    nested_rows = read_manifest(nested_manifest, "nested")
    alias_rows = read_manifest(alias_manifest, "alias")
    aliases = {
        row["source_file"]: row for row in alias_rows
        if row.get("diagnostic_alias") is True
    }
    candidates = []
    for row in direct_report.get("files", []):
        if row.get("kind") == "font_candidate":
            candidates.append(row.get("path", ""))
    candidates.extend(row["source_file"] for row in nested_rows)
    candidates.extend(row["source_file"] for row in alias_rows)
    candidates = sorted(set(x for x in candidates if isinstance(x, str) and x))

    def basename(path: str) -> str:
        return norm(path).split("::")[-1].rsplit("/", 1)[-1]

    refs = layout_report.get("font_references", [])
    results = []
    for ref in refs:
        reference = ref.get("font_reference", "")
        source = ref.get("source_file", "")
        target = norm(reference)
        # A bare BRLYT font name is not a path: do not match it against every
        # locale by suffix. Only path-qualified references get global exact-path
        # matching; bare names use archive/locale-aware resolution below.
        exact = ([x for x in candidates if norm(x) == target or norm(x).endswith("/" + target)]
                 if "/" in target else [])
        resolution = "EXACT_PATH"
        if not exact and "::" in source:
            # BRLYT resources in an archive can resolve to a sibling font in
            # that same archive. Never match a same-named font in another locale.
            archive = source.split("::", 1)[0]
            local = [x for x in candidates
                     if "::" in x and x.split("::", 1)[0] == archive
                     and basename(x) == target.rsplit("/", 1)[-1]]
            if local:
                exact, resolution = local, "SAME_ARCHIVE"
        if not exact and "/" not in target and target.endswith(".brfnt"):
            # Skyward Sword HD is scanned from the US English RomFS. Prefer
            # that locale's font over same-basename assets in other locales.
            us_locale = f"us/font/en_us/{target}"
            exact = [x for x in candidates if norm(x) == us_locale]
            if exact:
                resolution = "US_ENGLISH_LOCALE"
            else:
                global_font = f"font/{target}"
                exact = [x for x in candidates if norm(x) == global_font]
                if exact:
                    resolution = "GLOBAL_ENGLISH_FONT"
        if not exact and target.endswith(".brfna"):
            # BRFNA is a distinct Nintendo bitmap-font container, not RFNT.
            # Report it separately instead of incorrectly treating it as a
            # missing RFNT or silently aliasing a differently named asset.
            brfna_candidates = [x for x in candidates if x.lower().endswith(".brfna")]
            results.append({
                "layout_source": source,
                "font_reference": reference,
                "match_count": 0,
                "matched_sources": [],
                "candidate_brfna_assets": brfna_candidates,
                "status": "SEPARATE_FORMAT",
                "resolution": "BRFNA_REQUIRES_INDEPENDENT_NAME_AND_FORMAT_AUDIT",
            })
            continue
        if not exact and "/" not in target:
            # Keep a unique basename fallback for common archive-loaded fonts
            # such as MenuOptions.arc::font/normal_01.brfnt.
            by_name = [x for x in candidates if basename(x) == target]
            if len(by_name) == 1:
                exact, resolution = by_name, "UNIQUE_BASENAME"
            elif len(by_name) > 1:
                exact, resolution = by_name, "AMBIGUOUS_BASENAME"
        alias = aliases.get(exact[0]) if len(exact) == 1 else None
        if alias:
            status = "DIAGNOSTIC_ALIAS"
            resolution = "EXPLICIT_DIAGNOSTIC_ALIAS"
        else:
            status = "MATCH" if len(exact) == 1 else ("AMBIGUOUS" if exact else "UNMATCHED")
        result_row = {
            "layout_source": source,
            "font_reference": reference,
            "match_count": len(exact),
            "matched_sources": exact[:20],
            "status": status,
            "resolution": resolution if exact else "NO_SUPPORTED_CANDIDATE",
        }
        if alias:
            result_row["diagnostic_alias"] = True
            result_row["template_source"] = alias.get("template_source")
            result_row["equivalence_verified"] = False
        results.append(result_row)
    counts = {key: sum(row["status"] == key for row in results)
              for key in ("MATCH", "AMBIGUOUS", "UNMATCHED", "DIAGNOSTIC_ALIAS", "SEPARATE_FORMAT")}
    return {
        "schema_version": 3,
        "reference_count": len(results),
        "candidate_font_count": len(candidates),
        "counts": counts,
        "references": results,
        "note": "US English locale-aware RFNT matching. Explicit generated aliases are reported as DIAGNOSTIC_ALIAS, never as verified equivalence. BRFNA references are reported separately and are not treated as RFNT replacements.",
    }

def self_test():
    layout = {"font_references": [
        {"source_file": "Layout/DoButton.arc::blyt/a.brlyt", "font_reference": "normal_00.brfnt"},
        {"source_file": "Layout/MenuOptions.arc::blyt/b.brlyt", "font_reference": "normal_00.brfnt"},
        {"source_file": "SKB/sofkeybd.arc::blyt/k.brlyt", "font_reference": "WiiBitmapFontType1.brfna"},
        {"source_file": "Layout/EndRoll.arc::blyt/e.brlyt", "font_reference": "normal_01_en.brfnt"},
        {"source_file": "Layout/Missing.arc::blyt/m.brlyt", "font_reference": "missing.brfnt"},
    ]}
    direct = {"files": [
        {"path": "US/Font/en_US/normal_00.brfnt", "kind": "font_candidate"},
        {"path": "Font/normal_00_en.brfnt", "kind": "font_candidate"},
        {"path": "SKB/wbf1.brfna", "kind": "font_candidate"},
    ]}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "manifest.jsonl"
        manifest.write_text(json.dumps({"source_file": "Layout/MenuOptions.arc::font/normal_00.brfnt"}) + "\n",
                            encoding="utf-8")
        aliases = Path(tmp) / "aliases.jsonl"
        aliases.write_text(json.dumps({
            "source_file": "Layout/EndRoll.arc::font/normal_01_en.brfnt",
            "diagnostic_alias": True,
            "template_source": "Layout/MenuOptions.arc::font/normal_01.brfnt",
        }) + "\n", encoding="utf-8")
        result = audit(layout, direct, manifest, aliases)
    statuses = [row["status"] for row in result["references"]]
    assert statuses == ["MATCH", "MATCH", "SEPARATE_FORMAT", "DIAGNOSTIC_ALIAS", "UNMATCHED"], (statuses, result)
    assert result["references"][0]["resolution"] == "US_ENGLISH_LOCALE"
    assert result["references"][1]["resolution"] == "SAME_ARCHIVE"
    assert result["references"][3]["equivalence_verified"] is False
    assert result["counts"]["DIAGNOSTIC_ALIAS"] == 1
    assert result["counts"]["SEPARATE_FORMAT"] == 1
    print("RFNT_REFERENCE_AUDIT_SELF_TEST=PASS")

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--layouts", type=Path)
    ap.add_argument("--direct-inventory", type=Path)
    ap.add_argument("--nested-manifest", type=Path)
    ap.add_argument("--alias-manifest", type=Path,
                    help="Optional manifest containing explicit diagnostic aliases; these never count as verified matches")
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
                   args.nested_manifest, args.alias_manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"reference_count": result["reference_count"],
                      "candidate_font_count": result["candidate_font_count"],
                      "counts": result["counts"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
