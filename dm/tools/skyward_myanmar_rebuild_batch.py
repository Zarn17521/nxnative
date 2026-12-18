#!/usr/bin/env python3
"""Rebuild every translated US English MSBT privately and verify exact read-back."""
from __future__ import annotations
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_myanmar_rebuild_msbt import rebuild


def read_jsonl(path: Path):
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"{path}:{line_no}: expected JSON object")
                rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Full extracted source JSONL")
    parser.add_argument("--translations", type=Path, required=True, help="Merged source-matched translation JSONL")
    parser.add_argument("--manifest", type=Path, required=True, help="Private MSBT extraction manifest")
    parser.add_argument("--input-dir", type=Path, required=True, help="Private source MSBT directory")
    parser.add_argument("--output-dir", type=Path, required=True, help="Private rebuilt MSBT directory")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    source_rows = read_jsonl(args.source)
    translation_rows = read_jsonl(args.translations)
    manifest_rows = read_jsonl(args.manifest)

    source_by_file = defaultdict(list)
    for row in source_rows:
        source_by_file[row.get("source_file")].append(row)

    translations_by_file = defaultdict(list)
    translation_keys = set()
    for row in translation_rows:
        key = (row.get("source_file"), row.get("string_index"))
        if key in translation_keys:
            raise ValueError(f"duplicate merged translation key: {key!r}")
        translation_keys.add(key)
        translations_by_file[row.get("source_file")].append(row)

    manifest_by_file = {}
    for row in manifest_rows:
        source_file = row.get("source_file")
        filename = row.get("file")
        if not isinstance(source_file, str) or not source_file:
            raise ValueError("manifest contains an invalid source_file")
        if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".msbt"):
            raise ValueError(f"unsafe manifest filename for {source_file!r}")
        if source_file in manifest_by_file:
            raise ValueError(f"duplicate manifest source_file: {source_file}")
        manifest_by_file[source_file] = row

    expected_files = {
        name for name, rows in source_by_file.items()
        if any(str(row.get("source_text", "")).strip() for row in rows)
    }
    missing_binaries = sorted(expected_files - set(manifest_by_file))
    extra_binaries = sorted(set(manifest_by_file) - set(source_by_file))
    extra_translations = sorted(set(translations_by_file) - set(source_by_file))
    if missing_binaries or extra_binaries or extra_translations:
        raise ValueError(json.dumps({
            "missing_private_msbt_binaries": missing_binaries[:30],
            "unexpected_private_msbt_binaries": extra_binaries[:30],
            "translations_without_source_file": extra_translations[:30],
        }, ensure_ascii=False))

    args.output_dir.mkdir(parents=True, exist_ok=True)
    file_results = []
    total_strings = 0
    total_translated = 0
    total_untranslated = 0
    total_bytes = 0

    for source_file in sorted(expected_files):
        entry = manifest_by_file[source_file]
        input_name = entry["file"]
        source_path = args.input_dir / input_name
        if not source_path.is_file():
            raise FileNotFoundError(f"private MSBT source binary missing: {input_name}")
        binary = source_path.read_bytes()
        if len(binary) != entry.get("bytes"):
            raise ValueError(f"private MSBT source size mismatch: {source_file}")
        rows = source_by_file[source_file]
        translations = translations_by_file.get(source_file, [])
        expected_indices = {
            row["string_index"] for row in rows
            if str(row.get("source_text", "")).strip()
        }
        actual_indices = {row.get("string_index") for row in translations}
        extra_indices = actual_indices - expected_indices
        if extra_indices:
            raise ValueError(
                f"translation index mismatch for {source_file}: "
                f"unexpected={sorted(extra_indices)[:20]}"
            )
        missing_indices = expected_indices - actual_indices
        rebuilt, string_count, translated_count = rebuild(binary, source_file, translations)
        output_name = input_name[:-5] + ".my-MM.msbt"
        output_path = args.output_dir / output_name
        output_path.write_bytes(rebuilt)
        file_results.append({
            "source_file": source_file,
            "strings": string_count,
            "translated_nonblank": translated_count,
            "untranslated_nonblank": len(missing_indices),
            "untranslated_index_sample": sorted(missing_indices)[:20],
            "output_bytes": len(rebuilt),
        })
        total_strings += string_count
        total_translated += translated_count
        total_untranslated += len(missing_indices)
        total_bytes += len(rebuilt)

    report = {
        "schema_version": 1,
        "status": "PASS",
        "msbt_files_rebuilt": len(file_results),
        "source_strings": total_strings,
        "translated_nonblank_strings": total_translated,
        "untranslated_nonblank_strings_preserved_from_source": total_untranslated,
        "rebuilt_bytes_total": total_bytes,
        "private_outputs_only": True,
        "files": file_results,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "files"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
