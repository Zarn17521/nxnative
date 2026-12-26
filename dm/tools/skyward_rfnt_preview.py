#!/usr/bin/env python3
"""Draw a line of text from a rebuilt RFNT the way the game reads it (CMAP, CWDH, TGLP), plus its first sheet.

Latin letters come from the game's original glyphs: if they are unreadable, the assumed sheet layout or
format is wrong and no rebuilt font will work. Outputs hold game font pixels, so keep them private.
"""
from __future__ import annotations
import argparse, json, struct, sys
from pathlib import Path
from PIL import Image, ImageChops

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_offline_probe import sections, cwdh_metric, decode_sheet
from skyward_myanmar_zawgyi_glyph_builder import cell_origin


def cmap(data: bytes) -> dict[int, int]:
    endian, rows = sections(data)
    found: dict[int, int] = {}
    for tag, pos, _ in rows:
        if tag != "CMAP":
            continue
        begin, end, method = struct.unpack_from(endian + "HHH", data, pos + 8)
        info = pos + 0x14
        if method == 0:
            base = struct.unpack_from(endian + "H", data, info)[0]
            pairs = [(c, base + c - begin) for c in range(begin, end + 1)]
        elif method == 1:
            pairs = list(enumerate(struct.unpack_from(f"{endian}{end - begin + 1}H", data, info), begin))
        else:
            n = struct.unpack_from(endian + "H", data, info)[0]
            flat = struct.unpack_from(f"{endian}{n * 2}H", data, info + 2)
            pairs = list(zip(flat[::2], flat[1::2]))
        for c, glyph in pairs:
            if glyph != 0xFFFF:
                found.setdefault(c, glyph)
    return found


def draw(data: bytes, text: str, out_dir: Path, stem: str) -> None:
    a = inspect_font(data, stem)["glyph_atlas"]
    cw, ch = a["cell_width"], a["cell_height"]
    cols, rows = a["cells_per_row"], a["cells_per_column"]
    sw, sh, size = a["sheet_width"], a["sheet_height"], a["sheet_size_bytes"]
    cache: dict[int, Image.Image] = {}

    def sheet(i: int) -> Image.Image:
        if i not in cache:
            start = a["sheet_data_offset"] + i * size
            pixels = decode_sheet(data[start:start + size], sw, sh)
            cache[i] = Image.new("L", (sw, sh))
            cache[i].putdata([v * 17 for row in pixels for v in row])
        return cache[i]

    table = cmap(data)
    line = Image.new("L", (max(1, len(text)) * cw + 2 * cw, ch + 16), 0)
    x, missing = cw, 0
    for char in text:
        glyph = table.get(ord(char))
        if glyph is None:
            missing += 1
            continue
        si, local = divmod(glyph, cols * rows)
        row, col = divmod(local, cols)
        x0, y0 = cell_origin(col, row, cw, ch, cols, rows, sw, sh)
        m = cwdh_metric(data, glyph)
        if m["glyph_width"]:
            cell = sheet(si).crop((x0, y0, x0 + m["glyph_width"], y0 + ch))
            box = (x + m["left"], 8, x + m["left"] + cell.width, 8 + ch)
            line.paste(ImageChops.lighter(line.crop(box), cell), box)
        x += m["char_width"]
    line.crop((0, 0, x + cw, ch + 16)).save(out_dir / f"{stem}-line.png")
    sheet(0).save(out_dir / f"{stem}-original-sheet0.png")
    print(f"{stem}: cell={cw}x{ch} grid={cols}x{rows} sheet={sw}x{sh} characters_without_glyph={missing}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--replacements", type=Path, required=True)
    ap.add_argument("--mapping", type=Path, required=True)
    ap.add_argument("--zawgyi-text", required=True, help="already Zawgyi-encoded sample")
    ap.add_argument("--output-dir", type=Path, required=True)
    args = ap.parse_args()
    table = {e["source_codepoint"]: chr(e["pua_codepoint"])
             for e in json.loads(args.mapping.read_text(encoding="utf-8"))["entries"]}
    text = "".join(table.get(ord(c), c) for c in args.zawgyi_text)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for i, entry in enumerate(json.loads(args.replacements.read_text(encoding="utf-8"))["fonts"]):
        draw(Path(entry["replacement_path"]).read_bytes(), text, args.output_dir, f"font-{i:02d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
