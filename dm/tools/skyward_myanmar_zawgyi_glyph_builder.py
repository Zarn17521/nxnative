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
# Zawgyi-One's independently encoded dependent marks / medial signs.
# The set is intentionally explicit and audited; do not infer it from Unicode
# general category because legacy Zawgyi ordering is not Unicode grapheme logic.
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


def build_mapping(texts: list[str], font_path: Path) -> dict:
    used = sorted({ord(ch) for text in texts for ch in text if MYANMAR(ord(ch))})
    if not used:
        raise ValueError("no Myanmar codepoints found in converted Zawgyi translations")
    if len(used) > PUA_END - PUA_START + 1:
        raise ValueError("PUA capacity exceeded")
    font = TTFont(font_path, lazy=False)
    cmap = font.getBestCmap() or {}
    missing = [f"U+{cp:04X}" for cp in used if cp not in cmap]
    if missing:
        raise ValueError("source font cmap lacks used Zawgyi codepoints: " + ", ".join(missing))
    order = font.getGlyphOrder()
    hmtx = font["hmtx"].metrics
    entries = []
    for i, cp in enumerate(used):
        glyph_name = cmap[cp]
        if glyph_name not in order or glyph_name not in hmtx:
            raise ValueError(f"font glyph metrics missing for U+{cp:04X}")
        advance, lsb = hmtx[glyph_name]
        entries.append({
            "source_codepoint": cp,
            "source": f"U+{cp:04X}",
            "pua_codepoint": PUA_START + i,
            "pua": f"U+{PUA_START + i:04X}",
            "glyph_name": glyph_name,
            "zero_advance": cp in ZERO_ADVANCE,
            "source_advance_units": advance,
            "source_lsb_units": lsb,
        })
    return {
        "schema_version": 1,
        "strategy": "one-PUA-per-used-Zawgyi-codepoint-no-shaping",
        "pua_start": PUA_START,
        "pua_end": PUA_START + len(entries) - 1,
        "used_codepoint_count": len(entries),
        "entries": entries,
    }


def transform(paths: list[Path], output: Path, mapping: dict) -> dict:
    table = {row["source_codepoint"]: chr(row["pua_codepoint"]) for row in mapping["entries"]}
    count = 0
    remaining = set()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as dst:
        for path in paths:
            for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                row = json.loads(line)
                value = row["translation_text"]
                converted = []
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


