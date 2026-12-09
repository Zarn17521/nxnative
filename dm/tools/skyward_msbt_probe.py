#!/usr/bin/env python3
"""Read-only structural probe for Nintendo LMS MSBT message tables."""
import argparse
import json
import struct
from pathlib import Path

MAGIC = b"MsgStdBn"
BOMS = {b"\xfe\xff": (">", "big"), b"\xff\xfe": ("<", "little")}
ENCODINGS = {0: "utf-8", 1: "utf-16", 2: "utf-32"}


def align16(value):
    return (value + 0x0F) & ~0x0F


def probe(data):
    if len(data) < 0x20 or data[:8] != MAGIC:
        raise ValueError("not a supported MsgStdBn MSBT file")
    bom = data[8:10]
    if bom not in BOMS:
        raise ValueError("unknown MSBT byte-order mark")
    order, endian = BOMS[bom]
    # LMS header: BOM, 2-byte unknown, encoding, version, block count,
    # 2-byte unknown, 32-bit file size, then 10 bytes of padding.
    encoding_id = data[0x0C]
    version = data[0x0D]
    section_count = struct.unpack_from(order + "H", data, 0x0E)[0]
    declared_size = struct.unpack_from(order + "I", data, 0x12)[0]
    if section_count > 256:
        raise ValueError("unreasonable MSBT section count")
    if declared_size and declared_size != len(data):
        raise ValueError("declared MSBT size does not match input")
    pos = 0x20
    sections = []
    for index in range(section_count):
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
            # LMS TXT2 offsets are relative to the beginning of the section
            # payload (immediately after the 16-byte section header), not to
            # the beginning of the string pool. The payload starts with the
            # count and offset table, followed by the encoded strings.
            table_end = 4 + count * 4
            monotonic = offsets == sorted(offsets)
            aligned = (encoding_id != 1 or all(x % 2 == 0 for x in offsets))
            valid_payload = all(table_end <= x < size for x in offsets)
            item.update({
                "string_count": count,
                "offsets_valid": bool(valid_payload and monotonic and aligned),
                "offset_origin": "section_payload" if valid_payload and monotonic and aligned else "unknown",
                "offset_min": min(offsets) if offsets else None,
                "offset_max": max(offsets) if offsets else None,
                "offset_table_end": table_end,
            })
        sections.append(item)
        # LMS blocks are padded/aligned to 0x10 bytes.
        pos = align16(end)
        if pos > len(data) and index + 1 < section_count:
            raise ValueError("MSBT alignment padding exceeds input")
    return {
        "magic": "MsgStdBn",
        "byte_order": endian,
        "encoding_id": encoding_id,
        "encoding": ENCODINGS.get(encoding_id, "unknown"),
        "version": version,
        "section_count": section_count,
        "declared_size": declared_size,
        "sections": sections,
        "txt2_string_count": sum(s.get("string_count", 0) for s in sections if s["tag"] == "TXT2"),
    }


def self_test():
    # Reproduce the real-game header signature observed in the archive:
    # FE FF 00 00 01 03 00 03 00 00 <file size>.
    sections = []
    for tag in (b"LBL1", b"ATR1", b"TXT2"):
        if tag == b"TXT2":
            # Two UTF-16BE strings. Offsets are relative to TXT2 payload:
            # count (4) + two offsets (8) = first string at 12.
            payload = struct.pack(">III", 2, 12, 16) + "A\\0B\\0".encode("utf-16-be")
        else:
            payload = b""
        block = tag + struct.pack(">I", len(payload)) + bytes(8) + payload
        sections.append(block + bytes(align16(len(block)) - len(block)))
    body = b"".join(sections)
    header = bytearray(0x20)
    header[:8] = MAGIC
    header[8:10] = b"\xfe\xff"
    header[0x0C] = 1
    header[0x0D] = 3
    struct.pack_into(">H", header, 0x0E, 3)
    struct.pack_into(">I", header, 0x12, len(header) + len(body))
    result = probe(bytes(header) + body)
    assert result["encoding"] == "utf-16"
    assert result["version"] == 3
    assert result["section_count"] == 3
    assert result["txt2_string_count"] == 2
    txt2 = next(x for x in result["sections"] if x["tag"] == "TXT2")
    assert txt2["offsets_valid"] is True
    assert txt2["offset_origin"] == "section_payload"
    assert txt2["offset_min"] == 12 and txt2["offset_max"] == 16
    assert [x["tag"] for x in result["sections"]] == ["LBL1", "ATR1", "TXT2"]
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
