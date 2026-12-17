#!/usr/bin/env python3
"""Cross-check private US English MSBT extraction against AeonSake's parsed SSHD data.

The external data is downloaded to an ephemeral CI runner. Only aggregate metadata
and mismatch counts are written to the report; no game text or proprietary assets
are copied into the repository or uploaded.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

FUN_TAG = re.compile(r"\{\{.*?\}\}", re.DOTALL)
MSBT_TAG = re.compile(r"⟦(?:CTRL|END)(?::[^⟧]*)?⟧")


def normalized_asset_path(value: str) -> str:
    value = value.replace("\\", "/")
    if "::" in value:
        value = value.split("::", 1)[1]
    value = value.strip("/")
    if value.endswith(".msbt.json"):
        value = value[:-5]
    return value.casefold()


def visible_text(value: str) -> str:
    value = FUN_TAG.sub("", value)
    value = MSBT_TAG.sub("", value)
    return value.replace("\r\n", "\n").replace("\r", "\n")


def load_source(path: Path):
    by_asset = defaultdict(dict)
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            asset = normalized_asset_path(str(row.get("source_file", "")))
            labels = row.get("labels") or []
            for label in labels:
                if label in by_asset[asset]:
                    raise ValueError(f"duplicate source label {label!r} in {asset} at line {line_no}")
                by_asset[asset][label] = row
    return by_asset


def load_parsed(path: Path, locale: str):
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"{path}: cannot parse JSON: {exc}") from exc
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected a JSON array")
    out = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("label"), str):
            raise ValueError(f"{path}: invalid row {index}")
        label = row["label"]
        if label in out:
            raise ValueError(f"{path}: duplicate parsed label {label!r}")
        locales = row.get("locale")
        if not isinstance(locales, dict) or not isinstance(locales.get(locale), str):
            raise ValueError(f"{path}: row {label!r} has no string locale {locale}")
        out[label] = locales[locale]
    return out


def audit(parsed_root: Path, source_path: Path, locale: str = "USen") -> dict:
    source = load_source(source_path)
    parsed_files = sorted(parsed_root.rglob("*.msbt.json"))
    report = {
        "schema_version": 1,
        "reference": "AeonSake2/sshd-data@ed8361e3faded6c02d0854fabaf98223364c98c0",
        "locale": locale,
        "parsed_files": len(parsed_files),
        "matched_files": 0,
        "parsed_entries": 0,
        "matched_entries": 0,
        "missing_source_files": [],
        "missing_source_labels": [],
        "text_mismatches": [],
        "source_files_without_parsed_data": [],
    }
    seen_assets = set()
    for path in parsed_files:
        relative = path.relative_to(parsed_root).as_posix()
        asset = normalized_asset_path(relative)
        candidates = [key for key in source if key == asset or key.endswith("/" + asset)]
        if len(candidates) != 1:
            report["missing_source_files"].append({
                "parsed_file": relative,
                "candidate_count": len(candidates),
            })
            continue
        source_asset = candidates[0]
        seen_assets.add(source_asset)
        extracted = source[source_asset]
        parsed = load_parsed(path, locale)
        report["matched_files"] += 1
        report["parsed_entries"] += len(parsed)
        for label, expected in parsed.items():
            row = extracted.get(label)
            if row is None:
                report["missing_source_labels"].append({
                    "parsed_file": relative,
                    "label": label,
                })
                continue
            report["matched_entries"] += 1
            actual = str(row.get("source_text", ""))
            if visible_text(actual) != visible_text(expected):
                report["text_mismatches"].append({
                    "parsed_file": relative,
                    "label": label,
                    "source_index": row.get("string_index"),
                })
    report["source_files_without_parsed_data"] = sorted(
        key for key in source if key not in seen_assets
    )
    report["counts"] = {
        "missing_source_files": len(report["missing_source_files"]),
        "missing_source_labels": len(report["missing_source_labels"]),
        "text_mismatches": len(report["text_mismatches"]),
        "source_files_without_parsed_data": len(report["source_files_without_parsed_data"]),
    }
    report["passed"] = not any(report["counts"].values())
    return report


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "Message"
        (root / "0-Common").mkdir(parents=True)
        (root / "0-Common" / "001-Action.msbt.json").write_text(
            json.dumps([{"label": "ACT_DO_001", "locale": {"USen": "Climb up"}}]),
            encoding="utf-8",
        )
        source = Path(temp) / "source.jsonl"
        source.write_text(json.dumps({
            "source_file": "US/Object/en_US/0-Common.arc::0-Common/001-Action.msbt",
            "string_index": 0,
            "labels": ["ACT_DO_001"],
            "source_text": "Climb up",
        }) + "\n", encoding="utf-8")
        result = audit(root, source)
        assert result["passed"], result
        assert normalized_asset_path("Message/0-Common/001-Action.msbt.json") == "message/0-common/001-action.msbt"
        assert visible_text("Hello{{fun_0000_0000 arg=\"0x0003\"}}world") == "Helloworld"
    print("SKYWARD_SSHD_DATA_CROSSCHECK_SELF_TEST=PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parsed-root", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--locale", default="USen")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    if args.parsed_root:
        if not args.source or not args.report:
            parser.error("--parsed-root requires --source and --report")
        result = audit(args.parsed_root, args.source, args.locale)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "passed": result["passed"],
            "parsed_files": result["parsed_files"],
            "matched_files": result["matched_files"],
            "parsed_entries": result["parsed_entries"],
            "matched_entries": result["matched_entries"],
            "counts": result["counts"],
        }, ensure_ascii=False))
        if args.strict and not result["passed"]:
            return 1
    elif not args.self_test:
        parser.error("provide --parsed-root or --self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
