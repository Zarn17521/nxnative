#!/usr/bin/env python3
"""Build and round-trip a synthetic RFNT only; never edits or exports game fonts.

This probe validates the container/section writer and the existing RFNT parser
against a tiny generated font containing FINF, TGLP, CWDH and CMAP sections.
The atlas is synthetic one-tile I4 data, not copied from any game asset.
"""
from __future__ import annotations

import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_rfnt_myanmar_coverage import inspect_font

HEADER = struct.Struct(">4sHHIHH")
SECTION = struct.Struct(">4sI")


def make_section(tag: bytes, payload: bytes) -> bytes:
    if len(tag) != 4:
        raise ValueError("section tag must be four bytes")
    padding = (-len(payload)) % 4
    payload = payload + bytes(padding)
    return SECTION.pack(tag, SECTION.size + len(payload)) + payload


def build_synthetic_rfnt() -> bytes:
    # FINF: UTF-16 encoding marker; remaining bytes are reserved synthetic data.
    finf = bytearray(24)
    finf[7] = 1
    finf_section = make_section(b"FINF", bytes(finf))

    # TGLP: four 8x8 I4 glyph cells in one 32x8 sheet (128 bytes).
    # The sheet pointer is an absolute file offset.
    tglp = bytearray(160)
    struct.pack_into(">4B", tglp, 0, 8, 8, 6, 8)
    tglp_start = HEADER.size + len(finf_section)
    sheet_pointer = tglp_start + 32
    struct.pack_into(">IHHHHHHI", tglp, 4, 128, 1, 0, 4, 1, 32, 8, sheet_pointer)
    tglp[24:160] = bytes([0xF0]) + bytes(127)
    tglp_section = make_section(b"TGLP", bytes(tglp))

    # CWDH: four glyph metrics, three bytes per glyph.
    cwdh = struct.pack(">HHI", 0, 3, 0) + bytes([8, 0, 8] * 4)
    cwdh_section = make_section(b"CWDH", cwdh)

    # CMAP method 0: U+1000..U+1003 map to glyph indices 0..3.
    cmap = struct.pack(">HHH", 0x1000, 0x1003, 0) + struct.pack(">I", 0) + struct.pack(">H", 0) + bytes(2)
    cmap_section = make_section(b"CMAP", cmap)

    body = finf_section + tglp_section + cwdh_section + cmap_section
    total_size = HEADER.size + len(body)
    header = HEADER.pack(b"RFNT", 0xFEFF, 0x0104, total_size, HEADER.size, 4)
    return header + body


def run_probe(out: Path | None = None) -> dict:
    original = build_synthetic_rfnt()
    parsed = inspect_font(original, "synthetic-only.brfnt")
    atlas = parsed["glyph_atlas"]
    mappings = {row["codepoint"]: row["glyph_index"] for row in parsed["myanmar_mappings"]}
    expected = {f"U+{cp:04X}": cp - 0x1000 for cp in range(0x1000, 0x1004)}
    assert mappings == expected, mappings
    assert parsed["myanmar_codepoint_count"] == 4
    assert parsed["invalid_glyph_index_count"] == 0
    assert atlas["glyph_capacity"] == 4
    assert atlas["sheet_size_bytes"] == 128
    assert atlas["sheet_data_offset"] == 80
    assert all(atlas["validation"].values()), atlas["validation"]

    # Rebuild from the same synthetic section bytes and require byte-identical output.
    rebuilt = build_synthetic_rfnt()
    assert rebuilt == original
    reparsed = inspect_font(rebuilt, "synthetic-roundtrip.brfnt")
    assert reparsed["myanmar_codepoint_count"] == 4

    malformed_checks = 0
    for damaged in (rebuilt[:-1], b"NOPE" + rebuilt[4:]):
        try:
            inspect_font(damaged, "malformed-synthetic.brfnt")
        except ValueError:
            malformed_checks += 1
    assert malformed_checks == 2

    report = {
        "schema_version": 1,
        "status": "PASS",
        "scope": "synthetic RFNT writer/parser round-trip only",
        "synthetic_file_size": len(original),
        "sections": ["FINF", "TGLP", "CWDH", "CMAP"],
        "synthetic_cmap_entries": len(mappings),
        "atlas_validation": atlas["validation"],
        "byte_identical_rebuild": rebuilt == original,
        "readback_pass": reparsed["myanmar_codepoint_count"] == 4,
        "malformed_input_rejections": malformed_checks,
        "game_assets_read_or_modified": False,
        "game_runtime_modified": False,
        "note": "This does not validate real-font mutation, atlas rasterization, game renderer compatibility, RomFS repacking, or in-game display.",
    }
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    report = run_probe(args.out)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
