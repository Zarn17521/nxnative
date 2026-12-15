#!/usr/bin/env python3
"""Inventory likely Skyward Sword HD text/font assets without extracting or modifying game data.

Usage:
  python3 dm/tools/skyward_myanmar_scan.py /path/to/RomFS --out report.json

The report contains relative paths, sizes, extensions and recognized magic bytes only.
It deliberately does not copy or publish copyrighted game assets or message contents.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MAGIC = {
    b"MsgStdBn": "MSBT message table",
    b"MsgFlwBn": "MSBF message flow",
    b"SARC": "SARC archive",
    b"Yaz0": "Yaz0 compressed stream",
    b"BY": "BYML-like data",
    b"FLYT": "Nintendo layout",
    b"FLIM": "Nintendo image",
    b"FFNT": "Nintendo binary font",
    b"RFNT": "Nintendo binary font (alternate signature)",
    b"RFNA": "Nintendo archive bitmap font (BRFNA)",
    b"FRES": "Nintendo resource container",
    b"BFNT": "Nintendo font (possible wrapper)",
    b"CFNT": "Nintendo character font",
    b"CTPK": "Nintendo texture package",
    b"BCWAV": "Nintendo audio",
    b"FWAV": "Nintendo audio",
}
TEXT_EXTS = {".msbt", ".msbf", ".bmg", ".bfmsg", ".msg", ".txt", ".xml", ".json", ".csv"}
FONT_EXTS = {".brfnt", ".bffnt", ".bcfnt", ".bfnt", ".ttf", ".otf", ".fnt"}
ARCHIVE_EXTS = {".pack", ".arc", ".sarc", ".szs", ".szp", ".bin", ".dat", ".bfres"}

def inspect(path: Path, root: Path) -> dict:
    try:
        with path.open("rb") as f:
            head = f.read(32)
        st = path.stat()
    except OSError as exc:
        return {"path": path.relative_to(root).as_posix(), "error": str(exc)}
    ext = path.suffix.lower()
    magic_name = None
    for magic, label in MAGIC.items():
        if head.startswith(magic):
            magic_name = label
            break
    if ext in FONT_EXTS or (magic_name and "font" in magic_name.lower()):
        kind = "font_candidate"
    elif ext in TEXT_EXTS or magic_name in {"MSBT message table", "MSBF message flow"}:
        kind = "text_candidate"
    elif ext in ARCHIVE_EXTS or magic_name in {"SARC archive", "Yaz0 compressed stream"}:
        kind = "archive_candidate"
    else:
        kind = "other"
    return {
        "path": path.relative_to(root).as_posix(),
        "size": st.st_size,
        "extension": ext,
        "kind": kind,
        "magic": magic_name,
        "header_hex": head[:16].hex(),
    }

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("romfs", type=Path, help="RomFS directory (already extracted)")
    ap.add_argument("--out", type=Path, default=Path("skyward-myanmar-scan.json"))
    args = ap.parse_args()
    root = args.romfs.expanduser().resolve()
    if not root.is_dir():
        ap.error(f"RomFS directory does not exist: {root}")
    rows = [inspect(p, root) for p in sorted(root.rglob("*")) if p.is_file()]
    counts = {
        key: sum(1 for row in rows if row.get("kind") == key)
        for key in ("text_candidate", "font_candidate", "archive_candidate", "other")
    }
    report = {
        "schema_version": 1,
        "game": "The Legend of Zelda: Skyward Sword HD",
        "title_id": "01002DA013484000",
        "note": "Metadata inventory only; no game asset contents are included.",
        "file_count": len(rows),
        "counts": counts,
        "files": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(args.out), "file_count": len(rows), "counts": counts}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
