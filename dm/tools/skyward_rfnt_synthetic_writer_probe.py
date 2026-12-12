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



def extract_sections(data: bytes) -> list[tuple[bytes, bytes]]:
    """Return ordered (tag, payload) pairs from a validated RFNT container."""
    if len(data) < HEADER.size:
        raise ValueError("truncated RFNT header")
    magic, bom, version, declared_size, header_size, section_count = HEADER.unpack_from(data)
    if magic != b"RFNT" or bom != 0xFEFF:
        raise ValueError("unsupported synthetic RFNT header")
    if declared_size != len(data) or header_size < HEADER.size or header_size > len(data):
        raise ValueError("invalid RFNT container bounds")
    sections = []
    offset = header_size
    for _ in range(section_count):
        if offset + SECTION.size > len(data):
            raise ValueError("truncated section header")
        tag, size = SECTION.unpack_from(data, offset)
        if size < SECTION.size or offset + size > len(data):
            raise ValueError("invalid section bounds")
        sections.append((tag, data[offset + SECTION.size:offset + size]))
        offset += size
    if offset != len(data):
        raise ValueError("unaccounted bytes after RFNT sections")
    return sections


def serialize_rfnt(sections: list[tuple[bytes, bytes]]) -> bytes:
    """Serialize ordered RFNT sections, recalculating section and file sizes."""
    if not sections:
        raise ValueError("RFNT must contain sections")
    body = b"".join(make_section(tag, payload) for tag, payload in sections)
    total_size = HEADER.size + len(body)
    header = HEADER.pack(b"RFNT", 0xFEFF, 0x0104, total_size, HEADER.size, len(sections))
    return header + body


def mutate_synthetic_font(original: bytes) -> bytes:
    """Add one synthetic Myanmar mapping, atlas cell, and width metric."""
    sections = extract_sections(original)
    changed = []
    seen = set()
    for tag, payload in sections:
        payload = bytearray(payload)
        if tag == b"TGLP":
            # Expand one 32-byte I4 tile-row to five 8x8 glyph cells (160 bytes).
            struct.pack_into(">IHHHHHHI", payload, 4, 160, 1, 0, 5, 1, 40, 8,
                             HEADER.size + len(make_section(b"FINF", bytes(24))) + SECTION.size + 24)
            payload.extend(bytes(32))
            seen.add(b"TGLP")
        elif tag == b"CWDH":
            # Extend the metrics range from glyphs 0..3 to 0..4.
            first, last = struct.unpack_from(">HH", payload, 0)
            if (first, last) != (0, 3):
                raise ValueError("unexpected synthetic CWDH range")
            struct.pack_into(">H", payload, 2, 4)
            payload.extend(bytes([8, 0, 8]))
            seen.add(b"CWDH")
        elif tag == b"CMAP":
            # Extend the direct mapping range U+1000..U+1003 to U+1004.
            begin, end, method = struct.unpack_from(">HHH", payload, 0)
            if (begin, end, method) != (0x1000, 0x1003, 0):
                raise ValueError("unexpected synthetic CMAP range")
            struct.pack_into(">H", payload, 2, 0x1004)
            seen.add(b"CMAP")
        changed.append((tag, bytes(payload)))
    if seen != {b"TGLP", b"CWDH", b"CMAP"}:
        raise ValueError("synthetic RFNT is missing a required mutable section")
    return serialize_rfnt(changed)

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

    # Generic container writer must preserve section order and byte-identical round-trip.
    rebuilt = serialize_rfnt(extract_sections(original))
    assert rebuilt == original
    reparsed = inspect_font(rebuilt, "synthetic-roundtrip.brfnt")
    assert reparsed["myanmar_codepoint_count"] == 4

    # Exercise real synthetic mutations: one new CMAP entry, atlas cell, and CWDH metric.
    mutated = mutate_synthetic_font(original)
    mutated_result = inspect_font(mutated, "synthetic-mutated.brfnt")
    mutated_atlas = mutated_result["glyph_atlas"]
    mutated_mappings = {row["codepoint"]: row for row in mutated_result["myanmar_mappings"]}
    assert len(mutated_mappings) == 5, mutated_mappings
    assert mutated_mappings["U+1004"]["glyph_index"] == 4
    assert mutated_mappings["U+1004"]["has_width_metrics"] is True
    assert mutated_result["invalid_glyph_index_count"] == 0
    assert mutated_atlas["glyph_capacity"] == 5
    assert mutated_atlas["sheet_size_bytes"] == 160
    assert mutated_atlas["sheet_width"] == 40
    assert all(mutated_atlas["validation"].values()), mutated_atlas["validation"]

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
        "scope": "synthetic RFNT generic serialization and mutation/read-back only",
        "synthetic_file_size": len(original),
        "sections": ["FINF", "TGLP", "CWDH", "CMAP"],
        "synthetic_cmap_entries": len(mappings),
        "atlas_validation": atlas["validation"],
        "byte_identical_rebuild": rebuilt == original,
        "readback_pass": reparsed["myanmar_codepoint_count"] == 4,\n        "synthetic_mutation_readback_pass": len(mutated_mappings) == 5 and mutated_mappings["U+1004"]["has_width_metrics"],\n        "synthetic_mutated_glyph_capacity": mutated_atlas["glyph_capacity"],\n        "synthetic_mutated_cmap_entries": len(mutated_mappings),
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
