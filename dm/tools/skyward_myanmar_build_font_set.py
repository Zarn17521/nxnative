#!/usr/bin/env python3
"""Build a private set of real RFNT Myanmar PUA replacements.

Every source font is read from the private extracted RomFS tree. Raster sheets,
rebuilt RFNT files, and the replacement manifest stay on the ephemeral runner.
Only the aggregate structural report is suitable for CI upload.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_myanmar_glyph_atlas import rasterize
from skyward_rfnt_real_expander import expand_font
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_pointer_audit import audit as audit_pointers


def parse_spec(value: str) -> tuple[str, int]:
    if "=" not in value:
        raise ValueError("font spec must be ROMFS_PATH=FONT_SIZE")
    path, size_text = value.rsplit("=", 1)
    if not path or Path(path).is_absolute() or ".." in Path(path).parts:
        raise ValueError(f"unsafe RomFS font path: {path!r}")
    if not path.lower().endswith((".brfnt", ".rfnt")):
        raise ValueError(f"font path must end in .brfnt or .rfnt: {path}")
    size = int(size_text)
    if not 16 <= size <= 42:
        raise ValueError("font size must be between 16 and 42 px")
    return path, size


def build_font_set(font_dir: Path, mapping_path: Path, noto_font: Path,
                   output_dir: Path, specs: list[str], reference_size: int = 42,
                   supersample: int = 4,
                   archive_font_manifest: Path | None = None,
                   archive_font_dir: Path | None = None,
                   archive_font_size: int = 22) -> dict:
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    entries = mapping.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("private PUA mapping has no entries")
    parsed_specs = [parse_spec(value) for value in specs]
    targets = [(path, size, font_dir / path) for path, size in parsed_specs]
    if archive_font_manifest is not None:
        if archive_font_dir is None:
            raise ValueError("--archive-font-dir is required with --archive-font-manifest")
        for line_no, line in enumerate(archive_font_manifest.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            source_file = row.get("source_file")
            file_name = row.get("file")
            if (not isinstance(source_file, str) or "::" not in source_file
                    or not isinstance(file_name, str) or Path(file_name).name != file_name
                    or not file_name.endswith(".brfnt")):
                raise ValueError(f"invalid nested RFNT manifest row {line_no}")
            targets.append((source_file, archive_font_size, archive_font_dir / file_name))
    target_names = [path for path, _, _ in targets]
    if len(set(target_names)) != len(target_names):
        raise ValueError("duplicate target RFNT source_file")
    if not 16 <= archive_font_size <= 42:
        raise ValueError("archive font size must be between 16 and 42 px")
    output_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    manifest = []
    for index, (romfs_path, font_size, source) in enumerate(targets):
        if not source.is_file():
            raise FileNotFoundError(f"private source RFNT missing: {source} (source_file={romfs_path})")
        source_bytes = source.read_bytes()
        if not source_bytes.startswith(b"RFNT"):
            raise ValueError(f"source is not RFNT: {romfs_path}")

        stem = f"font-{index:02d}"
        sheets_dir = output_dir / "sheets" / stem
        rebuilt_path = output_dir / "rebuilt" / f"font-{index:02d}.brfnt"
        metrics_path = output_dir / "metrics" / f"{stem}.json"
        sheet_report_path = output_dir / "reports" / f"{stem}-atlas.json"
        before = inspect_font(source_bytes, romfs_path)
        before_pointers = audit_pointers(source_bytes, romfs_path)
        if before_pointers.get("all_pointer_checks_pass") is not True:
            raise ValueError(f"source RFNT pointer audit failed: {romfs_path}")
        if before.get("invalid_glyph_index_count") != 0:
            raise ValueError(f"source RFNT has invalid glyph indices: {romfs_path}")
        atlas = before["glyph_atlas"]
        if atlas.get("sheet_format_name") != "I4":
            raise ValueError(f"unsupported RFNT atlas format: {romfs_path}")
        if not all(value is True for value in atlas.get("validation", {}).values()):
            raise ValueError(f"source RFNT atlas geometry invalid: {romfs_path}")
        sheet_report = rasterize(
            mapping_path, noto_font, sheets_dir, metrics_path, sheet_report_path,
            atlas["cell_width"], atlas["cell_height"],
            atlas["cells_per_row"], atlas["cells_per_column"],
            atlas["sheet_width"], atlas["sheet_height"],
            atlas["baseline_position"], font_size, supersample,
            atlas["glyph_capacity"],
        )
        sheet_blobs = [p.read_bytes() for p in sorted(sheets_dir.glob("sheet-*.i4"))]
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))["entries"]
        rebuilt, writer_report = expand_font(source_bytes, sheet_blobs, metrics, 0xE000)
        rebuilt_path.parent.mkdir(parents=True, exist_ok=True)
        rebuilt_path.write_bytes(rebuilt)

        meta = inspect_font(rebuilt, romfs_path)
        pointers = audit_pointers(rebuilt, romfs_path)
        pua_sections = [
            item for item in meta.get("cmap_sections", [])
            if item.get("code_begin") == "U+E000"
            and item.get("code_end") == f"U+{0xE000 + len(entries) - 1:04X}"
        ]
        pua_count = sum(item.get("entry_count", 0) for item in pua_sections)
        status = (
            pointers.get("all_pointer_checks_pass") is True
            and meta.get("invalid_glyph_index_count") == 0
            and pua_count == len(entries)
            and meta["glyph_atlas"]["sheet_count"] == (
                before["glyph_atlas"]["sheet_count"] + len(sheet_blobs)
            )
            and meta["glyph_atlas"]["glyph_capacity"] >= (
                before["glyph_atlas"]["glyph_capacity"] + len(entries)
            )
            and all(value is True for value in meta["glyph_atlas"]["validation"].values())
            and sheet_report["empty_glyph_count"] == 0
            and sheet_report["clipped_glyph_count"] == 0
        )
        if not status:
            raise ValueError(f"real RFNT read-back validation failed: {romfs_path}")
        manifest.append({
            "source_file": romfs_path,
            "replacement_path": str(rebuilt_path),
        })
        rows.append({
            "romfs_path": romfs_path,
            "font_size_px": sheet_report["font_size_px"],
            "source_bytes": len(source_bytes),
            "rebuilt_bytes": len(rebuilt),
            "sheet_build": sheet_report,
            "writer_validation": writer_report,
            "old_glyph_capacity": before["glyph_atlas"]["glyph_capacity"],
            "glyph_capacity": meta["glyph_atlas"]["glyph_capacity"],
            "sheet_count": meta["glyph_atlas"]["sheet_count"],
            "pua_mapping_count": pua_count,
            "invalid_glyph_index_count": meta["invalid_glyph_index_count"],
            "pointer_checks_pass": pointers["all_pointer_checks_pass"],
            "status": "PASS",
        })

    manifest_path = output_dir / "font-replacements.json"
    manifest_path.write_text(
        json.dumps({"schema_version": 1, "fonts": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "schema_version": 1,
        "status": "PASS",
        "font_count": len(rows),
        "pua_cluster_count": len(entries),
        "fonts": rows,
        "replacement_manifest": str(manifest_path),
        "private_font_outputs_only": True,
        "note": "Only structural metadata is reported; RFNT binaries and glyph sheets remain private on the runner.",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--font-dir", type=Path, required=True)
    ap.add_argument("--mapping", type=Path, required=True)
    ap.add_argument("--noto-font", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--font-spec", action="append", required=True,
                    help="RomFS font path and raster size, e.g. US/Font/en_US/normal_00.brfnt=22")
    ap.add_argument("--reference-size", type=int, default=42)
    ap.add_argument("--supersample", type=int, default=4)
    ap.add_argument("--archive-font-manifest", type=Path,
                    help="Private JSONL manifest of RFNT files extracted from U8 archives")
    ap.add_argument("--archive-font-dir", type=Path,
                    help="Directory containing hash-named private archive RFNT files")
    ap.add_argument("--archive-font-size", type=int, default=22)
    args = ap.parse_args()
    report = build_font_set(args.font_dir, args.mapping, args.noto_font,
                            args.output_dir, args.font_spec,
                            args.reference_size, args.supersample,
                            args.archive_font_manifest, args.archive_font_dir,
                            args.archive_font_size)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "font_count": report["font_count"],
        "pua_cluster_count": report["pua_cluster_count"],
        "private_font_outputs_only": report["private_font_outputs_only"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
