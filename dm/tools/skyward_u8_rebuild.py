#!/usr/bin/env python3
"""Bounds-checked Nintendo U8/Yaz0 archive rebuild primitives.

The writer is exercised only with synthetic data. Game archives are not read,
modified, or emitted by this self-test.
"""
from __future__ import annotations
import argparse
import json
import struct
from pathlib import Path

U8 = b"\x55\xaa\x38\x2d"
YAZ0 = b"Yaz0"
HEADER_SIZE = 0x20
NODE_SIZE = 12
ALIGNMENT = 0x20
MAX_NODES = 1_000_000
MAX_OUTPUT = 128 * 1024 * 1024


def u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise ValueError("truncated U8 field")
    return struct.unpack_from(">I", data, offset)[0]


def align(value: int, boundary: int = ALIGNMENT) -> int:
    return (value + boundary - 1) & ~(boundary - 1)


def unwrap(data: bytes) -> tuple[bytes, bool]:
    if not data.startswith(YAZ0):
        return data, False
    if len(data) < 16:
        raise ValueError("truncated Yaz0 header")
    wanted = u32(data, 4)
    if wanted > MAX_OUTPUT:
        raise ValueError("Yaz0 output exceeds safety limit")
    src, out = 16, bytearray()
    while len(out) < wanted:
        if src >= len(data):
            raise ValueError("truncated Yaz0 control byte")
        code = data[src]
        src += 1
        for bit in range(7, -1, -1):
            if len(out) >= wanted:
                break
            if code & (1 << bit):
                if src >= len(data):
                    raise ValueError("truncated Yaz0 literal")
                out.append(data[src])
                src += 1
            else:
                if src + 1 >= len(data):
                    raise ValueError("truncated Yaz0 back-reference")
                a, b = data[src], data[src + 1]
                src += 2
                distance = ((a & 15) << 8) | b
                count = a >> 4
                if count:
                    count += 2
                else:
                    if src >= len(data):
                        raise ValueError("truncated Yaz0 extended length")
                    count = data[src] + 0x12
                    src += 1
                pos = len(out) - distance - 1
                if pos < 0:
                    raise ValueError("invalid Yaz0 back-reference")
                for _ in range(count):
                    if len(out) >= wanted:
                        break
                    out.append(out[pos])
                    pos += 1
    return bytes(out), True


def wrap_literals(data: bytes) -> bytes:
    if len(data) > 0xFFFFFFFF:
        raise ValueError("Yaz0 input exceeds 32-bit size")
    out = bytearray(YAZ0 + struct.pack(">I", len(data)) + bytes(8))
    for start in range(0, len(data), 8):
        chunk = data[start:start + 8]
        out.append(((1 << len(chunk)) - 1) << (8 - len(chunk)))
        out.extend(chunk)
    return bytes(out)


def parse_u8(data: bytes) -> dict[str, bytes]:
    if not data.startswith(U8) or len(data) < HEADER_SIZE:
        raise ValueError("not a U8 archive")
    root = u32(data, 4)
    header_size = u32(data, 8)
    data_offset = u32(data, 12)
    if root < HEADER_SIZE or root + NODE_SIZE > len(data):
        raise ValueError("invalid U8 root offset")
    if data_offset > len(data) or root + header_size > data_offset:
        raise ValueError("invalid U8 header/data bounds")
    root_word = u32(data, root)
    if root_word >> 24 != 1 or root_word & 0xFFFFFF != 0:
        raise ValueError("invalid U8 root node")
    count = u32(data, root + 8)
    if not 1 <= count <= MAX_NODES or root + count * NODE_SIZE > len(data):
        raise ValueError("invalid U8 node count")
    string_base = root + count * NODE_SIZE
    nodes = []
    for i in range(count):
        off = root + i * NODE_SIZE
        word, a, b = struct.unpack_from(">III", data, off)
        kind, nameoff = word >> 24, word & 0xFFFFFF
        p = string_base + nameoff
        if kind not in (0, 1) or p >= data_offset:
            raise ValueError("invalid U8 node/name")
        q = data.find(b"\0", p, data_offset)
        if q < 0:
            raise ValueError("unterminated U8 name")
        try:
            name = data[p:q].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid U8 UTF-8 name") from exc
        nodes.append((kind, name, a, b))
    result: dict[str, bytes] = {}
    def walk(index: int, prefix: str, depth: int) -> int:
        if depth > 128:
            raise ValueError("U8 directory nesting too deep")
        kind, name, a, b = nodes[index]
        if kind != 1 or b <= index or b > count:
            raise ValueError("invalid U8 directory node")
        cursor = index + 1
        while cursor < b:
            child_kind, child_name, child_a, child_b = nodes[cursor]
            path = f"{prefix}/{child_name}" if prefix else child_name
            if not child_name or child_name in (".", "..") or path in result:
                raise ValueError("invalid or duplicate U8 member path")
            if child_kind == 1:
                if child_b <= cursor or child_b > b or child_a != index:
                    raise ValueError("invalid U8 directory parent/range")
                cursor = walk(cursor, path, depth + 1)
            else:
                start, size = child_a, child_b
                if start < data_offset or start > len(data) or size > len(data) - start:
                    raise ValueError("U8 file range outside data section")
                result[path] = data[start:start + size]
                cursor += 1
        return b
    if nodes[0][2] != 0 or nodes[0][3] != count:
        raise ValueError("invalid U8 root parent/end index")
    walk(0, "", 0)
    return result


