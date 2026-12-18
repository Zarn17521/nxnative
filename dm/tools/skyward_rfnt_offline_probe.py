#!/usr/bin/env python3
"""Offline private-runner probe of rebuilt BRFNT PUA -> CWDH -> TGLP -> GX I4."""
from __future__ import annotations
import argparse, json, struct, sys
from pathlib import Path
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font
from skyward_rfnt_synthetic_writer_probe import decode_i4_tiles

EXPECTED_FONTS = 8  # 3 direct locale fonts + 5 archive-local fonts, including 2 diagnostic aliases


def sections(data):
    if len(data) < 16 or data[:4] != b"RFNT":
        raise ValueError("invalid RFNT header")
    endian = ">" if data[4:6] == b"\xfe\xff" else "<" if data[4:6] == b"\xff\xfe" else None
    if endian is None:
        raise ValueError("invalid RFNT BOM")
    _, _, _, total, header_size, count = struct.unpack_from(endian + "4sHHIHH", data)
    if total != len(data) or not 16 <= header_size <= len(data):
        raise ValueError("RFNT bounds mismatch")
    result, pos = [], header_size
    for i in range(count):
        if pos + 8 > len(data):
            raise ValueError("truncated section header")
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError("invalid section size")
        result.append((tag.decode("ascii", "replace"), pos, size))
        pos += size
    if pos != len(data):
        raise ValueError("section table/file size mismatch")
    return endian, result


def cwdh_metric(data, glyph):
    endian, rows = sections(data)
    found = []
    for tag, pos, size in rows:
        if tag != "CWDH":
            continue
        if size < 16:
            raise ValueError("truncated CWDH")
        first, last = struct.unpack_from(endian + "HH", data, pos + 8)
        if last < first or 16 + (last - first + 1) * 3 > size:
            raise ValueError("CWDH range exceeds section")
        if first <= glyph <= last:
            left, gw, advance = struct.unpack_from(endian + "bBB", data, pos + 16 + (glyph-first)*3)
            found.append({"left": left, "glyph_width": gw, "char_width": advance})
    if len(found) != 1:
        raise ValueError(f"glyph {glyph}: expected one CWDH metric, got {len(found)}")
    return found[0]


