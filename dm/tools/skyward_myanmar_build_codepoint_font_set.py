#!/usr/bin/env python3
"""Build per-Zawgyi-codepoint PUA translations and private RFNT replacements."""
from __future__ import annotations
import argparse, json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_myanmar_zawgyi_glyph_builder import build_mapping, read_texts, transform, render
from skyward_rfnt_real_expander import expand_font
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_pointer_audit import audit as audit_pointers


def build_font_set(font_dir: Path, mapping: dict, primary: Path, fallback: Path,
                   output_dir: Path, specs: list[str], archive_manifest: Path,
                   archive_dir: Path, archive_size: int, supersample: int) -> dict:
    targets = []
    for spec in specs:
        if "=" not in spec:
            raise ValueError("font spec must be ROMFS_PATH=FONT_SIZE")
        rel, size = spec.rsplit("=", 1)
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts or not rel.endswith(".brfnt"):
            raise ValueError(f"unsafe RFNT path: {rel}")
        size = int(size)
        if not 16 <= size <= 42:
            raise ValueError("font size must be 16..42")
        targets.append((rel, font_dir / rel, size))
    for n, line in enumerate(archive_manifest.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        rel, name = row.get("source_file"), row.get("file")
        if not isinstance(rel, str) or "::" not in rel or not isinstance(name, str) or Path(name).name != name or not name.endswith(".brfnt"):
            raise ValueError(f"invalid nested RFNT manifest row {n}")
        targets.append((rel, archive_dir / name, archive_size))
    if len({x[0] for x in targets}) != len(targets):
        raise ValueError("duplicate RFNT source_file")
    output_dir.mkdir(parents=True, exist_ok=True)
    rows, replacements = [], []
    for i, (romfs_path, source, size) in enumerate(targets):
        if not source.is_file():
            raise FileNotFoundError(f"private RFNT missing: {source}")
        raw = source.read_bytes()
        before = inspect_font(raw, romfs_path)
        ptr = audit_pointers(raw, romfs_path)
        if ptr.get("all_pointer_checks_pass") is not True or before.get("invalid_glyph_index_count") != 0:
            raise ValueError(f"source RFNT integrity failure: {romfs_path}")
        a = before["glyph_atlas"]
        if a.get("sheet_format_name") != "I4" or not all(v is True for v in a.get("validation", {}).values()):
            raise ValueError(f"unsupported/invalid I4 atlas: {romfs_path}")
        stem = f"font-{i:02d}"
        sheets_dir = output_dir / "sheets" / stem
        metrics_path = output_dir / "metrics" / f"{stem}.json"
        atlas_report = output_dir / "reports" / f"{stem}.json"
        sheet_report = render(
            mapping, primary, sheets_dir, metrics_path, atlas_report,
            a["cell_width"], a["cell_height"], a["cells_per_row"], a["cells_per_column"],
            a["sheet_width"], a["sheet_height"], a["baseline_position"],
            size, supersample, a["glyph_capacity"], fallback,
        )
        sheet_blobs = [p.read_bytes() for p in sorted(sheets_dir.glob("sheet-*.i4"))]
        metric_rows = json.loads(metrics_path.read_text(encoding="utf-8"))["entries"]
        rebuilt, writer = expand_font(raw, sheet_blobs, metric_rows, 0xE000)
        out = output_dir / "rebuilt" / f"{stem}.brfnt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(rebuilt)
        after = inspect_font(rebuilt, romfs_path)
        after_ptr = audit_pointers(rebuilt, romfs_path)
        pua = [x for x in after.get("cmap_sections", [])
               if x.get("code_begin") == "U+E000"
               and x.get("code_end") == f"U+{0xDFFF + len(mapping['entries']):04X}"]
        pua_count = sum(x.get("entry_count", 0) for x in pua)
        if (after_ptr.get("all_pointer_checks_pass") is not True
            or after.get("invalid_glyph_index_count") != 0
            or pua_count != len(mapping["entries"])
            or sheet_report.get("empty_glyph_count") != 0
            or sheet_report.get("clipped_glyph_count") != 0):
            raise ValueError(f"codepoint RFNT read-back failed: {romfs_path}")
        replacements.append({"source_file": romfs_path, "replacement_path": str(out)})
        rows.append({"source_file": romfs_path, "romfs_path": romfs_path,
                     "glyph_count": len(mapping["entries"]),
                     "zero_advance_count": sheet_report["zero_advance_count"],
                     "positive_advance_count": sheet_report["positive_advance_count"],
                     "atlas_sheets_added": len(sheet_blobs), "pua_cmap_count": pua_count,
                     "pointer_checks_pass": True, "status": "PASS"})
    manifest_path = output_dir / "font-replacements.json"
    manifest_path.write_text(json.dumps({"schema_version": 1, "fonts": replacements},
                                        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "PASS", "strategy": mapping["strategy"],
            "codepoint_glyph_count": len(mapping["entries"]),
            "font_count": len(rows), "fonts": rows,
            "replacement_manifest": str(manifest_path),
            "private_font_outputs_only": True}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--translations", type=Path, required=True)
    ap.add_argument("--zawgyi-font", type=Path, required=True)
    ap.add_argument("--fallback-font", type=Path, required=True)
    ap.add_argument("--mapping-out", type=Path, required=True)
    ap.add_argument("--translations-out", type=Path, required=True)
    ap.add_argument("--font-dir", type=Path, required=True)
    ap.add_argument("--archive-manifest", type=Path, required=True)
    ap.add_argument("--archive-dir", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--font-spec", action="append", required=True)
    ap.add_argument("--archive-font-size", type=int, default=22)
    ap.add_argument("--supersample", type=int, default=4)
    args = ap.parse_args()
    texts = read_texts([args.translations])
    mapping = build_mapping(texts, args.zawgyi_font, args.fallback_font)
    args.mapping_out.parent.mkdir(parents=True, exist_ok=True)
    args.mapping_out.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    converted = transform([args.translations], args.translations_out, mapping)
    # Re-read transformed data to ensure no Myanmar codepoint remains and every PUA is mapped.
    allowed = {x["pua_codepoint"] for x in mapping["entries"]}
    records = 0
    for line in args.translations_out.read_text(encoding="utf-8").splitlines():
        if not line.strip(): continue
        row = json.loads(line); records += 1
        for ch in row["translation_text"]:
            cp = ord(ch)
            if 0x1000 <= cp <= 0x109F or 0xA9E0 <= cp <= 0xA9FF or 0xAA60 <= cp <= 0xAA7F:
                raise ValueError(f"unconverted Myanmar codepoint U+{cp:04X}")
            if 0xE000 <= cp <= 0xF8FF and cp not in allowed:
                raise ValueError(f"unmapped PUA U+{cp:04X}")
    report = build_font_set(args.font_dir, mapping, args.zawgyi_font, args.fallback_font,
                            args.output_dir, args.font_spec, args.archive_manifest,
                            args.archive_dir, args.archive_font_size, args.supersample)
    report.update({"translation_records": records, "transformed_myanmar_codepoints": converted["records_written"],
                   "mapping_count": len(mapping["entries"]), "zero_advance_count": sum(x["zero_advance"] for x in mapping["entries"]),
                   "positive_advance_count": sum(not x["zero_advance"] for x in mapping["entries"])})
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "fonts"}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
