#!/usr/bin/env python3
"""Report Myanmar Unicode coverage in Nintendo RFNT/BRFNT CMAP tables.

Reads font binaries only on the private runner. The JSON output contains structural
metadata and codepoint-to-glyph indices; it never includes glyph atlas/image bytes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct

HEADER = struct.Struct(">4sHHIHH")
SECTION = struct.Struct(">4sI")
MYANMAR_RANGES = (
    (0x1000, 0x109F, "Myanmar"),
    (0xA9E0, 0xA9FF, "Myanmar Extended-A"),
    (0xAA60, 0xAA7F, "Myanmar Extended-B"),
)

# RFNT v1.04 TGLP uses Nintendo GX texture-format IDs (not GX2/BNTX IDs).
# Tile dimensions and bytes-per-tile follow the GX texture storage layout.
GX_TEXTURE_FORMATS = {
    0: ("I4", 8, 8, 32),
    1: ("I8", 8, 4, 32),
    2: ("IA4", 8, 4, 32),
    3: ("IA8", 4, 4, 32),
    4: ("RGB565", 4, 4, 32),
    5: ("RGB5A3", 4, 4, 32),
    6: ("RGBA8", 4, 4, 64),
    8: ("CI4", 8, 8, 32),
    9: ("CI8", 8, 4, 32),
    10: ("CI14X2", 4, 4, 32),
    14: ("CMPR", 8, 8, 32),
}


def _unpack(endian: str, fmt: str, data: bytes, offset: int = 0):
    return struct.unpack_from(endian + fmt, data, offset)


def inspect_font(data: bytes, path: str = "") -> dict:
    if len(data) < HEADER.size:
        raise ValueError("truncated RFNT header")
    if data[:4] != b"RFNT":
        raise ValueError(f"unexpected signature: {data[:4]!r}")
    if data[4:6] == bytes.fromhex("feff"):
        endian = ">"
    elif data[4:6] == bytes.fromhex("fffe"):
        endian = "<"
    else:
        raise ValueError(f"unsupported byte-order marker: {data[4:6].hex()}")
    magic, bom, version, declared_size, header_size, section_count = struct.unpack_from(endian + "4sHHIHH", data, 0)
    if declared_size != len(data):
        raise ValueError(f"declared file size {declared_size} != actual {len(data)}")
    if header_size < HEADER.size or header_size > len(data):
        raise ValueError(f"invalid header size: {header_size}")

    sections = []
    offset = header_size
    for index in range(section_count):
        if offset + SECTION.size > len(data):
            raise ValueError(f"section {index} header exceeds file")
        tag, size = struct.unpack_from(endian + "4sI", data, offset)
        if size < SECTION.size or offset + size > len(data):
            raise ValueError(f"section {index} {tag!r} has invalid size {size}")
        sections.append((tag.decode("ascii", errors="replace"), offset, size))
        offset += size
    if offset != declared_size:
        raise ValueError(f"section table ends at {offset}, declared file size is {declared_size}")

    finf = next((x for x in sections if x[0] == "FINF"), None)
    tglp = next((x for x in sections if x[0] == "TGLP"), None)
    if not finf or finf[2] < 32:
        raise ValueError("missing or truncated FINF section")
    # FINF encoding is the byte at section offset 0x0f.
    encoding = data[finf[1] + 0x0F]
    encoding_names = {0: "UTF-8", 1: "UTF-16", 2: "Shift-JIS", 3: "CP1252"}
    if not tglp or tglp[2] < 8 + 24:
        raise ValueError("missing or truncated TGLP section")

    t = tglp[1]
    cell_width, cell_height, baseline_position, max_char_width = _unpack(endian, "4B", data, t + 0x08)
    sheet_size = _unpack(endian, "I", data, t + 0x0C)[0]
    sheet_count = _unpack(endian, "H", data, t + 0x10)[0]
    sheet_format = _unpack(endian, "H", data, t + 0x12)[0]
    cells_per_row = _unpack(endian, "H", data, t + 0x14)[0]
    cells_per_column = _unpack(endian, "H", data, t + 0x16)[0]
    sheet_width = _unpack(endian, "H", data, t + 0x18)[0]
    sheet_height = _unpack(endian, "H", data, t + 0x1A)[0]
    sheet_data_offset = _unpack(endian, "I", data, t + 0x1C)[0]
    glyph_capacity = sheet_count * cells_per_row * cells_per_column
    tglp_size = tglp[2]
    sheet_data_end_offset = sheet_data_offset + sheet_count * sheet_size
    gx_format = GX_TEXTURE_FORMATS.get(sheet_format)
    if gx_format:
        gx_format_name, tile_width, tile_height, bytes_per_tile = gx_format
        expected_sheet_size = (
            ((sheet_width + tile_width - 1) // tile_width)
            * ((sheet_height + tile_height - 1) // tile_height)
            * bytes_per_tile
        )
        format_geometry_matches = sheet_size == expected_sheet_size
    else:
        gx_format_name = "unknown"
        tile_width = tile_height = bytes_per_tile = expected_sheet_size = None
        format_geometry_matches = None
    # TGLP sheetPtr is an absolute file offset, not an offset relative to
    # the TGLP section. Compare against the section's absolute file bounds.
    tglp_end_offset = t + tglp_size
    atlas_checks = {
        "sheet_data_within_tglp": (
            sheet_data_offset >= t + 0x20
            and sheet_data_end_offset <= tglp_end_offset
        ),
        "cells_fit_sheet_width": cell_width * cells_per_row <= sheet_width,
        "cells_fit_sheet_height": cell_height * cells_per_column <= sheet_height,
        "sheet_size_matches_gx_format_geometry": format_geometry_matches,
    }

    width_ranges = []
    for tag, pos, size in sections:
        if tag != "CWDH":
            continue
        if size < 16:
            raise ValueError(f"truncated CWDH at 0x{pos:x}")
        first, last = _unpack(endian, "HH", data, pos + 8)
        count = last - first + 1
        if last < first or 16 + count * 3 > size:
            raise ValueError(f"invalid CWDH glyph range {first}..{last}")
        width_ranges.append((first, last))

    def has_width(glyph: int) -> bool:
        return any(first <= glyph <= last for first, last in width_ranges)

    mappings = {}
    cmap_summaries = []
    invalid_glyph_indices = 0
    for tag, pos, size in sections:
        if tag != "CMAP":
            continue
        if size < 22:
            raise ValueError(f"truncated CMAP at 0x{pos:x}")
        begin, end, method = _unpack(endian, "HHH", data, pos + 8)
        entries = []
        info = pos + 0x14
        if method == 0:
            if info + 2 > pos + size:
                raise ValueError("truncated direct CMAP")
            base = _unpack(endian, "H", data, info)[0]
            if end < begin:
                raise ValueError("invalid direct CMAP range")
            entries = ((cp, base + cp - begin) for cp in range(begin, end + 1))
        elif method == 1:
            if end < begin:
                raise ValueError("invalid table CMAP range")
            count = end - begin + 1
            if info + count * 2 > pos + size:
                raise ValueError("truncated table CMAP")
            values = _unpack(endian, f"{count}H", data, info)
            entries = ((begin + i, glyph) for i, glyph in enumerate(values))
        elif method == 2:
            if info + 2 > pos + size:
                raise ValueError("truncated scan CMAP count")
            count = _unpack(endian, "H", data, info)[0]
            if info + 2 + count * 4 > pos + size:
                raise ValueError("truncated scan CMAP entries")
            pairs = _unpack(endian, f"{count * 2}H", data, info + 2)
            entries = ((pairs[i * 2], pairs[i * 2 + 1]) for i in range(count))
        else:
            raise ValueError(f"unsupported CMAP mapping method {method}")

        seen = 0
        for codepoint, glyph in entries:
            seen += 1
            if glyph == 0xFFFF:
                continue
            if glyph >= glyph_capacity:
                invalid_glyph_indices += 1
            mappings[codepoint] = glyph
        cmap_summaries.append({
            "code_begin": f"U+{begin:04X}",
            "code_end": f"U+{end:04X}",
            "method": method,
            "entry_count": seen,
        })

    used_glyphs = {glyph for glyph in mappings.values() if 0 <= glyph < glyph_capacity}
    width_glyphs = {
        glyph
        for first, last in width_ranges
        for glyph in range(first, last + 1)
        if glyph < glyph_capacity
    }
    unused_width_glyphs = sorted(width_glyphs - used_glyphs)
    unused_atlas_glyphs = sorted(set(range(glyph_capacity)) - used_glyphs)

    myanmar = []
    for first, last, label in MYANMAR_RANGES:
        for cp in range(first, last + 1):
            glyph = mappings.get(cp)
            if glyph is not None:
                myanmar.append({
                    "codepoint": f"U+{cp:04X}",
                    "block": label,
                    "glyph_index": glyph,
                    "within_atlas": glyph < glyph_capacity,
                    "has_width_metrics": has_width(glyph),
                })

    pua_mappings = [
        {
            "codepoint": f"U+{codepoint:04X}",
            "glyph_index": glyph,
            "has_width_metrics": has_width(glyph),
        }
        for codepoint, glyph in sorted(mappings.items())
        if 0xE000 <= codepoint <= 0xF8FF
    ]

    return {
        "path": path,
        "pua_mappings": pua_mappings,
        "size": len(data),
        "version": f"{version >> 8}.{version & 0xff:02x}",
        "encoding_code": encoding,
        "encoding": encoding_names.get(encoding, "unknown"),
        "glyph_atlas": {
            "cell_width": cell_width,
            "cell_height": cell_height,
            "baseline_position": baseline_position,
            "max_char_width": max_char_width,
            "sheet_count": sheet_count,
            "sheet_size_bytes": sheet_size,
            "sheet_format_code": sheet_format,
            "sheet_format_name": gx_format_name,
            "gx_tile_width": tile_width,
            "gx_tile_height": tile_height,
            "gx_bytes_per_tile": bytes_per_tile,
            "expected_sheet_size_bytes": expected_sheet_size,
            "cells_per_row": cells_per_row,
            "cells_per_column": cells_per_column,
            "sheet_width": sheet_width,
            "sheet_height": sheet_height,
            "sheet_data_offset": sheet_data_offset,
            "sheet_data_end_offset": sheet_data_end_offset,
            "glyph_capacity": glyph_capacity,
            "validation": atlas_checks,
        },
        "width_metric_ranges": [
            {"first_glyph": first, "last_glyph": last}
            for first, last in width_ranges
        ],
        "cmap_sections": cmap_summaries,
        "glyph_usage": {
            "unique_mapped_glyph_count": len(used_glyphs),
            "mapped_glyph_min": min(used_glyphs) if used_glyphs else None,
            "mapped_glyph_max": max(used_glyphs) if used_glyphs else None,
            "unused_atlas_glyph_count": glyph_capacity - len(used_glyphs),
            "unused_width_metric_glyph_count": len(unused_width_glyphs),
            "unused_atlas_glyph_without_width_count": len(unused_atlas_glyphs) - len(unused_width_glyphs),
            "unused_width_metric_glyph_sample": unused_width_glyphs[:128],
        },
        "myanmar_codepoint_count": len(myanmar),
        "myanmar_mappings": myanmar,
        "invalid_glyph_index_count": invalid_glyph_indices,
    }


def _section(tag: bytes, payload: bytes) -> bytes:
    padding = (-(8 + len(payload))) % 4
    size = 8 + len(payload) + padding
    return SECTION.pack(tag, size) + payload + (b"\0" * padding)


def self_test() -> None:
    finf_payload = bytearray(24)
    finf_payload[7] = 1  # UTF-16
    tglp_payload = bytearray(152)
    struct.pack_into(">4B", tglp_payload, 0, 8, 8, 6, 8)
    # TGLP begins at file offset 48; sheet data begins 32 bytes into it.
    struct.pack_into(">IHHHHHHI", tglp_payload, 4, 128, 1, 0, 2, 2, 16, 16, 80)
    cwdh_payload = struct.pack(">HHI", 0, 3, 0) + (b"\0" * 12)
    direct = struct.pack(">HHHHIH", 0x1000, 0x1002, 0, 0, 0, 1)
    table = struct.pack(">HHHHIHH", 0x1003, 0x1003, 1, 0, 0, 2, 0xFFFF)
    scan = struct.pack(">HHHHIHHH", 0, 0xFFFF, 2, 0, 0, 1, 0x1004, 3)
    body = b"".join((
        _section(b"FINF", bytes(finf_payload)),
        _section(b"TGLP", bytes(tglp_payload)),
        _section(b"CWDH", cwdh_payload),
        _section(b"CMAP", direct),
        _section(b"CMAP", table),
        _section(b"CMAP", scan),
    ))
    total = HEADER.size + len(body)
    sample = HEADER.pack(b"RFNT", 0xFEFF, 0x0104, total, HEADER.size, 6) + body
    result = inspect_font(sample, "synthetic.brfnt")
    mapped = {x["codepoint"]: x["glyph_index"] for x in result["myanmar_mappings"]}
    assert mapped == {
        "U+1000": 1, "U+1001": 2, "U+1002": 3,
        "U+1003": 2, "U+1004": 3,
    }, mapped
    assert result["myanmar_codepoint_count"] == 5
    assert result["invalid_glyph_index_count"] == 0
    assert result["glyph_atlas"]["sheet_size_bytes"] == 128
    assert result["glyph_atlas"]["sheet_format_code"] == 0
    assert result["glyph_atlas"]["sheet_format_name"] == "I4"
    assert result["glyph_atlas"]["expected_sheet_size_bytes"] == 128
    assert result["glyph_atlas"]["cell_width"] == 8
    assert result["glyph_atlas"]["sheet_width"] == 16
    assert all(result["glyph_atlas"]["validation"].values()), result["glyph_atlas"]["validation"]
    print("RFNT_MYANMAR_CMAP_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("font_dir", nargs="?", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.font_dir is None or args.out is None:
        ap.error("font_dir and --out are required unless --self-test is used")

    fonts, errors, skipped = [], [], []
    for path in sorted(p for p in args.font_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(args.font_dir).as_posix()
        try:
            data = path.read_bytes()
            if data[:4] != b"RFNT":
                skipped.append({"path": rel, "signature": data[:4].decode("ascii", "replace"),
                                "reason": "not an RFNT font; excluded from RFNT CMAP coverage"})
                continue
            fonts.append(inspect_font(data, rel))
        except (OSError, ValueError, struct.error) as exc:
            errors.append({"path": rel, "error": str(exc)})
    report = {
        "schema_version": 1,
        "format": "Nintendo RFNT/BRFNT Myanmar CMAP coverage",
        "font_count": len(fonts),
        "error_count": len(errors),
        "skipped_non_rfnt_count": len(skipped),
        "skipped_non_rfnt": skipped,
        "fonts_with_myanmar_mappings": sum(bool(x["myanmar_codepoint_count"]) for x in fonts),
        "total_myanmar_codepoint_mappings": sum(x["myanmar_codepoint_count"] for x in fonts),
        "fonts": fonts,
        "errors": errors,
        "note": "Metadata only: codepoint-to-glyph indices and structure; no font binaries or glyph atlas pixels.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        "font_count": len(fonts),
        "error_count": len(errors),
        "skipped_non_rfnt_count": len(skipped),
        "fonts_with_myanmar_mappings": report["fonts_with_myanmar_mappings"],
        "total_myanmar_codepoint_mappings": report["total_myanmar_codepoint_mappings"],
        "report": str(args.out),
    }
    print(json.dumps(summary, ensure_ascii=False))
    if errors:
        print("RFNT_COVERAGE_PARSE_ERRORS=" + json.dumps(errors[:30], ensure_ascii=False))
    # Keep the workflow alive so the metadata-only error report is uploaded for diagnosis.
    # A nonzero error_count remains explicit in the report and must not be treated as coverage success.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