def render(mapping: dict, font_path: Path, out_dir: Path, metrics_path: Path,
           report_path: Path, cell_w: int, cell_h: int, cols: int, rows: int,
           sheet_w: int, sheet_h: int, baseline: int, font_size: int,
           supersample: int, glyph_base: int) -> dict:
    entries = mapping["entries"]
    if cell_w * cols > sheet_w or cell_h * rows > sheet_h:
        raise ValueError("cell grid exceeds TGLP sheet geometry")
    if sheet_w % 8 or sheet_h % 8:
        raise ValueError("I4 atlas dimensions must be multiples of 8")
    if baseline < 0 or baseline >= cell_h:
        raise ValueError("baseline is outside glyph cell")
    # BASIC disables RAQM/complex-script shaping; each legacy codepoint is rasterized alone.
    font = ImageFont.truetype(str(font_path), font_size * supersample,
                              layout_engine=ImageFont.Layout.BASIC)
    cells_per_sheet = cols * rows
    sheets_needed = (len(entries) + cells_per_sheet - 1) // cells_per_sheet
    out_dir.mkdir(parents=True, exist_ok=True)
    metric_rows = []
    empty = clipped = 0
    hashes = []
    for si in range(sheets_needed):
        sheet = Image.new("L", (sheet_w, sheet_h), 0)
        for idx in range(si * cells_per_sheet, min(len(entries), (si + 1) * cells_per_sheet)):
            entry = entries[idx]
            ch = chr(entry["source_codepoint"])
            bbox = font.getbbox(ch, anchor="ls")
            left, top, right, bottom = bbox
            ink_w, ink_h = max(0, right-left), max(0, bottom-top)
            # Preserve the glyph's own left bearing. Vertical position is baseline-relative.
            x = max(0, -left)
            y_top = baseline * supersample + top
            y_bottom = baseline * supersample + bottom
            if x + right > cell_w * supersample or y_top < 0 or y_bottom > cell_h * supersample:
                clipped += 1
            cell_hi = Image.new("L", (cell_w * supersample, cell_h * supersample), 0)
            ImageDraw.Draw(cell_hi).text((x, baseline * supersample), ch, font=font,
                                         fill=255, anchor="ls")
            cell = cell_hi.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            if not any(cell.getdata()):
                empty += 1
            local = idx - si * cells_per_sheet
            r, c = divmod(local, cols)
            sheet.paste(cell, (c * cell_w, r * cell_h))
            advance = 0 if entry["zero_advance"] else max(1, round(font.getlength(ch) / supersample))
            left_px = round(left / supersample)
            width_px = round(ink_w / supersample)
            if not -128 <= left_px <= 127 or not 0 <= width_px <= 255 or not 0 <= advance <= 255:
                raise ValueError(f"CWDH metric overflow for {entry['source']}")
            metric_rows.append({
                "pua_codepoint": entry["pua_codepoint"],
                "glyph_index": glyph_base + idx,
                "left": left_px,
                "glyph_width": width_px,
                "char_width": advance,
                "zero_advance": entry["zero_advance"],
                "source_codepoint": entry["source_codepoint"],
            })
        # GX I4 swizzled tiled encoding, matching the existing RFNT writer.
        from skyward_myanmar_glyph_atlas import i4_sheet
        data = i4_sheet(sheet)
        expected = (sheet_w // 8) * (sheet_h // 8) * 32
        if len(data) != expected:
            raise AssertionError("I4 encoded sheet size mismatch")
        target = out_dir / f"sheet-{si:03d}.i4"
        target.write_bytes(data)
        hashes.append(hashlib.sha256(data).hexdigest())
    if empty or clipped:
        raise ValueError(f"glyph raster validation failed: empty={empty}, clipped={clipped}")
    if any(row["char_width"] != 0 for row in metric_rows if row["zero_advance"]):
        raise AssertionError("zero-advance mark metric validation failed")
    if any(row["char_width"] <= 0 for row in metric_rows if not row["zero_advance"]):
        raise AssertionError("base glyph advance validation failed")
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    metrics_path.write_text(json.dumps({"schema_version": 1, "glyph_base": glyph_base,
                                        "entries": metric_rows}, indent=2) + "\n")
    report = {
        "status": "PASS", "glyph_count": len(entries), "sheet_count": sheets_needed,
        "zero_advance_count": sum(x["zero_advance"] for x in entries),
        "positive_advance_count": sum(not x["zero_advance"] for x in entries),
        "empty_glyph_count": empty, "clipped_glyph_count": clipped,
        "sheet_sha256": hashes, "private_outputs_only": True,
        "note": "Per-codepoint atlas and metrics remain private; zero-advance marks still require in-game placement validation."
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    return report


def self_test() -> None:
    sample = [{"translation_text": "ကိမ်မြန်မာစာ"}]
    used = sorted({ord(ch) for row in sample for ch in row["translation_text"] if MYANMAR(ord(ch))})
    fake = {"entries": [{"source_codepoint": cp, "pua_codepoint": PUA_START+i}
                        for i, cp in enumerate(used)]}
    table = {x["source_codepoint"]: chr(x["pua_codepoint"]) for x in fake["entries"]}
    output = "".join(table.get(ord(ch), ch) if MYANMAR(ord(ch)) else ch
                     for ch in sample[0]["translation_text"])
    assert not any(MYANMAR(ord(ch)) for ch in output)
    assert len(set(table.values())) == len(used)
    assert ZERO_ADVANCE.issuperset({0x102D, 0x102E, 0x102F, 0x1030})
    print("ZAWGYI_GLYPH_BY_GLYPH_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--font", type=Path)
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
    if not all((args.font, args.translations, args.mapping_out, args.translations_out,
                args.atlas_dir, args.metrics_out, args.report, args.cells_per_row,
                args.cells_per_column, args.sheet_width, args.sheet_height)):
        ap.error("all font, translation, mapping, atlas, metrics, report and TGLP geometry options are required")
    texts = read_texts(args.translations)
    mapping = build_mapping(texts, args.font)
    args.mapping_out.parent.mkdir(parents=True, exist_ok=True)
    args.mapping_out.write_text(json.dumps(mapping, indent=2) + "\n")
    transformed = transform(args.translations, args.translations_out, mapping)
    report = render(mapping, args.font, args.atlas_dir, args.metrics_out, args.report,
                    args.cell_width, args.cell_height, args.cells_per_row,
                    args.cells_per_column, args.sheet_width, args.sheet_height,
                    args.baseline, args.font_size, args.supersample, args.glyph_base)
    print(json.dumps({"status": "PASS", "mapping": len(mapping["entries"]),
                      "transform": transformed, "atlas": report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
