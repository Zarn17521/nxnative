#!/usr/bin/env python3
"""Synthetic regression test for the byte-preserving BRLYT geometry builder."""
from __future__ import annotations
import json
import struct
import tempfile
from pathlib import Path

from skyward_message_window_probe import RLYT_MAGIC, parse_layout
from skyward_message_window_builder import patch_layout


def make_layout() -> bytes:
    pane = bytearray(0x54)
    pane[:4] = b"txt1"
    struct.pack_into(">I", pane, 4, len(pane))
    pane[12:36] = b"MessageText".ljust(24, b"\0")
    struct.pack_into(">8f", pane, 36, 10, 20, 0, 0, 0, 0, 1, 1)
    struct.pack_into(">ff", pane, 68, 320, 80)
    struct.pack_into(">HH", pane, 0x50, 0, 0)
    data = bytearray(0x10)
    data[:4] = RLYT_MAGIC
    data[4:8] = b"\xfe\xff\x00\x0a"
    data.extend(pane)
    struct.pack_into(">IHH", data, 8, len(data), 0x10, 1)
    return bytes(data)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src, dst, manifest, report_path = (
            root / "source.brlyt", root / "patched.brlyt",
            root / "manifest.json", root / "report.json"
        )
        original = make_layout()
        src.write_bytes(original)
        manifest.write_text(json.dumps({
            "panes": {"MessageText": {
                "translation": {"x": 24.0, "y": 32.0},
                "size_xy": {"width": 400.0, "height": 96.0}
            }}
        }), encoding="utf-8")
        report = patch_layout(src, dst, manifest)
        patched = dst.read_bytes()
        parsed = parse_layout(patched, str(dst))
        pane = parsed["text_panes"][0]
        assert pane["translation"]["x"] == 24.0
        assert pane["translation"]["y"] == 32.0
        assert pane["size_xy"]["width"] == 400.0
        assert pane["size_xy"]["height"] == 96.0
        assert len(patched) == len(original)
        assert src.read_bytes() == original
        assert report["status"] == "PASS"
        assert len(report["changed_components"]) == 4
        # Every byte outside the four explicitly patched float fields is unchanged.
        allowed = set()
        for start in (36, 40, 68, 72):
            allowed.update(range(0x10 + start, 0x10 + start + 4))
        assert all(a == b for i, (a, b) in enumerate(zip(original, patched)) if i not in allowed)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("SKYWARD_MESSAGE_WINDOW_BUILDER_SELF_TEST=PASS")


if __name__ == "__main__":
    main()
