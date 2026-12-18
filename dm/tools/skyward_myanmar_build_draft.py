#!/usr/bin/env python3
"""Merge the currently keyed Skyward Sword Myanmar draft catalogs and validate source integrity."""
from __future__ import annotations
import argparse, json, sys, tempfile
from pathlib import Path
from collections import defaultdict

def normalized_msbt_path(value):
    value=value.replace("\\\\","/")
    if "::" in value:
        value=value.split("::",1)[1]
    marker="US/Object/en_US/"
    if marker in value:
        value=value.split(marker,1)[1]
    return value.lstrip("/")

def read_jsonl(path):
    rows=[]
    with Path(path).open(encoding="utf-8") as f:
        for n,line in enumerate(f,1):
            if line.strip():
                try: rows.append(json.loads(line))
                except Exception as e: raise ValueError(f"{path}:{n}: {e}")
    return rows

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--catalog",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True)
    a=p.parse_args()
    source=read_jsonl(a.source)
    source_index={(r.get("source_file"),r.get("string_index")):r for r in source}
    by_file_label=defaultdict(list)
    by_label=defaultdict(list)
    for row in source:
        for label in row.get("labels",[]):
            by_file_label[(row.get("source_file"),label)].append(row)
            by_label[label].append(row)
    merged={}
    catalog_counts={}
    problems=[]
    # Keep this list explicit: every source-bound catalog family must be included.
    catalog_files=[]
    for pattern in ("tutorial-*-draft.json","desert-*-draft.json","town2-*-draft.json","pumpkin-*-draft.json","demo-*-draft.json","inpa-*-draft.json","goron-*-draft.json","centerfield-*-draft.json","forest-*-draft.json","mountain-*-draft.json","itemget-*-draft.json","item-name-*-draft.json","item-dowsing-*-draft.json","object-gossip-*-draft.json","dowsing-name-caption-draft.json","system-*-draft.json","speaker-*-draft.json","map-*-draft.json","kensei-*-draft.json"):
        catalog_files.extend(a.catalog.glob(pattern))
    for path in sorted(set(catalog_files)):
        # This standalone trustee-name draft duplicates TRUSTEE_ITEM labels already
        # maintained in item-dowsing-and-inventory-draft.json. Its newer wording is
        # merged into that canonical catalog; loading both would translate the same
        # MSBT source indices twice and fail strict conflict validation.
        if path.name in {
            # Older standalone dowsing catalog duplicates the same source labels
            # now maintained in item-dowsing-and-inventory-draft.json.
            "dowsing-name-caption-draft.json",
            "itemget-trustee-item-names-draft.json",
            "itemget-fire-flame-and-menu-labels-draft.json",
        }:
            continue
        doc=json.loads(path.read_text(encoding="utf-8"))
        source_file=doc.get("source") or doc.get("source_file")
        translations=doc.get("translations")
        if not isinstance(translations,dict):
            problems.append(f"{path.name}: missing translations map")
            continue
        count=0
        for label,translation in translations.items():
            matches=by_file_label.get((source_file,label),[])
            if not matches:
                # Some legacy catalogs omit the source path; label fallback is allowed only when unique.
                candidates=by_label.get(label,[])
                if source_file:
                    wanted=normalized_msbt_path(source_file)
                    matches=[r for r in candidates if normalized_msbt_path(r.get("source_file",""))==wanted]
                elif len(candidates)==1:
                    matches=candidates
            if len(matches)!=1:
                problems.append(f"{path.name}:{label}: expected one source row, found {len(matches)}")
                continue
            if not isinstance(translation,str) or not translation.strip():
                problems.append(f"{path.name}:{label}: empty/non-string translation")
                continue
            row=dict(matches[0]); row["translation_text"]=translation
            key=(row["source_file"],row["string_index"])
            if key in merged:
                if merged[key]["translation_text"] != translation:
                    problems.append(f"{path.name}:{label}: conflicting translation for {key}")
                else:
                    problems.append(f"{path.name}:{label}: duplicate translation for {key}")
                continue
            merged[key]=row; count+=1
        catalog_counts[path.name]=count
    # The Action catalog already carries exact source indices and raw bytes.
    action_path=a.catalog/"translations"/"action-001-Action.my-MM.jsonl"
    if action_path.exists():
        for row in read_jsonl(action_path):
            if "translation_text" not in row:
                problems.append(f"{action_path.name}: missing translation_text")
                continue
            key=(row.get("source_file"),row.get("string_index"))
            if key in merged:
                problems.append(f"{action_path.name}: duplicate translation for {key}")
                continue
            canonical=source_index.get(key)
            if canonical is None:
                problems.append(f"{action_path.name}: no source row for {key}")
                continue
            merged[key]=dict(canonical,translation_text=row["translation_text"])
        catalog_counts[action_path.name]=sum(1 for _ in read_jsonl(action_path))
    else:
        problems.append("missing translations/action-001-Action.my-MM.jsonl")
    ordered=sorted(merged.values(),key=lambda r:(r["source_file"],r["string_index"]))
    # Ensure the source records used by the output are exactly the same records.
    subset=[]
    for row in ordered:
        src=source_index.get((row.get("source_file"),row.get("string_index")))
        if src is None:
            problems.append(f"output row has no source match: {row.get('source_file')}:{row.get('string_index')}")
        else:
            subset.append(src)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.report.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in ordered),encoding="utf-8")
    # Reuse the repository's strict validator against the exact matched source subset.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from skyward_myanmar_validate import validate
    validation=validate(subset,ordered)
    report={
      "schema_version":1,
      "source_rows_total":len(source),
      "source_nonblank_rows":sum(bool(r.get("source_text","").strip()) for r in source),
      "draft_translation_rows":len(ordered),
      "draft_coverage_percent":round(100*len(ordered)/max(1,sum(bool(r.get("source_text","").strip()) for r in source)),2),
      "catalog_counts":catalog_counts,
      "unmatched_or_duplicate_problems":problems,
      "integrity_validation":validation,
      "passed":not problems and validation["passed"]
    }
    a.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("integrity_validation",)},ensure_ascii=False,indent=2))
    print(f"INTEGRITY_VALIDATION passed={validation['passed']} errors={validation['error_count']} warnings={validation['warning_count']}")
    # Emit diagnostic metadata only; never print translated/source text.
    if validation.get("errors"):
        source_lookup={(r.get("source_file"),r.get("string_index")):r for r in subset}
        translated_lookup={(r.get("source_file"),r.get("string_index")):r for r in ordered}
        details=[]
        for error in validation["errors"][:50]:
            item=dict(error); key=tuple(error.get("key", []))
            src=source_lookup.get(key, {}); dst=translated_lookup.get(key, {})
            item["labels"]=src.get("labels", [])
            if error.get("code") == "control_tags_changed":
                import re
                tag_re=re.compile(r"⟦(?:CTRL|END)(?::[^⟧]*)?⟧")
                item["source_control_tags"]=tag_re.findall(src.get("source_text", ""))
                item["translation_control_tags"]=tag_re.findall(dst.get("translation_text", ""))
            details.append(item)
        print("INTEGRITY_ERROR_DETAILS=" + json.dumps(details, ensure_ascii=False))
    if problems: print("\n".join(problems[:100]))
    return 0 if report["passed"] else 1

if __name__=="__main__":
    raise SystemExit(main())
