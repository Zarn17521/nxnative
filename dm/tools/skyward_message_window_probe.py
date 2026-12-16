#!/usr/bin/env python3
"""Read-only, bounds-checked NW4R BRLYT/BRLAN structural decoder.

Decodes real pane geometry/hierarchy and pai1 animation targets/tracks/keyframes.
It deliberately does not rewrite game assets.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path
from typing import Any

RLYT_MAGIC = b"RLYT"
RLAN_MAGIC = b"RLAN"
PANE_TAGS = {"pan1", "pic1", "txt1", "wnd1", "bnd1"}
ANIM_TYPES = {"RLPA", "RLVI", "RLVC", "RLMC", "RLTS", "RLTP", "RLIM"}


def need(data: bytes, off: int, size: int, end: int, what: str) -> None:
    if off < 0 or size < 0 or off + size > end or off + size > len(data):
        raise ValueError(f"{what} outside containing block (offset={off}, size={size}, end={end})")


def u8(data: bytes, off: int, end: int) -> int:
    need(data, off, 1, end, "u8")
    return data[off]


def u16(data: bytes, off: int, end: int) -> int:
    need(data, off, 2, end, "u16")
    return struct.unpack_from(">H", data, off)[0]


def s16(data: bytes, off: int, end: int) -> int:
    need(data, off, 2, end, "s16")
    return struct.unpack_from(">h", data, off)[0]


def u32(data: bytes, off: int, end: int) -> int:
    need(data, off, 4, end, "u32")
    return struct.unpack_from(">I", data, off)[0]


def f32(data: bytes, off: int, end: int) -> float:
    need(data, off, 4, end, "f32")
    value = struct.unpack_from(">f", data, off)[0]
    if not math.isfinite(value):
        raise ValueError(f"non-finite float at {off}")
    return round(value, 6)


def cstr(data: bytes, off: int, limit: int, encoding: str = "ascii") -> str:
    need(data, off, 1, limit, "string")
    end = data.find(b"\0", off, limit)
    if end < 0:
        raise ValueError(f"unterminated string at {off}")
    return data[off:end].decode(encoding, "replace")


def fixed_string(data: bytes, off: int, size: int) -> str:
    raw = data[off:off + size].split(b"\0", 1)[0]
    return raw.decode("ascii", "replace")


def parse_sections(data: bytes, magic: bytes) -> dict[str, Any]:
    if len(data) < 0x10 or data[:4] != magic:
        raise ValueError(f"expected {magic.decode('ascii')} file")
    if data[4:6] != b"\xfe\xff":
        raise ValueError("unsupported byte order")
    version = u16(data, 6, len(data))
    file_size = u32(data, 8, len(data))
    header_size = u16(data, 0x0C, len(data))
    count = u16(data, 0x0E, len(data))
    if version not in (8, 10) or header_size < 0x10:
        raise ValueError("unsupported header/version")
    if file_size != len(data) or header_size > file_size or count > 4096:
        raise ValueError("file size/header/section count mismatch")
    sections = []
    pos = header_size
    for index in range(count):
        need(data, pos, 8, file_size, f"section[{index}] header")
        tag = data[pos:pos + 4].decode("ascii", "strict")
        size = u32(data, pos + 4, file_size)
        if size < 8:
            raise ValueError(f"invalid {tag} section size")
        need(data, pos, size, file_size, f"{tag} section")
        sections.append({"tag": tag, "offset": pos, "size": size})
        pos += size
    if pos != file_size:
        raise ValueError(f"section table ends at {pos}, file ends at {file_size}")
    return {"version": version, "file_size": file_size,
            "header_size": header_size, "sections": sections}


def pane_record(data: bytes, sec: dict[str, Any]) -> dict[str, Any]:
    off, size, tag = sec["offset"], sec["size"], sec["tag"]
    end = off + size
    if size < 0x4C:
        raise ValueError(f"short {tag} pane section at {off}")
    flags, origin, alpha = u8(data, off + 8, end), u8(data, off + 9, end), u8(data, off + 10, end)
    name = fixed_string(data, off + 12, 24)
    record: dict[str, Any] = {
        "name": name, "section": tag, "offset": off, "size": size,
        "flags": flags, "origin": origin, "alpha": alpha,
        "translation": {"x": f32(data, off + 36, end), "y": f32(data, off + 40, end), "z": f32(data, off + 44, end)},
        "rotation": {"x": f32(data, off + 48, end), "y": f32(data, off + 52, end), "z": f32(data, off + 56, end)},
        "scale": {"x": f32(data, off + 60, end), "y": f32(data, off + 64, end)},
        "size_xy": {"width": f32(data, off + 68, end), "height": f32(data, off + 72, end)},
    }
    if tag in ("txt1", "pic1"):
        if size < 0x54:
            raise ValueError(f"short {tag} material/font fields for {name}")
        record["material_index"] = u16(data, off + 0x50, end)
        if tag == "txt1":
            record["font_index"] = u16(data, off + 0x52, end)
    if tag == "txt1":
        # Text payload fields after the common pane header; decode only stable indices.
        record["text_pane"] = True
    return record


def parse_layout(data: bytes, source: str) -> dict[str, Any]:
    header = parse_sections(data, RLYT_MAGIC)
    panes: list[dict[str, Any]] = []
    stack: list[int] = []
    hierarchy: list[dict[str, Any]] = []
    for sec in header["sections"]:
        tag = sec["tag"]
        if tag in PANE_TAGS:
            pane = pane_record(data, sec)
            pane["parent"] = panes[stack[-1]]["name"] if stack else None
            panes.append(pane)
            hierarchy.append({"name": pane["name"], "parent": pane["parent"], "section": tag})
        elif tag == "pas1":
            if not panes:
                raise ValueError(f"pas1 without preceding pane at {sec['offset']}")
            stack.append(len(panes) - 1)
        elif tag == "pae1":
            if not stack:
                raise ValueError(f"pae1 without open pane scope at {sec['offset']}")
            stack.pop()
    if stack:
        raise ValueError("pane hierarchy has unclosed panes")
    texts = [dict(p) for p in panes if p["section"] == "txt1"]
    return {
        "source": source, "format": "RLYT", "version": header["version"],
        "file_size": header["file_size"], "section_count": len(header["sections"]),
        "section_tags": [s["tag"] for s in header["sections"]],
        "pane_count": len(panes), "text_pane_count": len(texts),
        "panes": panes, "text_panes": texts, "hierarchy": hierarchy,
        "status": "PASS",
    }


def parse_pat1(data: bytes, sec: dict[str, Any]) -> dict[str, Any]:
    off, size = sec["offset"], sec["size"]
    end = off + size
    if size < 0x1C:
        raise ValueError("short pat1 section")
    name_off, extra_off = u32(data, off + 12, end), u32(data, off + 16, end)
    def rel_string(rel: int) -> str | None:
        if rel == size:
            return None
        if rel < 0x1C or rel >= size:
            raise ValueError("pat1 string offset outside section")
        return cstr(data, off + rel, end)
    return {
        "frame_count_raw": s16(data, off + 10, end),
        "total_frame_count_raw": s16(data, off + 20, end),
        "animation_name": rel_string(name_off),
        "secondary_name": rel_string(extra_off),
        "descending_bind": bool(u8(data, off + 24, end)),
    }


def parse_pai1(data: bytes, sec: dict[str, Any]) -> dict[str, Any]:
    base, size = sec["offset"], sec["size"]
    end = base + size
    if size < 0x14:
        raise ValueError("short pai1 section")
    frames = u16(data, base + 8, end)
    flags, unknown = u8(data, base + 10, end), u8(data, base + 11, end)
    texture_count, anim_count = u16(data, base + 12, end), u16(data, base + 14, end)
    table_rel = u32(data, base + 16, end)
    if table_rel < 0x14 or table_rel + anim_count * 4 > size:
        raise ValueError("pai1 animation offset table outside section")
    textures = []
    texture_table = base + 0x14
    need(data, texture_table, texture_count * 4, end, "pai1 texture offsets")
    for i in range(texture_count):
        rel = u32(data, texture_table + i * 4, end)
        textures.append(cstr(data, texture_table + rel, end))
    animations = []
    for i in range(anim_count):
        rel = u32(data, base + table_rel + i * 4, end)
        anim_base = base + rel
        need(data, anim_base, 0x18, end, "animation record")
        name = fixed_string(data, anim_base, 20)
        tag_count, target_kind = u8(data, anim_base + 20, end), u8(data, anim_base + 21, end)
        tag_table = anim_base + 0x18
        need(data, tag_table, tag_count * 4, end, "animation tag offsets")
        tags = []
        for ti in range(tag_count):
            tag_rel = u32(data, tag_table + ti * 4, end)
            tag_base = anim_base + tag_rel
            need(data, tag_base, 8, end, "animation tag")
            anim_type = data[tag_base:tag_base + 4].decode("ascii", "strict")
            if anim_type not in ANIM_TYPES:
                raise ValueError(f"unknown animation tag {anim_type!r}")
            track_count = u8(data, tag_base + 4, end)
            track_table = tag_base + 8
            need(data, track_table, track_count * 4, end, "track offset table")
            tracks = []
            for ki in range(track_count):
                track_rel = u32(data, track_table + ki * 4, end)
                track_base = tag_base + track_rel
                need(data, track_base, 12, end, "animation track")
                index, target, key_type, reserved = (u8(data, track_base + j, end) for j in range(4))
                key_count = u16(data, track_base + 4, end)
                key_data_rel = u32(data, track_base + 8, end)
                stride = 8 if key_type == 1 else 12 if key_type == 2 else 0
                if not stride:
                    raise ValueError(f"unsupported keyframe type {key_type}")
                key_base = track_base + key_data_rel
                need(data, key_base, key_count * stride, end, "keyframe array")
                keyframes = []
                last_frame = -float("inf")
                for ki2 in range(key_count):
                    ko = key_base + ki2 * stride
                    frame = f32(data, ko, end)
                    if frame < last_frame:
                        raise ValueError("keyframes are not in ascending frame order")
                    last_frame = frame
                    if key_type == 1:
                        value = u16(data, ko + 4, end)
                        blend = None
                    else:
                        value = f32(data, ko + 4, end)
                        blend = f32(data, ko + 8, end)
                    keyframes.append({"frame": frame, "value": value, "blend": blend})
                tracks.append({
                    "index": index, "target": target, "key_type": key_type,
                    "reserved": reserved, "keyframe_count": key_count,
                    "keyframes": keyframes,
                })
            tags.append({"type": anim_type, "track_count": len(tracks), "tracks": tracks})
        animations.append({
            "name": name, "target_kind": target_kind,
            "tag_count": len(tags), "tags": tags,
        })
    return {
        "frame_count": frames, "flags": flags, "unknown": unknown,
        "texture_count": texture_count, "textures": textures,
        "animation_count": len(animations), "animations": animations,
    }


def parse_animation(data: bytes, source: str) -> dict[str, Any]:
    header = parse_sections(data, RLAN_MAGIC)
    result: dict[str, Any] = {
        "source": source, "format": "RLAN", "version": header["version"],
        "file_size": header["file_size"], "section_count": len(header["sections"]),
        "section_tags": [s["tag"] for s in header["sections"]],
    }
    for sec in header["sections"]:
        if sec["tag"] == "pat1":
            result["pat1"] = parse_pat1(data, sec)
        elif sec["tag"] == "pai1":
            result["pai1"] = parse_pai1(data, sec)
    if "pai1" not in result:
        raise ValueError("RLAN has no pai1 animation data")
    result["track_count"] = sum(
        len(tag["tracks"])
        for anim in result["pai1"]["animations"] for tag in anim["tags"]
    )
    result["keyframe_count"] = sum(
        len(track["keyframes"])
        for anim in result["pai1"]["animations"]
        for tag in anim["tags"] for track in tag["tracks"]
    )
    result["status"] = "PASS"
    return result


def self_test() -> None:
    # Minimal real-layout-shaped RLYT with a nested txt1 pane.
    pane = bytearray(0x54)
    pane[:4] = b"txt1"
    struct.pack_into(">I", pane, 4, len(pane))
    pane[12:36] = b"TestMyanmarPane\0".ljust(24, b"\0")
    struct.pack_into(">8f", pane, 36, 10, 20, 0, 0, 0, 0, 1, 1)
    struct.pack_into(">ff", pane, 68, 320, 80)
    struct.pack_into(">HH", pane, 0x50, 3, 1)
    scopes = b"pas1" + struct.pack(">I", 8) + b"pae1" + struct.pack(">I", 8)
    rlyt = bytearray(0x10)
    rlyt[:4] = RLYT_MAGIC
    rlyt[4:8] = b"\xfe\xff\x00\x0a"
    rlyt.extend(pane)
    rlyt.extend(scopes)
    struct.pack_into(">IHH", rlyt, 8, len(rlyt), 0x10, 3)
    layout = parse_layout(bytes(rlyt), "synthetic.brlyt")
    assert layout["text_pane_count"] == 1
    assert layout["text_panes"][0]["name"] == "TestMyanmarPane"
    assert layout["text_panes"][0]["font_index"] == 1
    assert layout["text_panes"][0]["translation"]["x"] == 10
    assert layout["text_panes"][0]["size_xy"]["width"] == 320

    # pai1 with one RLPA track and two Hermite keyframes.
    pai = bytearray(0x14)
    pai[:4] = b"pai1"
    struct.pack_into(">I", pai, 4, 0)  # patched below
    struct.pack_into(">HBBHHI", pai, 8, 60, 0, 0, 0, 1, 0x14)
    anim_base = 0x18
    anim = bytearray(0x1C)
    anim[:20] = b"PaneAnim".ljust(20, b"\0")
    anim[20] = 1
    anim[21] = 0
    struct.pack_into(">I", anim, 0x18, 0x1C)
    tag_base = anim_base + 0x1C
    tag = bytearray(12)
    tag[:4] = b"RLPA"
    tag[4] = 1
    struct.pack_into(">I", tag, 8, 0x0C)
    track_base = tag_base + 0x0C
    track = bytearray(12 + 24)
    track[0:4] = bytes([0, 0, 2, 0])
    struct.pack_into(">HHI", track, 4, 2, 0, 12)
    struct.pack_into(">fff", track, 12, 0.0, 1.0, 0.0)
    struct.pack_into(">fff", track, 24, 30.0, 5.0, 0.0)
    pai.extend(struct.pack(">I", anim_base))
    pai.extend(anim)
    pai.extend(tag)
    pai.extend(track)
    struct.pack_into(">I", pai, 4, len(pai))
    rlan = bytearray(0x10)
    rlan[:4] = RLAN_MAGIC
    rlan[4:8] = b"\xfe\xff\x00\x0a"
    rlan.extend(pai)
    struct.pack_into(">IHH", rlan, 8, len(rlan), 0x10, 1)
    animation = parse_animation(bytes(rlan), "synthetic.brlan")
    assert animation["track_count"] == 1
    assert animation["keyframe_count"] == 2
    assert animation["pai1"]["animations"][0]["tags"][0]["type"] == "RLPA"
    print("SKYWARD_MESSAGE_WINDOW_PHASE12_SELF_TEST=PASS")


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
    layouts = [parse_layout(p.read_bytes(), str(p)) for p in args.layouts]
    animations = [parse_animation(p.read_bytes(), str(p)) for p in args.animations]
    report = {
        "schema_version": 2, "phase": "1+2",
        "layouts": layouts, "animations": animations,
        "summary": {
            "layout_count": len(layouts),
            "pane_count": sum(x["pane_count"] for x in layouts),
            "text_pane_count": sum(x["text_pane_count"] for x in layouts),
            "animation_count": len(animations),
            "track_count": sum(x["track_count"] for x in animations),
            "keyframe_count": sum(x["keyframe_count"] for x in animations),
        },
        "status": "PASS",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print("SKYWARD_MESSAGE_WINDOW_PHASE12=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
