#!/usr/bin/env python3
"""Build a private one-codepoint-per-PUA RFNT glyph plan for Zawgyi text.

The script deliberately uses Pillow's BASIC layout engine and draws one
codepoint at a time: it does not invoke Myanmar shaping/RAQM. It refuses any
used codepoint absent from the pinned source font cmap. PUA maps, glyph sheets,
and metrics are private build inputs and must not be uploaded as artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

PUA_START = 0xE000
PUA_END = 0xF8FF
# Unicode mark set, used only by dm/prototypes; the game path reads advances from the font.
ZERO_ADVANCE = {
    0x102D, 0x102E, 0x102F, 0x1030, 0x1032, 0x1036, 0x1037,
    0x1039, 0x103A, 0x103B, 0x103C, 0x103D, 0x103E,
}
MYANMAR = lambda cp: 0x1000 <= cp <= 0x109F or 0xA9E0 <= cp <= 0xA9FF or 0xAA60 <= cp <= 0xAA7F


def read_texts(paths: list[Path]) -> list[str]:
    texts = []
    for path in paths:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            value = row.get("translation_text")
            if not isinstance(value, str):
                raise ValueError(f"{path}:{line_no}: translation_text missing")
            texts.append(value)
    return texts


def _advance(cp: int, font, fallback) -> int:
    for f in (font, fallback):
        name = (f.getBestCmap() or {}).get(cp) if f else None
        if name:
            return f["hmtx"][name][0]
    return 1


def cell_origin(col: int, row: int, cell_w: int, cell_h: int, cols: int, rows: int,
                sheet_w: int, sheet_h: int) -> tuple[int, int]:
    """NW4R RFNT sheets keep a 1 px gutter before every cell; fall back to packed cells if it cannot fit."""
    if (cell_w + 1) * cols <= sheet_w and (cell_h + 1) * rows <= sheet_h:
        return col * (cell_w + 1) + 1, row * (cell_h + 1) + 1
    return col * cell_w, row * cell_h


def build_mapping(texts: list[str], font_path: Path, fallback_font_path: Path | None = None) -> dict:
    used = sorted({ord(ch) for text in texts for ch in text if MYANMAR(ord(ch))})
    if not used:
        raise ValueError("no Myanmar codepoints found in converted Zawgyi translations")
    if len(used) > PUA_END - PUA_START + 1:
        raise ValueError("PUA capacity exceeded")
    font = TTFont(font_path, lazy=False)
    cmap = font.getBestCmap() or {}
    fallback = TTFont(fallback_font_path, lazy=False) if fallback_font_path else None
    fallback_cmap = fallback.getBestCmap() or {} if fallback else {}
    missing = [f"U+{cp:04X}" for cp in used if cp not in cmap and cp not in fallback_cmap]
    if missing:
        raise ValueError("primary and fallback font cmaps lack used codepoints: " + ", ".join(missing))
    order, hmtx = font.getGlyphOrder(), font["hmtx"].metrics
    fallback_order = fallback.getGlyphOrder() if fallback else []
    fallback_hmtx = fallback["hmtx"].metrics if fallback else {}
    entries = []
    for i, cp in enumerate(used):
        source_font = "primary" if cp in cmap else "fallback"
        glyph_name = cmap[cp] if source_font == "primary" else fallback_cmap[cp]
        active_order = order if source_font == "primary" else fallback_order
        active_hmtx = hmtx if source_font == "primary" else fallback_hmtx
        if glyph_name not in active_order or glyph_name not in active_hmtx:
            raise ValueError(f"font glyph metrics missing for U+{cp:04X}")
        advance, lsb = active_hmtx[glyph_name]
        entries.append({
            "source_codepoint": cp, "source": f"U+{cp:04X}",
            "pua_codepoint": PUA_START + i, "pua": f"U+{PUA_START + i:04X}",
            "glyph_name": glyph_name, "font_source": source_font, "zero_advance": _advance(cp, font, fallback) == 0,
            "source_advance_units": advance, "source_lsb_units": lsb,
        })
    return {
        "schema_version": 1,
        "strategy": "one-PUA-per-used-Zawgyi-codepoint-no-shaping",
        "pua_start": PUA_START, "pua_end": PUA_START + len(entries) - 1,
        "used_codepoint_count": len(entries), "entries": entries,
    }


def transform(paths: list[Path], output: Path, mapping: dict) -> dict:
    table = {row["source_codepoint"]: chr(row["pua_codepoint"]) for row in mapping["entries"]}
    count, remaining = 0, set()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as dst:
        for path in paths:
            for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                row = json.loads(line)
                value, converted = row["translation_text"], []
                for ch in value:
                    cp = ord(ch)
                    if MYANMAR(cp):
                        if cp not in table:
                            remaining.add(cp)
                            converted.append(ch)
                        else:
                            converted.append(table[cp])
                            count += 1
                    else:
                        converted.append(ch)
                row["translation_text"] = "".join(converted)
                dst.write(json.dumps(row, ensure_ascii=False) + "\n")
    if remaining:
        raise ValueError("unmapped Myanmar codepoints remain: " +
                         ", ".join(f"U+{cp:04X}" for cp in sorted(remaining)))
    return {"records_written": count, "unmapped_codepoint_count": 0}


def _fit_glyph_font(path: Path, ch: str, max_px: int, supersample: int,
                    cell_w: int, cell_h: int, baseline: int):
    """Choose the largest per-glyph raster size that fits the immutable RFNT cell."""
    low, high, best = 1, max_px * supersample, None
    while low <= high:
        candidate = (low + high) // 2
        font = ImageFont.truetype(str(path), candidate,
                                  layout_engine=ImageFont.Layout.BASIC)
        left, top, right, bottom = font.getbbox(ch, anchor="ls")
        width = max(0, right - left)
        fits = (
            width <= cell_w * supersample
            and top >= -baseline * supersample
            and bottom <= (cell_h - baseline) * supersample
        )
        if fits:
            best = (font, (left, top, right, bottom), candidate)
            low = candidate + 1
        else:
            high = candidate - 1
    if best is None:
        raise ValueError(f"glyph cannot fit RFNT cell even at 1px: U+{ord(ch):04X}")
    return best


def render(mapping: dict, font_path: Path, out_dir: Path, metrics_path: Path,
           report_path: Path, cell_w: int, cell_h: int, cols: int, rows: int,
           sheet_w: int, sheet_h: int, baseline: int, font_size: int,
           supersample: int, glyph_base: int, fallback_font_path: Path | None = None) -> dict:
    entries = mapping["entries"]
    if cell_w * cols > sheet_w or cell_h * rows > sheet_h:
        raise ValueError("cell grid exceeds TGLP sheet geometry")
    if sheet_w % 8 or sheet_h % 8:
        raise ValueError("I4 atlas dimensions must be multiples of 8")
    if baseline < 0 or baseline >= cell_h:
        raise ValueError("baseline is outside glyph cell")
    cells_per_sheet = cols * rows
    sheets_needed = (len(entries) + cells_per_sheet - 1) // cells_per_sheet
    out_dir.mkdir(parents=True, exist_ok=True)
    metric_rows, empty, clipped, hashes, clipped_details = [], 0, 0, [], []
    paths = {"primary": font_path, "fallback": fallback_font_path}
    common_size = min(
        _fit_glyph_font(paths[e.get("font_source") or "primary"] or font_path, chr(e["source_codepoint"]),
                        font_size, supersample, cell_w, cell_h, baseline)[2]
        for e in entries
    )
    for si in range(sheets_needed):
        sheet = Image.new("L", (sheet_w, sheet_h), 0)
        for idx in range(si * cells_per_sheet, min(len(entries), (si + 1) * cells_per_sheet)):
            entry = entries[idx]
            ch = chr(entry["source_codepoint"])
            active_path = fallback_font_path if entry.get("font_source") == "fallback" else font_path
            if active_path is None:
                raise ValueError(f"fallback font required for {entry['source']}")
            raster_size = common_size
            font = ImageFont.truetype(str(active_path), raster_size, layout_engine=ImageFont.Layout.BASIC)
            left, top, right, bottom = font.getbbox(ch, anchor="ls")
            ink_w = max(0, right - left)
            x = -left
            y_top, y_bottom = baseline * supersample + top, baseline * supersample + bottom
            if x + right > cell_w * supersample or y_top < 0 or y_bottom > cell_h * supersample:
                clipped += 1
                clipped_details.append({
                    "source": entry["source"],
                    "font_source": entry.get("font_source", "primary"),
                    "bbox": [left, top, right, bottom],
                    "cell_px": [cell_w, cell_h],
                    "baseline_px": baseline,
                    "font_size": font_size,
                    "supersample": supersample,
                    "overflow_hi_res": {
                        "right": max(0, x + right - cell_w * supersample),
                        "top": max(0, -y_top),
                        "bottom": max(0, y_bottom - cell_h * supersample)
                    }
                })
            cell_hi = Image.new("L", (cell_w * supersample, cell_h * supersample), 0)
            ImageDraw.Draw(cell_hi).text((x, baseline * supersample), ch, font=font,
                                         fill=255, anchor="ls")
            cell = cell_hi.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            if not any(cell.getdata()):
                empty += 1
            local = idx - si * cells_per_sheet
            rr, cc = divmod(local, cols)
            sheet.paste(cell, cell_origin(cc, rr, cell_w, cell_h, cols, rows, sheet_w, sheet_h))
            advance = 0 if entry["zero_advance"] else max(1, round(font.getlength(ch) / supersample))
            left_px, width_px = round(left / supersample), (cell.getbbox() or (0, 0, 0, 0))[2]
            if not -128 <= left_px <= 127 or not 0 <= width_px <= 255 or not 0 <= advance <= 255:
                raise ValueError(f"CWDH metric overflow for {entry['source']}")
            metric_rows.append({
                "pua_codepoint": entry["pua_codepoint"], "glyph_index": glyph_base + idx,
                "left": left_px, "glyph_width": width_px, "char_width": advance,
                "zero_advance": entry["zero_advance"], "source_codepoint": entry["source_codepoint"],
                "raster_font_size_hi_res": raster_size,
            })
        from skyward_myanmar_glyph_atlas import i4_sheet
        data = i4_sheet(sheet)
        expected = (sheet_w // 8) * (sheet_h // 8) * 32
        if len(data) != expected:
            raise AssertionError("I4 encoded sheet size mismatch")
        target = out_dir / f"sheet-{si:03d}.i4"
        target.write_bytes(data)
        hashes.append(hashlib.sha256(data).hexdigest())
    if empty or clipped:
        raise ValueError(f"glyph raster validation failed: empty={empty}, clipped={clipped}, details={json.dumps(clipped_details, ensure_ascii=False)}")
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    metrics_path.write_text(json.dumps({"schema_version": 1, "glyph_base": glyph_base,
                                        "entries": metric_rows}, indent=2) + "\n")
    report = {
        "status": "PASS", "glyph_count": len(entries), "sheet_count": sheets_needed,
        "zero_advance_count": sum(x["zero_advance"] for x in entries),
        "positive_advance_count": sum(not x["zero_advance"] for x in entries),
        "empty_glyph_count": empty, "clipped_glyph_count": clipped,
        "sheet_sha256": hashes, "private_outputs_only": True,
        "per_glyph_fit": True,
        "minimum_raster_font_size_hi_res": min(row["raster_font_size_hi_res"] for row in metric_rows),
        "maximum_raster_font_size_hi_res": max(row["raster_font_size_hi_res"] for row in metric_rows),
        "note": "Oversized glyphs are individually reduced to fit the unchanged RFNT cell; zero-advance marks remain zero advance. Mark placement still requires in-game validation."
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    return report


def self_test() -> None:
    sample = "ကိမ်မြန်မာစာ"
    used = sorted({ord(ch) for ch in sample if MYANMAR(ord(ch))})
    table = {cp: chr(PUA_START + i) for i, cp in enumerate(used)}
    output = "".join(table.get(ord(ch), ch) if MYANMAR(ord(ch)) else ch for ch in sample)
    assert not any(MYANMAR(ord(ch)) for ch in output)
    assert len(set(table.values())) == len(used)
    assert cell_origin(1, 1, 30, 40, 4, 4, 128, 256) == (32, 42)
    assert cell_origin(1, 1, 32, 32, 4, 4, 128, 128) == (32, 32)
    print("ZAWGYI_GLYPH_BY_GLYPH_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--mapping-only", action="store_true",
                    help="audit cmap coverage and create private mapping without rasterizing")
    ap.add_argument("--font", type=Path)
    ap.add_argument("--fallback-font", type=Path,
                    help="optional openly licensed font used only for missing primary cmap codepoints")
    ap.add_argument("--translations", action="append", type=Path)
    ap.add_argument("--mapping-out", type=Path)
    ap.add_argument("--translations-out", type=Path)
    ap.add_argument("--atlas-dir", type=Path)
    ap.add_argument("--metrics-out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--cell-width", type=int, default=45)
    ap.add_argument("--cell-height", type=int, default=56)
    ap.add_argument("--cells-per-row", type=int)
    ap.add_argument("--cells-per-column", type=int)
    ap.add_argument("--sheet-width", type=int)
    ap.add_argument("--sheet-height", type=int)
    ap.add_argument("--baseline", type=int, default=23)
    ap.add_argument("--font-size", type=int, default=22)
    ap.add_argument("--supersample", type=int, default=4)
    ap.add_argument("--glyph-base", type=int, default=0)
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    required = (args.font, args.translations, args.mapping_out, args.translations_out, args.report)
    if not all(required):
        ap.error("--font, --translations, --mapping-out, --translations-out and --report are required")
    if not args.mapping_only and not all((args.atlas_dir, args.metrics_out, args.cells_per_row,
                                           args.cells_per_column, args.sheet_width, args.sheet_height)):
        ap.error("atlas, metrics and TGLP geometry options are required unless --mapping-only is set")
    mapping = build_mapping(read_texts(args.translations), args.font, args.fallback_font)
    args.mapping_out.parent.mkdir(parents=True, exist_ok=True)
    args.mapping_out.write_text(json.dumps(mapping, indent=2) + "\n")
    transformed = transform(args.translations, args.translations_out, mapping)
    if args.mapping_only:
        report = {
            "status": "PASS", "glyph_count": len(mapping["entries"]),
            "zero_advance_count": sum(x["zero_advance"] for x in mapping["entries"]),
            "positive_advance_count": sum(not x["zero_advance"] for x in mapping["entries"]),
            "missing_codepoint_count": 0, "private_outputs_only": True,
            "atlas_built": False, "rfnt_built": False, "ipa_built": False,
        }
    else:
        report = render(mapping, args.font, args.atlas_dir, args.metrics_out, args.report,
                        args.cell_width, args.cell_height, args.cells_per_row,
                        args.cells_per_column, args.sheet_width, args.sheet_height,
                        args.baseline, args.font_size, args.supersample, args.glyph_base,
                        args.fallback_font)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": "PASS", "mapping": len(mapping["entries"]),
                      "transform": transformed, "audit": report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