def decode_sheet(blob, width, height):
    if width <= 0 or height <= 0 or width % 8 or height % 8:
        raise ValueError("I4 sheet dimensions must be multiples of 8")
    across = width // 8
    tiles = decode_i4_tiles(blob, across * (height // 8))
    pixels = [[0] * width for _ in range(height)]
    for i, tile in enumerate(tiles):
        ox, oy = (i % across) * 8, (i // across) * 8
        for y in range(8):
            for x in range(8):
                pixels[oy+y][ox+x] = tile[y][x]
    return pixels


def probe(path, romfs_path, preview_dir, pua_start, pua_end, zero_advance):
    data = path.read_bytes()
    meta = inspect_font(data, romfs_path)
    a = meta["glyph_atlas"]
    if a["sheet_format_code"] != 0 or a["sheet_format_name"] != "I4":
        raise ValueError("font atlas is not GX I4")
    if not all(v is True for v in a["validation"].values()):
        raise ValueError(f"TGLP geometry invalid: {a['validation']}")
    start, size, count = a["sheet_data_offset"], a["sheet_size_bytes"], a["sheet_count"]
    if start + size * count > len(data):
        raise ValueError("TGLP sheet data outside RFNT")
    pua = {int(r["codepoint"][2:], 16): r["glyph_index"] for r in meta["pua_mappings"]}
    base = pua.get(0xE000)
    cw, ch = a["cell_width"], a["cell_height"]
    cpr, cpc = a["cells_per_row"], a["cells_per_column"]
    per_sheet = cpr * cpc
    if per_sheet <= 0:
        raise ValueError("invalid TGLP cell capacity")
    sheets = [decode_sheet(data[start+i*size:start+(i+1)*size], a["sheet_width"], a["sheet_height"])
              for i in range(count)]
    results = []
    failures = []
    seen_glyphs = set()
    for cp in range(pua_start, pua_end + 1):
        glyph = pua.get(cp)
        expected = base + cp - PUA_START if base is not None else None
        cmap_ok = glyph is not None and glyph == expected
        metric, metric_ok, cell = None, False, None
        bounds_ok = ink_ok = False
        pixel_info = None
        if glyph is not None:
            seen_glyphs.add(glyph)
            try:
                metric = cwdh_metric(data, glyph)
                expected_zero = cp in zero_advance\n                metric_ok = metric["glyph_width"] > 0 and (metric["char_width"] == 0 if expected_zero else metric["char_width"] > 0)
            except Exception as exc:
                metric = {"error": f"{type(exc).__name__}: {exc}"}
            si, local = divmod(glyph, per_sheet)
            row, col = divmod(local, cpr)
            x0, y0 = col*cw, row*ch
            x1, y1 = x0+cw, y0+ch
            bounds_ok = (si < len(sheets) and row < cpc and col < cpr and
                         x1 <= a["sheet_width"] and y1 <= a["sheet_height"])
            cell = {"sheet_index": si, "row": row, "col": col,
                    "rect": [x0, y0, cw, ch], "in_bounds": bounds_ok}
            if bounds_ok:
                vals = [sheets[si][y][x] for y in range(y0, y1) for x in range(x0, x1)]
                nz, maximum = sum(v > 0 for v in vals), max(vals, default=0)
                ink_ok = nz > 0
                if cp in {pua_start, (pua_start + pua_end) // 2, pua_end}:
                    name = f"{path.stem}_U+{cp:04X}.png"
                    image = Image.new("L", (cw, ch))
                    image.putdata([v*17 for v in vals])
                    image.save(preview_dir / name)
                    pixel_info = {"non_zero_pixels": nz, "max_intensity": maximum,
                                  "has_ink": ink_ok, "preview_png": name}
        passed = cmap_ok and metric_ok and bounds_ok and ink_ok
        if not passed:
            failures.append({"codepoint": f"U+{cp:04X}", "glyph_index": glyph,
                             "cmap_match": cmap_ok, "cwdh_valid": metric_ok,
                             "tglp_in_bounds": bounds_ok, "has_ink": ink_ok})
        results.append({"codepoint": f"U+{cp:04X}", "glyph_index": glyph,
                        "cmap_match": cmap_ok, "cwdh_valid": metric_ok,
                        "tglp_in_bounds": bounds_ok, "has_ink": ink_ok,
                        "preview": pixel_info})
    summary = {
        "expected_pua_count": pua_end - pua_start + 1,
        "mapped_pua_count": sum(1 for cp in range(pua_start, pua_end + 1) if cp in pua),
        "unique_glyph_indices": len(seen_glyphs),
        "duplicate_glyph_indices": len(seen_glyphs) != (pua_end - pua_start + 1),
        "cmap_pass_count": sum(x["cmap_match"] for x in results),
        "cwdh_pass_count": sum(x["cwdh_valid"] for x in results),
        "tglp_bounds_pass_count": sum(x["tglp_in_bounds"] for x in results),
        "nonempty_pixel_pass_count": sum(x["has_ink"] for x in results),
        "failure_count": len(failures),
    }
    return {"font_file": path.name, "romfs_path": romfs_path, "pua_base_index": base,
            "summary": summary, "failures": failures, "probes": results,
            "status": "PASS" if not failures and len(results) == EXPECTED_PUA_COUNT and
                      len(seen_glyphs) == EXPECTED_PUA_COUNT else "FAIL"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--font-set-dir", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    args = ap.parse_args()
    previews = args.output_dir / "previews"
    previews.mkdir(parents=True, exist_ok=True)
    fonts, errors, passed = [], [], True
    try:
        manifest = json.loads((args.font_set_dir / "font-replacements.json").read_text(encoding="utf-8"))
        entries = manifest.get("fonts", [])
        if not isinstance(entries, list) or len(entries) != EXPECTED_FONTS:
            raise ValueError(f"expected {EXPECTED_FONTS} fonts, got {len(entries) if isinstance(entries, list) else 'invalid'}")
        for entry in entries:
            rp, source = entry.get("replacement_path"), entry.get("source_file")
            if not isinstance(rp, str) or not isinstance(source, str):
                raise ValueError("manifest entry missing replacement_path/source_file")
            path = Path(rp)
            if not path.is_absolute():
                path = args.font_set_dir / path
            try:
                item = probe(path, source, previews, pua_start, pua_end, zero_advance)
            except Exception as exc:
                item = {"font_file": path.name, "romfs_path": source, "status": "FAIL",
                        "error": f"{type(exc).__name__}: {exc}"}
                errors.append({"font": str(path), "error": item["error"]})
            fonts.append(item)
            passed = passed and item["status"] == "PASS"
    except Exception as exc:
        errors.append({"error": f"{type(exc).__name__}: {exc}"})
        passed = False
    report = {"schema_version": 1, "probe_range": f"U+{pua_start:04X}..U+{pua_end:04X}",
              "expected_font_count": EXPECTED_FONTS, "font_count": len(fonts),
              "expected_checks_per_font": pua_end - pua_start + 1,
              "probe_count": sum(len(x.get("probes", [])) for x in fonts),
              "overall_status": "PASS" if passed and len(fonts) == EXPECTED_FONTS else "FAIL",
              "fonts": fonts, "errors": errors, "private_font_bytes_exported": False,
              "note": "Exhaustive offline checks for every codepoint PUA glyph: CMAP sequence, unique glyph index, zero/positive CWDH advances as mapped, TGLP bounds, and non-zero I4 pixels. Runtime font selection/rendering remains unverified."}
    target = args.output_dir / "rfnt_offline_probe_report.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"overall_status": report["overall_status"], "font_count": len(fonts),
                      "probe_count": report["probe_count"], "error_count": len(errors),
                      "report": str(target)}, ensure_ascii=False))
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
