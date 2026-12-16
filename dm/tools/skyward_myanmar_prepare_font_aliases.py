#!/usr/bin/env python3
"""Prepare private, PUA-expandable RFNT alias inputs for diagnostic-only testing.

The two aliases are explicit experiments, not claims of visual equivalence:
EndRoll uses MenuOptions normal_01 as a structural template; MapField uses the
US English special_00 font. Outputs remain on the ephemeral runner.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

ALIASES = (
    {
        "target": "Layout/EndRoll.arc::font/normal_01_en.brfnt",
        "template": "Layout/MenuOptions.arc::font/normal_01.brfnt",
        "kind": "nested",
    },
    {
        "target": "Layout/MapField.arc::font/special_01.brfnt",
        "template": "US/Font/en_US/special_00.brfnt",
        "kind": "direct",
    },
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--nested-manifest", type=Path, required=True)
    ap.add_argument("--nested-font-dir", type=Path, required=True)
    ap.add_argument("--direct-font-dir", type=Path, required=True)
    ap.add_argument("--output-manifest", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args()

    rows = [json.loads(line) for line in args.nested_manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_source = {row.get("source_file"): row for row in rows}
    if len(by_source) != len(rows):
        raise ValueError("nested RFNT manifest contains duplicate source_file entries")

    output_rows = list(rows)
    report_rows = []
    for alias in ALIASES:
        target, template, kind = alias["target"], alias["template"], alias["kind"]
        if target in by_source:
            raise ValueError(f"diagnostic alias target already exists in nested manifest: {target}")
        if kind == "nested":
            template_row = by_source.get(template)
            if not template_row:
                raise FileNotFoundError(f"required nested template RFNT not found: {template}")
            source_path = args.nested_font_dir / template_row["file"]
        else:
            source_path = args.direct_font_dir / template
        if not source_path.is_file():
            raise FileNotFoundError(f"template RFNT file missing: {source_path}")
        payload = source_path.read_bytes()
        if not payload.startswith(b"RFNT"):
            raise ValueError(f"template is not a valid RFNT container: {template}")
        alias_name = hashlib.sha256(target.encode("utf-8")).hexdigest()[:24] + ".brfnt"
        alias_path = args.nested_font_dir / alias_name
        alias_path.parent.mkdir(parents=True, exist_ok=True)
        alias_path.write_bytes(payload)
        output_rows.append({
            "source_file": target,
            "file": alias_name,
            "bytes": len(payload),
            "format": "RFNT",
            "diagnostic_alias": True,
            "template_source": template,
        })
        report_rows.append({
            "target": target,
            "template": template,
            "bytes": len(payload),
            "source_magic": "RFNT",
            "status": "PREPARED_FOR_PUA_EXPANSION",
            "equivalence_verified": False,
        })

    args.output_manifest.parent.mkdir(parents=True, exist_ok=True)
    args.output_manifest.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\\n" for row in output_rows),
        encoding="utf-8",
    )
    report = {
        "schema_version": 1,
        "status": "PASS",
        "alias_count": len(report_rows),
        "aliases": report_rows,
        "diagnostic_only": True,
        "visual_equivalence_verified": False,
        "private_outputs_only": True,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "alias_count": len(report_rows), "diagnostic_only": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
