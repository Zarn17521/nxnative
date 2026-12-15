#!/usr/bin/env python3
"""Inspect Nintendo RFNT/BRFNT structure without publishing font binaries.

The report contains only file paths, sizes, header fields, section tags/sizes,
and a short section-header preview. It never writes extracted font contents.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct

HEADER = struct.Struct(">4sHHIHH")
SECTION = struct.Struct(">4sI")


def inspect_bytes(data: bytes, path: str = "") -> dict:
    if len(data) < HEADER.size:
        raise ValueError("truncated RFNT header")
    magic, bom, version, declared_size, header_size, section_count = HEADER.unpack_from(data)
    if magic != b"RFNT":
        raise ValueError(f"unexpected signature: {magic!r}")
    if bom not in (0xFEFF, 0xFFFE):
        raise ValueError(f"unsupported byte-order marker: 0x{bom:04x}")
    if header_size < HEADER.size or header_size > len(data):
        raise ValueError(f"invalid header size: {header_size}")
    if declared_size != len(data):
        raise ValueError(f"declared file size {declared_size} != actual {len(data)}")
    offset = header_size
    sections = []
    for index in range(section_count):
        if offset + SECTION.size > len(data):
            raise ValueError(f"section {index} header exceeds file")
        tag, size = SECTION.unpack_from(data, offset)
        if size < SECTION.size or offset + size > len(data):
            raise ValueError(f"section {index} {tag!r} has invalid size {size}")
        payload = data[offset + SECTION.size: min(offset + size, offset + 32)]
        sections.append({
            "tag": tag.decode("ascii", errors="replace"),
            "offset": offset,
            "size": size,
            "preview_hex": payload.hex(),
        })
        offset += size
    if offset != declared_size:
        raise ValueError(f"section table ends at {offset}, declared file size is {declared_size}")
    return {
        "path": path,
        "size": len(data),
        "magic": magic.decode("ascii"),
        "byte_order_marker": f"0x{bom:04x}",
        "version": f"{version >> 8}.{version & 0xff:02x}",
        "header_size": header_size,
        "section_count": section_count,
        "sections": sections,
    }



def inspect_rfna_header(data: bytes, path: str = "") -> dict:
    """Conservative RFNA inventory; do not assume RFNT section semantics."""
    if len(data) < 4 or data[:4] != b"RFNA":
        raise ValueError("not an RFNA container")
    row = {
        "path": path,
        "size": len(data),
        "magic": "RFNA",
        "header_preview_hex": data[: min(64, len(data))].hex(),
        "header_preview_bytes": min(64, len(data)),
        "interpretation": "opaque RFNA header only; no RFNT layout assumptions",
    }
    if len(data) >= 16:
        row["candidate_u16_be"] = [struct.unpack_from(">H", data, off)[0] for off in (4, 6, 8, 10, 12, 14)]
        row["candidate_u32_be"] = [struct.unpack_from(">I", data, off)[0] for off in (4, 8, 12)]
        row["candidate_u16_le"] = [struct.unpack_from("<H", data, off)[0] for off in (4, 6, 8, 10, 12, 14)]
        row["candidate_u32_le"] = [struct.unpack_from("<I", data, off)[0] for off in (4, 8, 12)]
    return row


def self_test() -> None:
    payloads = [(b"FINF", b"12345678"), (b"TGLP", b"abcdefgh"), (b"CWDH", b"xyz!")]
    body = b"".join(SECTION.pack(tag, 8 + len(payload)) + payload for tag, payload in payloads)
    total = HEADER.size + len(body)
    sample = HEADER.pack(b"RFNT", 0xFEFF, 0x0104, total, HEADER.size, len(payloads)) + body
    result = inspect_bytes(sample, "sample.brfnt")
    assert [x["tag"] for x in result["sections"]] == ["FINF", "TGLP", "CWDH"]
    assert result["section_count"] == 3
    rfna = inspect_rfna_header(b"RFNA" + bytes(range(4, 32)), "sample.brfna")
    assert rfna["magic"] == "RFNA" and rfna["size"] == 32
    for bad in (sample[:-1], sample[:4] + b"BAD!" + sample[8:]):
        try:
            inspect_bytes(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("malformed RFNT accepted")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("font_dir", nargs="?", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        print("RFNT_SELF_TEST=PASS")
        return 0
    if args.font_dir is None or args.out is None:
        ap.error("font_dir and --out are required unless --self-test is used")
    rows = []
    rfna_rows = []
    errors = []
    skipped = []
    for path in sorted(p for p in args.font_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(args.font_dir).as_posix()
        try:
            data = path.read_bytes()
            if data[:4] == b"RFNA":
                rfna_rows.append(inspect_rfna_header(data, rel))
                continue
            if data[:4] != b"RFNT":
                skipped.append({"path": rel, "reason": "unrecognized signature; RFNT/RFNA inspection not applicable"})
                continue
            rows.append(inspect_bytes(data, rel))
        except (OSError, ValueError) as exc:
            errors.append({"path": rel, "error": str(exc)})
    report = {
        "schema_version": 1,
        "format": "Nintendo RFNT/BRFNT structural metadata",
        "font_count": len(rows),
        "rfna_count": len(rfna_rows),
        "rfna_headers": rfna_rows,
        "error_count": len(errors),
        "skipped_non_rfnt_count": len(skipped),
        "skipped_non_rfnt": skipped,
        "fonts": rows,
        "errors": errors,
        "note": "No font binary, glyph atlas, or copyrighted asset contents are included.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"font_count": len(rows), "rfna_count": len(rfna_rows), "error_count": len(errors), "skipped_non_rfnt_count": len(skipped), "errors": errors, "report": str(args.out)}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
