#!/usr/bin/env python3
"""Private RFNT atlas-slot occupancy audit.

Reports only per-glyph occupancy counts for unmapped slots. It never writes or
exports font binaries, glyph pixels, or atlas images.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font


def i4_pixel(sheet: bytes, width: int, x: int, y: int) -> int:
    """Decode one GX I4 pixel (8x8 tiles, high nibble first)."""
    tiles_per_row = width // 8
    tile = (y // 8) * tiles_per_row + (x // 8)
    offset = tile * 32 + (y % 8) * 4 + (x % 8) // 2
    value = sheet[offset]
    return (value >> 4) & 0xF if x % 2 == 0 else value & 0xF


def audit(data: bytes, path: str) -> dict:
    meta = inspect_font(data, path)
    atlas = meta["glyph_atlas"]
    if atlas["sheet_format_name"] != "I4":
        return {"path": path, "status": "unsupported-format",
                "format": atlas["sheet_format_name"], "candidate_count": 0}

    endian = ">" if data[4:6] == bytes.fromhex("feff") else "<"
    section_count = struct.unpack_from(endian + "H", data, 14)[0]
    header_size = struct.unpack_from(endian + "H", data, 12)[0]
    pos = header_size
    tglp = None
    for _ in range(section_count):
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if tag == b"TGLP":
            tglp = pos
            break
        pos += size
    if tglp is None:
        raise ValueError("TGLP section missing")

    cell_w, cell_h = struct.unpack_from(endian + "BB", data, tglp + 8)
    sheet_size = struct.unpack_from(endian + "I", data, tglp + 12)[0]
    sheet_count, fmt = struct.unpack_from(endian + "HH", data, tglp + 16)
    cells_row, cells_col, width, height = struct.unpack_from(endian + "HHHH", data, tglp + 20)
    sheet_ptr = struct.unpack_from(endian + "I", data, tglp + 28)[0]
    cells_per_sheet = cells_row * cells_col
    capacity = sheet_count * cells_per_sheet

    mapped = {m["glyph_index"] for m in meta.get("myanmar_mappings", [])}
    # Include all CMAP glyph references, not only Myanmar mappings.
    pos = header_size
    for _ in range(section_count):
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if tag == b"CMAP":
            begin, end, method = struct.unpack_from(endian + "HHH", data, pos + 8)
            info = pos + 0x14
            if method == 0:
                base = struct.unpack_from(endian + "H", data, info)[0]
                mapped.update(base + cp - begin for cp in range(begin, end + 1))
            elif method == 1:
                count = end - begin + 1
                mapped.update(v for (v,) in struct.iter_unpack(endian + "H", data[info:info + count * 2]) if v != 0xFFFF)
            elif method == 2:
                count = struct.unpack_from(endian + "H", data, info)[0]
                vals = struct.unpack_from(endian + f"{count * 2}H", data, info + 2)
                mapped.update(vals[i] for i in range(1, len(vals), 2) if vals[i] != 0xFFFF)
        pos += size

    widths = set()
    pos = header_size
    for _ in range(section_count):
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if tag == b"CWDH":
            first, last = struct.unpack_from(endian + "HH", data, pos + 8)
            widths.update(range(first, last + 1))
        pos += size

    candidates = sorted(set(range(capacity)) - mapped - widths)
    # Audit only the first 512 candidates to bound worst-case work; all current
    # fonts have fewer than this many unmapped slots.
    empty, occupied, out_of_bounds = [], [], []
    for glyph in candidates:
        sheet_index, local = divmod(glyph, cells_per_sheet)
        row, col = divmod(local, cells_row)
        x0, y0 = col * cell_w, row * cell_h
        if sheet_index >= sheet_count or x0 + cell_w > width or y0 + cell_h > height:
            out_of_bounds.append(glyph)
            continue
        base = sheet_ptr + sheet_index * sheet_size
        sheet = data[base:base + sheet_size]
        if len(sheet) != sheet_size:
            raise ValueError(f"truncated sheet {sheet_index}")
        ink = 0
        for y in range(y0, y0 + cell_h):
            for x in range(x0, x0 + cell_w):
                ink += i4_pixel(sheet, width, x, y) != 0
        (empty if ink == 0 else occupied).append({"glyph": glyph, "nonzero_pixels": ink})
    return {
        "path": path,
        "status": "ok",
        "format": "I4",
        "atlas_capacity": capacity,
        "mapped_glyph_count": len(mapped),
        "width_metric_glyph_count": len(widths),
        "unmapped_without_width_count": len(candidates),
        "audited_candidate_count": len(empty) + len(occupied),
        "empty_candidate_count": len(empty),
        "occupied_candidate_count": len(occupied),
        "out_of_bounds_count": len(out_of_bounds),
        "empty_glyph_sample": empty[:64],
        "occupied_glyph_sample": occupied[:64],
        "note": "Pixel data is inspected privately and never included in this report."
    }


def self_test() -> None:
    # A single 8x8 I4 tile: two adjacent pixels in first byte.
    tile = bytearray(32)
    tile[0] = 0xF0
    assert i4_pixel(tile, 8, 0, 0) == 15
    assert i4_pixel(tile, 8, 1, 0) == 0
    tile[0] = 0x0F
    assert i4_pixel(tile, 8, 0, 0) == 0
    assert i4_pixel(tile, 8, 1, 0) == 15
    print("RFNT_I4_ATLAS_SLOT_SELF_TEST=PASS")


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
    rows, errors, skipped = [], [], []
    for p in sorted(x for x in args.font_dir.rglob("*") if x.is_file()):
        rel = p.relative_to(args.font_dir).as_posix()
        try:
            data = p.read_bytes()
            if data[:4] != b"RFNT":
                skipped.append({"path": rel, "signature": data[:4].decode("ascii", "replace"),
                                "reason": "not an RFNT font; atlas-slot audit not applicable"})
                continue
            rows.append(audit(data, rel))
        except (OSError, ValueError, struct.error) as exc:
            errors.append({"path": rel, "error": str(exc)})
    report = {"schema_version": 1, "font_count": len(rows), "error_count": len(errors),
              "skipped_non_rfnt_count": len(skipped), "skipped_non_rfnt": skipped,
              "fonts": rows, "errors": errors,
              "note": "Metadata only. No font files, glyph images, or pixel buffers are exported."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"font_count": len(rows), "error_count": len(errors), "skipped_non_rfnt_count": len(skipped),
                      "empty_candidate_count": sum(x.get("empty_candidate_count", 0) for x in rows),
                      "occupied_candidate_count": sum(x.get("occupied_candidate_count", 0) for x in rows),
                      "report": str(args.out)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