def pack_u8(files: dict[str, bytes]) -> bytes:
    if not files:
        raise ValueError("cannot pack empty U8 archive")
    tree: dict = {}
    for path, payload in files.items():
        parts = path.split("/")
        if any(not p or p in (".", "..") for p in parts):
            raise ValueError(f"unsafe U8 path: {path!r}")
        cur = tree
        for part in parts[:-1]:
            child = cur.setdefault(part, {})
            if not isinstance(child, dict):
                raise ValueError(f"file/directory collision: {path}")
            cur = child
        leaf = parts[-1]
        if leaf in cur:
            raise ValueError(f"duplicate U8 path: {path}")
        cur[leaf] = bytes(payload)

    nodes: list[dict] = [{"kind": 1, "name": "", "parent": 0, "end": 0}]
    def add_children(parent_index: int, branch: dict):
        # Preserve the original U8 depth-first entry order (dict insertion order).\n        for name in branch:
            value = branch[name]
            if isinstance(value, dict):
                idx = len(nodes)
                nodes.append({"kind": 1, "name": name, "parent": parent_index, "end": 0})
                add_children(idx, value)
                nodes[idx]["end"] = len(nodes)
            else:
                nodes.append({"kind": 0, "name": name, "data": value})
    add_children(0, tree)
    nodes[0]["end"] = len(nodes)
    if len(nodes) > MAX_NODES:
        raise ValueError("U8 node count exceeds safety limit")

    strings = bytearray()
    name_offsets = []
    for node in nodes:
        if node["name"]:
            encoded = node["name"].encode("utf-8")
            if b"\0" in encoded or len(strings) + len(encoded) + 1 > 0xFFFFFF:
                raise ValueError("U8 string table too large or invalid name")
            name_offsets.append(len(strings))
            strings.extend(encoded + b"\0")
        else:
            name_offsets.append(0)
    root_offset = HEADER_SIZE
    string_base = root_offset + len(nodes) * NODE_SIZE
    header_size = len(nodes) * NODE_SIZE + len(strings)
    data_start = align(root_offset + header_size)
    out = bytearray(data_start)
    struct.pack_into(">4sIIII", out, 0, U8, root_offset, header_size, data_start, 0)
    for i, node in enumerate(nodes):
        name_word = (0x01000000 if node["kind"] else 0) | name_offsets[i]
        pos = root_offset + i * NODE_SIZE
        if node["kind"]:
            struct.pack_into(">III", out, pos, name_word, node["parent"], node["end"])
        else:
            struct.pack_into(">III", out, pos, name_word, 0, len(node["data"]))
    out[string_base:string_base + len(strings)] = strings
    for i, node in enumerate(nodes):
        if node["kind"]:
            continue
        while len(out) % ALIGNMENT:
            out.append(0)
        payload = node["data"]
        struct.pack_into(">I", out, root_offset + i * NODE_SIZE + 4, len(out))
        out.extend(payload)
    return bytes(out)


def rebuild(data: bytes, replacements: dict[str, bytes]) -> bytes:
    raw, was_yaz0 = unwrap(data)
    files = parse_u8(raw)
    unknown = set(replacements) - set(files)
    if unknown:
        raise KeyError(f"replacement paths not found: {sorted(unknown)[:10]}")
    files.update({k: bytes(v) for k, v in replacements.items()})
    packed = pack_u8(files)
    if parse_u8(packed) != files:
        raise AssertionError("U8 round-trip mismatch")
    return wrap_literals(packed) if was_yaz0 else packed


def self_test() -> None:
    source = {
        "root.txt": b"root",
        "dir/first.msbt": b"old-message",
        "dir/deep/font.brfnt": bytes(range(64)),
        "other.bin": b"\0\1\2\3",
    }
    packed = pack_u8(source)
    assert parse_u8(packed) == source
    changed = rebuild(packed, {"dir/first.msbt": "မြန်မာ".encode("utf-8")})
    expected = dict(source, **{"dir/first.msbt": "မြန်မာ".encode("utf-8")})
    assert parse_u8(changed) == expected
    wrapped = wrap_literals(packed)
    raw, is_wrapped = unwrap(wrapped)
    assert is_wrapped and raw == packed
    changed_wrapped = rebuild(wrapped, {"other.bin": b"replacement"})
    raw2, is_wrapped2 = unwrap(changed_wrapped)
    assert is_wrapped2 and parse_u8(raw2)["other.bin"] == b"replacement"
    for invalid in (packed[:20],):
        try:
            parse_u8(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("malformed U8 accepted")
    print("SKYWARD_U8_YAZ0_REBUILD_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    ap.error("this module is currently a library; game-asset application is intentionally disabled")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
