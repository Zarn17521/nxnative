#!/usr/bin/env python3
"""Audit absolute section pointers and CWDH/CMAP chains in RFNT files.

Only offsets, section tags, counts and validation results are written to JSON.
Font binaries and atlas pixels stay on the private runner.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import struct

HEADER_SIZE = 16

def audit(data: bytes, path: str = "") -> dict:
    if len(data) < HEADER_SIZE or data[:4] != b"RFNT":
        raise ValueError("invalid RFNT header")
    if data[4:6] == b"\xfe\xff":
        endian = ">"
    elif data[4:6] == b"\xff\xfe":
        endian = "<"
    else:
        raise ValueError("unsupported byte-order marker")
    declared, header_size, count = struct.unpack_from(endian + "IHH", data, 8)
    if declared != len(data) or header_size < HEADER_SIZE or header_size > len(data):
        raise ValueError("invalid RFNT file bounds")
    sections = []
    pos = header_size
    for index in range(count):
        if pos + 8 > len(data):
            raise ValueError("truncated section header")
        tag, size = struct.unpack_from(endian + "4sI", data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError("invalid section size")
        sections.append({"tag": tag.decode("ascii", "replace"), "offset": pos, "size": size})
        pos += size
    if pos != len(data):
        raise ValueError("section table does not end at file size")
    by_tag = {tag: [s for s in sections if s["tag"] == tag] for tag in ("FINF","TGLP","CWDH","CMAP")}
    if len(by_tag["FINF"]) != 1 or len(by_tag["TGLP"]) != 1:
        raise ValueError("expected exactly one FINF and one TGLP")
    finf = by_tag["FINF"][0]
    if finf["size"] < 0x20:
        raise ValueError("FINF shorter than 0x28 bytes")
    # FINF offsets are absolute file offsets to section payloads (section + 8).
    finf_fields = {
        "TGLP": struct.unpack_from(endian + "I", data, finf["offset"] + 0x10)[0],
        "CWDH": struct.unpack_from(endian + "I", data, finf["offset"] + 0x14)[0],
        "CMAP": struct.unpack_from(endian + "I", data, finf["offset"] + 0x18)[0],
    }
    checks = {}
    expected_first = {
        "TGLP": by_tag["TGLP"][0]["offset"] + 8,
        "CWDH": by_tag["CWDH"][0]["offset"] + 8 if by_tag["CWDH"] else 0,
        "CMAP": by_tag["CMAP"][0]["offset"] + 8 if by_tag["CMAP"] else 0,
    }
    for tag, value in finf_fields.items():
        checks["FINF_to_" + tag] = value == expected_first[tag]
    chain_details = {}
    for tag, link_offset in (("CWDH", 0x0C), ("CMAP", 0x10)):
        items = by_tag[tag]
        observed = []
        for i, section in enumerate(items):
            if section["size"] < link_offset + 4:
                raise ValueError(f"truncated {tag} link header")
            value = struct.unpack_from(endian + "I", data, section["offset"] + link_offset)[0]
            expected = items[i + 1]["offset"] + 8 if i + 1 < len(items) else 0
            observed.append({"section_offset": section["offset"], "next_pointer": value,
                             "expected_next_pointer": expected, "valid": value == expected})
        chain_details[tag] = observed
        checks[tag + "_chain"] = all(x["valid"] for x in observed)
    # Validate TGLP's absolute sheet pointer remains inside its own section.
    tglp = by_tag["TGLP"][0]
    if tglp["size"] < 0x20:
        raise ValueError("truncated TGLP header")
    sheet_size = struct.unpack_from(endian + "I", data, tglp["offset"] + 0x0C)[0]
    sheet_count = struct.unpack_from(endian + "H", data, tglp["offset"] + 0x10)[0]
    sheet_ptr = struct.unpack_from(endian + "I", data, tglp["offset"] + 0x1C)[0]
    checks["TGLP_sheet_data_inside_section"] = (
        sheet_ptr >= tglp["offset"] + 0x20 and
        sheet_ptr + sheet_size * sheet_count <= tglp["offset"] + tglp["size"]
    )
    return {
        "path": path, "size": len(data), "section_count": count,
        "section_counts": {tag: len(rows) for tag, rows in by_tag.items()},
        "finf_pointers": finf_fields, "expected_finf_targets": expected_first,
        "chain_details": chain_details, "checks": checks,
        "all_pointer_checks_pass": all(checks.values()),
        "note": "Metadata only; no font binary bytes or atlas pixels are exported."
    }

def self_test() -> None:
    # RFNT with FINF, TGLP, two CWDH blocks and two CMAP blocks.
    def sec(tag: bytes, payload: bytes) -> bytes:
        payload += bytes((-len(payload)) % 4)
        return struct.pack(">4sI", tag, 8 + len(payload)) + payload
    finf_payload = bytearray(32)
    finf_sec = sec(b"FINF", finf_payload)
    tglp_payload = bytearray(24 + 32)
    struct.pack_into(">IHHHHHHI", tglp_payload, 4, 32, 1, 0, 1, 1, 8, 8, 0)
    # section offsets can be calculated before assembling since section sizes are fixed
    tglp_off = 16 + len(finf_sec)
    tglp_payload[20:24] = struct.pack(">I", tglp_off + 32)
    tglp_sec = sec(b"TGLP", tglp_payload)
    cwdh_payload = struct.pack(">HHI", 0, 0, 0) + bytes(4)
    cmap_payload = struct.pack(">HHHHIH", 0x1000, 0x1000, 0, 0, 0, 0)
    cwdh1 = sec(b"CWDH", cwdh_payload); cwdh2 = sec(b"CWDH", cwdh_payload)
    cmap1 = sec(b"CMAP", cmap_payload); cmap2 = sec(b"CMAP", cmap_payload)
    starts = {}
    cursor = 16
    for tag, blob in ((b"FINF", finf_sec),(b"TGLP",tglp_sec),(b"CWDH",cwdh1),(b"CWDH",cwdh2),(b"CMAP",cmap1),(b"CMAP",cmap2)):
        starts.setdefault(tag, []).append(cursor)
        cursor += len(blob)
    finf = bytearray(finf_sec)
    struct.pack_into(">III", finf, 0x10, starts[b"TGLP"][0]+8, starts[b"CWDH"][0]+8, starts[b"CMAP"][0]+8)
    def patch_link(blob: bytes, field: int, target: int) -> bytes:
        out = bytearray(blob); struct.pack_into(">I", out, field, target); return bytes(out)
    cwdh1 = patch_link(cwdh1, 0x0C, starts[b"CWDH"][1]+8)
    cmap1 = patch_link(cmap1, 0x10, starts[b"CMAP"][1]+8)
    body = bytes(finf)+tglp_sec+cwdh1+cwdh2+cmap1+cmap2
    blob = struct.pack(">4sHHIHH", b"RFNT", 0xFEFF, 0x0104, 16+len(body), 16, 6)+body
    result = audit(blob, "synthetic-pointer-test")
    assert result["all_pointer_checks_pass"], result
    damaged = bytearray(blob); struct.pack_into(">I", damaged, starts[b"FINF"][0]+0x10, 0)
    assert not audit(bytes(damaged))["all_pointer_checks_pass"]
    print("RFNT_POINTER_AUDIT_SELF_TEST=PASS")

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("font_dir", nargs="?", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test(); return 0
    if args.font_dir is None or args.out is None:
        ap.error("font_dir and --out required unless --self-test")
    rows, errors, skipped = [], [], []
    for p in sorted(x for x in args.font_dir.rglob("*") if x.is_file()):
        rel = p.relative_to(args.font_dir).as_posix()
        try:
            data = p.read_bytes()
            if data[:4] != b"RFNT":
                skipped.append({"path": rel, "reason": "non-RFNT container; pointer audit not applicable"})
                continue
            rows.append(audit(data, rel))
        except (OSError, ValueError, struct.error) as exc:
            errors.append({"path": rel, "error": str(exc)})
    report = {"schema_version": 1, "font_count": len(rows), "error_count": len(errors),
              "pointer_pass_count": sum(x["all_pointer_checks_pass"] for x in rows),
              "pointer_fail_count": sum(not x["all_pointer_checks_pass"] for x in rows),
              "skipped_non_rfnt_count": len(skipped), "skipped_non_rfnt": skipped,
              "fonts": rows, "errors": errors,
              "note": "Metadata only. Font binaries and atlas pixels remain private."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("font_count","error_count","pointer_pass_count","pointer_fail_count","skipped_non_rfnt_count")}))
    return 1 if errors else 0

if __name__ == "__main__":
    raise SystemExit(main())
