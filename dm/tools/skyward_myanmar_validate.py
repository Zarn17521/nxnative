#!/usr/bin/env python3
"""Validate Skyward Sword HD Myanmar JSONL translations against extracted source rows."""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

KEY_FIELDS = ("source_file", "string_index")
TAG_RE = re.compile(r"⟦(?:CTRL|END)(?::[^⟧]*)?⟧")
PLACEHOLDER_RE = re.compile(r"%(?:\d+\$)?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[sdif]|{[0-9]+}")
MYANMAR_RE = re.compile(r"[\u1000-\u109f\uaa60-\uaa7f]")

def load_jsonl(path):
    rows = []
    with Path(path).open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip(): continue
            try: row = json.loads(line)
            except json.JSONDecodeError as exc: raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict): raise ValueError(f"{path}:{line_no}: record must be an object")
            rows.append(row)
    return rows

def row_key(row):
    missing = [field for field in KEY_FIELDS if field not in row]
    if missing: raise ValueError(f"record missing key fields: {', '.join(missing)}")
    return row["source_file"], row["string_index"]

def index_rows(rows, label):
    indexed = {}
    for row in rows:
        key = row_key(row)
        if key in indexed: raise ValueError(f"{label}: duplicate record key {key!r}")
        indexed[key] = row
    return indexed

def validate(source_rows, translated_rows, translation_field="translation_text", allow_untranslated=False):
    source, translated = index_rows(source_rows, "source"), index_rows(translated_rows, "translated")
    errors, warnings = [], []
    missing = sorted(set(source) - set(translated), key=repr)
    extra = sorted(set(translated) - set(source), key=repr)
    for key in missing: errors.append({"key": key, "code": "missing_record", "message": "translation record is missing"})
    for key in extra: errors.append({"key": key, "code": "unknown_record", "message": "translation record has no source match"})
    checked = 0
    for key in sorted(set(source) & set(translated), key=repr):
        src, dst = source[key], translated[key]; checked += 1
        if src.get("labels", []) != dst.get("labels", []):
            errors.append({"key": key, "code": "labels_changed", "message": "labels must remain identical"})
        if "raw_hex" in src and src.get("raw_hex") != dst.get("raw_hex"):
            errors.append({"key": key, "code": "raw_hex_changed", "message": "source raw_hex must remain unchanged"})
        original, result = src.get("source_text", ""), dst.get(translation_field)
        if not isinstance(original, str):
            errors.append({"key": key, "code": "bad_source_text", "message": "source_text must be a string"}); continue
        if not isinstance(result, str):
            errors.append({"key": key, "code": "missing_translation", "message": f"{translation_field} must be a string"}); continue
        if not original.strip() and result.strip():
            errors.append({"key": key, "code": "blank_source_translated", "message": "blank source rows must remain blank"}); continue
        if original.strip() and not result.strip():
            item = {"key": key, "code": "untranslated", "message": "nonblank source has no translation"}
            (warnings if allow_untranslated else errors).append(item); continue
        if TAG_RE.findall(original) != TAG_RE.findall(result):
            errors.append({"key": key, "code": "control_tags_changed", "message": "CTRL/END tags must match exactly and in order"})
        if PLACEHOLDER_RE.findall(original) != PLACEHOLDER_RE.findall(result):
            errors.append({"key": key, "code": "placeholders_changed", "message": "format placeholders must match exactly and in order"})
        if original.count("\n") != result.count("\n"):
            warnings.append({"key": key, "code": "line_break_count_changed", "message": "review text-box line wrapping"})
        if result.strip() and not MYANMAR_RE.search(result):
            warnings.append({"key": key, "code": "no_myanmar_characters", "message": "translation contains no Myanmar Unicode code point"})
    return {"schema_version": 1, "source_records": len(source_rows), "translated_records": len(translated_rows),
            "matched_records": checked, "missing_records": len(missing), "extra_records": len(extra),
            "error_count": len(errors), "warning_count": len(warnings), "errors": errors, "warnings": warnings,
            "passed": not errors}

def self_test():
    source = [{"source_file":"US/Test.msbt","string_index":4,"labels":["HELLO"],
               "source_text":"Hello ⟦CTRL:0:3:0000⟧world⟦CTRL:0:3:ffff⟧!","raw_hex":"abcd"}]
    good = [{"source_file":"US/Test.msbt","string_index":4,"labels":["HELLO"],
             "source_text":source[0]["source_text"],"raw_hex":"abcd",
             "translation_text":"မင်္ဂလာပါ ⟦CTRL:0:3:0000⟧ကမ္ဘာ⟦CTRL:0:3:ffff⟧!"}]
    assert validate(source, good)["passed"]
    assert not validate(source, [dict(good[0], translation_text="မင်္ဂလာပါ")])["passed"]
    print("SKYWARD_MYANMAR_TRANSLATION_VALIDATOR=PASS")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path); p.add_argument("--translated", type=Path)
    p.add_argument("--translation-field", default="translation_text")
    p.add_argument("--allow-untranslated", action="store_true"); p.add_argument("--report", type=Path)
    p.add_argument("--self-test", action="store_true"); a = p.parse_args()
    if a.self_test: self_test(); return 0
    if not a.source or not a.translated: p.error("--source and --translated are required unless --self-test is used")
    report = validate(load_jsonl(a.source), load_jsonl(a.translated), a.translation_field, a.allow_untranslated)
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if a.report: a.report.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if report["passed"] else 1

if __name__ == "__main__": sys.exit(main())
