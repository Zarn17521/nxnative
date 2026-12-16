#!/usr/bin/env python3
"""Byte-preserving BRLYT geometry patcher for the Skyward custom message window.

Only explicitly listed pane translation/size floats are changed. All other
sections, pane metadata, materials, text settings and animation files remain
byte-identical. This is an integration primitive, not a full BRLYT serializer.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path

from skyward_message_window_probe import parse_layout

FIELDS = {
    "translation": (36, ("x", "y", "z")),
    "size_xy": (68, ("width", "height")),
}


def patch_layout(source: Path, output: Path, manifest: Path) -> dict:
    src = source.read_bytes()
    report = parse_layout(src, str(source))
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    panes = spec.get("panes")
    if not isinstance(panes, dict) or not panes:
        raise ValueError("manifest must contain a non-empty panes object")

    by_name = {p["name"]: p for p in report["panes"]}
    unknown = sorted(set(panes) - set(by_name))
    if unknown:
        raise ValueError(f"manifest pane names not present in BRLYT: {unknown}")

    out = bytearray(src)
    changed = []
    for name, values in panes.items():
        if not isinstance(values, dict):
            raise ValueError(f"{name}: pane settings must be an object")
        pane = by_name[name]
        base = pane["offset"]
        for field, value in values.items():
            if field not in FIELDS:
                raise ValueError(f"{name}: unsupported field {field!r}")
            relative, components = FIELDS[field]
            if not isinstance(value, dict) or set(value) - set(components):
                raise ValueError(f"{name}.{field}: expected component object {components}")
            for component, number in value.items():
                if not isinstance(number, (int, float)) or not math.isfinite(number):
                    raise ValueError(f"{name}.{field}.{component}: expected finite number")
                index = components.index(component)
                struct.pack_into(">f", out, base + relative + index * 4, float(number))
                changed.append(f"{name}.{field}.{component}")

    # Validate the rewritten layout and ensure pane inventory/metadata remain intact.
    verified = parse_layout(bytes(out), str(output))
    if [(p["name"], p["section"]) for p in verified["panes"]] != [
        (p["name"], p["section"]) for p in report["panes"]
    ]:
        raise AssertionError("pane inventory changed during geometry patch")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(out)
    return {
        "schema_version": 1,
        "status": "PASS",
        "source": str(source),
        "output": str(output),
        "changed_components": changed,
        "pane_count_preserved": len(report["panes"]),
        "text_pane_count_preserved": report["text_pane_count"],
        "byte_length_preserved": len(src) == len(out),
        "source_unchanged": source.read_bytes() == src,
        "note": "Only explicitly requested pane geometry floats were patched.",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args()
    report = patch_layout(args.source, args.output, args.manifest)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
