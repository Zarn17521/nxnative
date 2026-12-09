#!/usr/bin/env python3
"""Read-only structural probe for Nintendo MSBT message tables.

This intentionally reports structure only; it never writes or redistributes
extracted game text. It supports MsgStdBn MSBT containers and is conservative
when a section is malformed or uses an unknown encoding.
"""
import argparse
import json
import struct
from pathlib import Path

MAGIC = b"MsgStdBn"
BOMS = {b"\\xfe\\xff": (">", "big"), b"\\xff\\xfe": ("<", "little")}
ENCODINGS = {0: "utf-8", 1: "utf-16", 2: "utf-32"}

def probe(data):
    if len(data) < 0x20 or data[:8] != MAGIC:
        raise ValueError("not a supported MsgStdBn MSBT file")
    bom = data[8:10]
    if bom not in BOMS:
        raise ValueError("unknown MSBT byte-order mark")
    order, endian = BOMS[bom]
    encoding_id = data[10]
    section_count = struct.unpack_from(order + "H", data, 0x0E)[0]
    declared_size = struct.unpack_from(order + "I", data, 0x10)[0]
    if section_count > 256:
        raise ValueError("unreasonable MSBT section count")
    if declared_size and declared_size > len(data):
        raise ValueError("declared MSBT size exceeds input")
    pos = 0x20
    sections = []
    for _ in range(section_count):
        if pos + 16 > len(data):
            raise ValueError("truncated MSBT section header")
        tag = data[pos:pos + 4].decode("ascii", "replace")
        size = struct.unpack_from(order + "I", data, pos + 4)[0]
        start, end = pos + 16, pos + 16 + size
        if end > len(data):
            raise ValueError("MSBT section extends beyond input")
        item = {"tag": tag, "size": size}
        if tag == "TXT2":
            if size < 4:
                raise ValueError("TXT2 section is too short")
            count = struct.unpack_from(order + "I", data, start)[0]
            if count > 1000000 or 4 + count * 4 > size:
                raise ValueError("invalid TXT2 string-offset table")
            offsets = list(struct.unpack_from(order + str(count) + "I", data, start + 4)) if count else []
            pool_start = start + 4 + count * 4
            pool_size = end - pool_start
            # Nintendo variants differ in the offset origin; validate both
            # common interpretations without decoding or exposing strings.
            valid_pool = all(0 <= x < pool_size for x in offsets)
            valid_section = all(pool_start <= x < end for x in offsets)
            item.update({"string_count": count,
                         "offsets_valid": bool(valid_pool or valid_section),
                         "offset_origin": "pool" if valid_pool else ("section" if valid_section else "unknown")})
        sections.append(item)
        pos = end
    return {"magic": "MsgStdBn", "byte_order": endian,
            "encoding_id": encoding_id, "encoding": ENCODINGS.get(encoding_id, "unknown"),
            "section_count": section_count, "declared_size": declared_size,
            "sections": sections,
            "txt2_string_count": sum(s.get("string_count", 0) for s in sections if s["tag"] == "TXT2")}

def self_test():
    # A minimal valid big-endian container with an empty TXT2 string table.
    header = bytearray(0x20)
    header[:8] = MAGIC
    header[8:10] = b"\\xfe\\xff"
    header[10] = 1
    struct.pack_into(">H", header, 0x0E, 1)
    section = b"TXT2" + struct.pack(">I", 4) + bytes(8) + struct.pack(">I", 0)
    sample = bytes(header) + section
    result = probe(sample)
    assert result["encoding"] == "utf-16"
    assert result["txt2_string_count"] == 0
    assert result["sections"][0]["tag"] == "TXT2"
    print("MSBT_PROBE_SELF_TEST=PASS")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    for name in args.files:
        result = probe(Path(name).read_bytes())
        print(json.dumps({"file": name, **result}, ensure_ascii=False))

if __name__ == "__main__":
    main()
