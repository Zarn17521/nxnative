#!/usr/bin/env python3
"""Read-only structural probe for Skyward Sword HD message-window layouts.

The probe reports pane names, text-pane font indices, section boundaries and
animation section tags. It does not modify or emit game assets.
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

RLYT_MAGIC = b"RLYT"
RLAN_MAGIC = b"RLAN"


def u16(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise ValueError("truncated 16-bit field")
    return struct.unpack_from(">H", data, offset)[0]


def u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise ValueError("truncated 32-bit field")
    return struct.unpack_from(">I", data, offset)[0]


def cstr16(data: bytes) -> str:
    raw = data.split(b"\0", 1)[0]
    return raw.decode("ascii", "replace")


def parse_sections(data: bytes, expected_magic: bytes) -> dict:
    if len(data) < 0x10 or data[:4] != expected_magic:
        raise ValueError(f"expected {expected_magic.decode('ascii')} file")
    if data[4:6] != b"\xfe\xff":
        raise ValueError("unsupported byte order")
    version = u16(data, 6)
    file_size = u32(data, 8)
    header_size = u16(data, 0x0C)
    section_count = u16(data, 0x0E)
    if version not in (8, 10) or header_size < 0x10:
        raise ValueError("unsupported layout/animation header")
    if file_size > len(data) or file_size < header_size or section_count > 4096:
        raise ValueError("invalid file size or section count")
    sections = []
    pos = header_size
    for index in range(section_count):
        if pos + 8 > file_size:
            raise ValueError("truncated section header")
        tag = data[pos:pos + 4].decode("ascii", "replace")
        size = u32(data, pos + 4)
        if size < 8 or pos + size > file_size:
            raise ValueError(f"invalid section size at index {index}: {tag}")
        sections.append({"tag": tag, "offset": pos, "size": size})
        pos += size
    if pos > file_size:
        raise ValueError("section table exceeds file size")
    return {"version": version, "file_size": file_size,
            "header_size": header_size, "sections": sections}


def parse_layout(data: bytes, source: str) -> dict:
    header = parse_sections(data, RLYT_MAGIC)
    panes = []
    text_panes = []
    for section in header["sections"]:
        tag, off, size = section["tag"], section["offset"], section["size"]
        if tag in ("pan1", "txt1", "pic1", "wnd1", "bnd1"):
            if size < 0x24:
                raise ValueError(f"short {tag} pane section at {off}")
            name = cstr16(data[off + 12:off + 28])
            row = {"name": name, "section": tag, "offset": off, "size": size}
            panes.append(row)
            if tag == "txt1":
                if size < 0x54:
                    raise ValueError(f"short txt1 section for pane {name!r}")
                row["material_index"] = u16(data, off + 0x50)
                row["font_index"] = u16(data, off + 0x52)
                text_panes.append(dict(row))
    return {
        "source": source,
        "format": "RLYT",
        "version": header["version"],
        "file_size": header["file_size"],
        "section_count": len(header["sections"]),
        "section_tags": [x["tag"] for x in header["sections"]],
        "pane_count": len(panes),
        "text_pane_count": len(text_panes),
        "panes": panes,
        "text_panes": text_panes,
    }


def parse_animation(data: bytes, source: str) -> dict:
    header = parse_sections(data, RLAN_MAGIC)
    return {
        "source": source,
        "format": "RLAN",
        "version": header["version"],
        "file_size": header["file_size"],
        "section_count": len(header["sections"]),
        "section_tags": [x["tag"] for x in header["sections"]],
    }


def self_test() -> None:
    # Minimal RLYT containing one txt1 pane with a stable name and font index.
    pane = bytearray(0x54)
    pane[:4] = b"txt1"
    struct.pack_into(">I", pane, 4, len(pane))
    pane[12:28] = b"TestMyanmarPane\0"
    struct.pack_into(">H", pane, 0x50, 3)
    struct.pack_into(">H", pane, 0x52, 1)
    data = bytearray(0x10)
    data[:4] = RLYT_MAGIC
    data[4:8] = b"\xfe\xff\x00\x0a"
    data.extend(pane)
    struct.pack_into(">I", data, 8, len(data))
    struct.pack_into(">H", data, 0x0C, 0x10)
    struct.pack_into(">H", data, 0x0E, 1)
    result = parse_layout(bytes(data), "synthetic/messageWindow.brlyt")
    assert result["text_pane_count"] == 1
    assert result["text_panes"][0]["name"] == "TestMyanmarPane"
    assert result["text_panes"][0]["font_index"] == 1
    print("SKYWARD_MESSAGE_WINDOW_PROBE_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--layouts", nargs="*", type=Path, default=[])
    ap.add_argument("--animations", nargs="*", type=Path, default=[])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.out is None or not (args.layouts or args.animations):
        ap.error("--out and at least one layout/animation input are required")
    report = {
        "schema_version": 1,
        "layouts": [parse_layout(p.read_bytes(), str(p)) for p in args.layouts],
        "animations": [parse_animation(p.read_bytes(), str(p)) for p in args.animations],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(json.dumps({
        "layout_count": len(report["layouts"]),
        "text_pane_count": sum(x["text_pane_count"] for x in report["layouts"]),
        "animation_count": len(report["animations"]),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
