#!/usr/bin/env python3
"""Apply PUA-encoded Myanmar MSBT translations to a private RomFS image copy.

This is a build-stage tool. It rewrites only matching MSBT payloads inside U8 /
Yaz0 archives and updates an output RomFS image. Source images are never
modified. No game binaries or localized RomFS images are uploaded by CI.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import struct
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import romfs
import romfs_image
from skyward_myanmar_rebuild_msbt import rebuild as rebuild_msbt
from skyward_u8_rebuild import U8, YAZ0, unwrap, parse_u8, pack_u8, wrap_literals

MSBT_MAGIC = b"MsgStdBn"
RFNT_MAGIC = b"RFNT"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"{path}:{line_no}: expected JSON object")
                rows.append(row)
    return rows


def group_translations(path: Path | None) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    seen = set()
    if path is None:
        return grouped
    for row in read_jsonl(path):
        source_file = row.get("source_file")
        index = row.get("string_index")
        if not isinstance(source_file, str) or not source_file:
            raise ValueError("translation row has no source_file")
        if not isinstance(index, int) or index < 0:
            raise ValueError(f"invalid string_index for {source_file}")
        key = (source_file, index)
        if key in seen:
            raise ValueError(f"duplicate translation row: {key}")
        seen.add(key)
        grouped.setdefault(source_file, []).append(row)
    return grouped


def rewrite_archive(blob: bytes, archive_path: str,
                    translations: dict[str, list[dict]],
                    matched: set[str], depth: int = 0,
                    msbt_rewriter=rebuild_msbt,
                    font_replacements: dict[str, bytes] | None = None,
                    matched_fonts: set[str] | None = None) -> tuple[bytes, bool]:
    if depth > 12:
        raise ValueError(f"nested archive depth exceeded at {archive_path}")
    raw, was_yaz0 = unwrap(blob)
    if not raw.startswith(U8):
        return blob, False
    files = parse_u8(raw)
    changed = False
    font_replacements = font_replacements or {}
    matched_fonts = matched_fonts if matched_fonts is not None else set()
    for member_path, payload in list(files.items()):
        source_file = f"{archive_path}::{member_path}"
        if payload.startswith(RFNT_MAGIC) and source_file in font_replacements:
            if source_file in matched_fonts:
                raise ValueError(f"font replacement matched more than once: {source_file}")
            files[member_path] = font_replacements[source_file]
            matched_fonts.add(source_file)
            changed = True
            continue
        if payload.startswith(MSBT_MAGIC) and source_file in translations:
            if source_file in matched:
                raise ValueError(f"translated MSBT matched more than once: {source_file}")
            rebuilt, _, _ = msbt_rewriter(payload, source_file, translations[source_file])
            files[member_path] = rebuilt
            matched.add(source_file)
            changed = True
            continue
        if payload.startswith(U8) or payload.startswith(YAZ0):
            nested, nested_changed = rewrite_archive(
                payload, source_file, translations, matched, depth + 1, msbt_rewriter,
                font_replacements, matched_fonts
            )
            if nested_changed:
                files[member_path] = nested
                changed = True

    # Diagnostic aliases may intentionally add a missing RFNT member to an
    # existing archive. Only replacements scoped to this exact archive are
    # eligible; existing members were handled above and cannot be overwritten.
    archive_prefix = archive_path + "::"
    for source_file, replacement in font_replacements.items():
        if not source_file.startswith(archive_prefix):
            continue
        alias_member = source_file[len(archive_prefix):]
        # A remaining "::" means this replacement belongs to a deeper nested
        # archive and must be inserted only by that recursive invocation.
        if "::" in alias_member:
            continue
        if alias_member in files:
            continue
        if not alias_member or alias_member.startswith("/") or ".." in Path(alias_member).parts:
            raise ValueError(f"unsafe archive-local RFNT alias path: {source_file}")
        if source_file in matched_fonts:
            raise ValueError(f"font replacement matched more than once: {source_file}")
        if not replacement.startswith(RFNT_MAGIC):
            raise ValueError(f"archive-local alias is not RFNT: {source_file}")
        files[alias_member] = replacement
        matched_fonts.add(source_file)
        changed = True

    if not changed:
        return blob, False
    packed = pack_u8(files)
    if parse_u8(packed) != files:
        raise AssertionError(f"U8 read-back mismatch after rebuilding {archive_path}")
    return (wrap_literals(packed) if was_yaz0 else packed), True


def replace_romfs_file(image_path: Path, key: int, payload: bytes) -> None:
    """Replace one entry and truncate stale tail bytes left by a shorter payload."""
    romfs_image.replace_file(romfs.Image(image_path), key, payload)
    with image_path.open("r+b") as stream:
        header = stream.read(romfs_image.HEAD.size)
        if len(header) != romfs_image.HEAD.size:
            raise ValueError("truncated RomFS image header after replacement")
        magic, index_offset, index_size, _ = romfs_image.HEAD.unpack(header)
        if magic != romfs_image.MAGIC:
            raise ValueError("invalid RomFS magic after replacement")
        stream.truncate(index_offset + index_size)
    romfs.Image(image_path)


def walk_romfs(image: romfs.Image):
    def visit(prefix: str, parent: int):
        for name, child in image.children(parent):
            rel = f"{prefix}/{name}" if prefix else name
            entry = image.entry(child)
            if not entry[4]:
                yield from visit(rel, child)
            else:
                yield rel, child, entry
    yield from visit("", 0)


def read_font_replacements(path: Path | None) -> dict[str, bytes]:
    if path is None:
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    rows = document.get("fonts") if isinstance(document, dict) else None
    if not isinstance(rows, list):
        raise ValueError("font replacement manifest must contain a fonts array")
    replacements = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("font replacement row must be an object")
        source_file, replacement_path = row.get("source_file"), row.get("replacement_path")
        if not isinstance(source_file, str) or not source_file:
            raise ValueError("font replacement row has no source_file")
        if source_file in replacements:
            raise ValueError(f"duplicate font replacement source_file: {source_file}")
        if not isinstance(replacement_path, str) or not replacement_path:
            raise ValueError(f"font replacement row has no replacement_path: {source_file}")
        payload = Path(replacement_path).read_bytes()
        if not payload.startswith(RFNT_MAGIC):
            raise ValueError(f"replacement is not RFNT: {source_file}")
        replacements[source_file] = payload
    return replacements


def apply(source_image: Path, output_image: Path, translations_path: Path,
          font_replacements_path: Path | None = None) -> dict:
    source_image = source_image.resolve()
    output_image = output_image.resolve()
    if source_image == output_image:
        raise ValueError("source and output RomFS paths must differ")
    translations = group_translations(translations_path)
    font_replacements = read_font_replacements(font_replacements_path)
    font_archive_roots = {source_file.split("::", 1)[0]
                          for source_file in font_replacements if "::" in source_file}
    if not translations and not font_replacements:
        raise ValueError("no translations or font replacements supplied")
    output_image.parent.mkdir(parents=True, exist_ok=True)
    part = output_image.with_name(output_image.name + ".part")
    part.unlink(missing_ok=True)
    shutil.copyfile(source_image, part)

    matched: set[str] = set()
    matched_fonts: set[str] = set()
    changed_archives = []
    changed_direct = []
    changed_direct_fonts = []
    try:
        source = romfs.Image(source_image)
        candidates = [(path, key, entry) for path, key, entry in walk_romfs(source)
                      if (path.startswith("US/Object/en_US/")
                          and (path.lower().endswith(".arc") or path.lower().endswith(".msbt")))
                      or path in font_replacements
                      or path in font_archive_roots]
        for path, key, entry in candidates:
            if path.lower().endswith(".brfnt") or path.lower().endswith(".rfnt"):
                if path in font_replacements:
                    if path in matched_fonts:
                        raise ValueError(f"direct RFNT matched more than once: {path}")
                    with romfs.open(str(source_image) + "/" + path, "rb") as stream:
                        original = stream.read(4)
                    if original != RFNT_MAGIC:
                        raise ValueError(f"direct font source is not RFNT: {path}")
                    replace_romfs_file(part, key, font_replacements[path])
                    matched_fonts.add(path)
                    changed_direct_fonts.append(path)
                continue

            if path.lower().endswith(".msbt"):
                with romfs.open(str(source_image) + "/" + path, "rb") as stream:
                    payload = stream.read()
                if payload.startswith(MSBT_MAGIC) and path in translations:
                    if path in matched:
                        raise ValueError(f"direct MSBT matched more than once: {path}")
                    rebuilt, _, _ = rebuild_msbt(payload, path, translations[path])
                    replace_romfs_file(part, key, rebuilt)
                    matched.add(path)
                    changed_direct.append(path)
                continue

            with romfs.open(str(source_image) + "/" + path, "rb") as stream:
                payload = stream.read()
            if not (payload.startswith(U8) or payload.startswith(YAZ0)):
                continue
            rebuilt, changed = rewrite_archive(
                payload, path, translations, matched,
                font_replacements=font_replacements,
                matched_fonts=matched_fonts,
            )
            if changed:
                replace_romfs_file(part, key, rebuilt)
                changed_archives.append(path)

        missing = sorted(set(translations) - matched)
        missing_fonts = sorted(set(font_replacements) - matched_fonts)
        if missing:
            raise ValueError(
                "translated source_file paths not found exactly in RomFS: "
                + json.dumps(missing[:30], ensure_ascii=False)
            )
        if missing_fonts:
            raise ValueError(
                "font replacement source_file paths not found exactly in RomFS: "
                + json.dumps(missing_fonts[:30], ensure_ascii=False)
            )
        if not matched and not matched_fonts:
            raise ValueError("no translated MSBT or RFNT payloads were rebuilt")
        # Verify the output image index and that every replaced outer archive is readable.
        final_image = romfs.Image(part)
        for path in changed_archives + changed_direct + changed_direct_fonts:
            final_image.find(path)
        os.replace(part, output_image)
    except Exception:
        part.unlink(missing_ok=True)
        raise

    return {
        "schema_version": 1,
        "status": "PASS",
        "source_romfs_bytes": source_image.stat().st_size,
        "output_romfs_bytes": output_image.stat().st_size,
        "translated_msbt_count": len(matched),
        "replaced_rfnt_count": len(matched_fonts),
        "changed_outer_archive_count": len(changed_archives),
        "changed_direct_msbt_count": len(changed_direct),
        "changed_direct_rfnt_count": len(changed_direct_fonts),
        "private_output_only": True,
        "note": "Metadata only. Localized RomFS image and game assets remain private on the runner.",
    }


def self_test() -> None:
    # Nested U8/Yaz0 rewrite using synthetic members only.
    inner = pack_u8({"msg.msbt": b"MsgStdBn-original", "font.brfnt": b"RFNT-original"})
    outer = pack_u8({"nested.arc": wrap_literals(inner), "keep.bin": b"unchanged"})
    translations = {"root.arc::nested.arc::msg.msbt": []}
    font_replacements = {
        "root.arc::nested.arc::font.brfnt": b"RFNT-localized",
        "root.arc::nested.arc::diagnostic/alias.brfnt": b"RFNT-alias-localized",
    }
    matched: set[str] = set()
    matched_fonts: set[str] = set()
    def fake_msbt(data, source_file, rows):
        assert data.startswith(MSBT_MAGIC)
        return b"MsgStdBn-localized", 1, 1
    rewritten, changed = rewrite_archive(
        outer, "root.arc", translations, matched, msbt_rewriter=fake_msbt,
        font_replacements=font_replacements, matched_fonts=matched_fonts
    )
    assert changed and matched == set(translations)
    assert matched_fonts == set(font_replacements)
    rewritten_files = parse_u8(rewritten)
    assert rewritten_files["keep.bin"] == b"unchanged"
    nested, was_yaz0 = unwrap(rewritten_files["nested.arc"])
    assert was_yaz0
    nested_files = parse_u8(nested)
    assert nested_files["msg.msbt"] == b"MsgStdBn-localized"
    assert nested_files["font.brfnt"] == b"RFNT-localized"
    assert nested_files["diagnostic/alias.brfnt"] == b"RFNT-alias-localized"

    # RomFS replacement must remain valid when the replacement is smaller than its index.
    with tempfile.TemporaryDirectory(prefix="skyward-romfs-selftest-") as temp:
        root = Path(temp) / "source"
        root.mkdir()
        (root / "small.arc").write_bytes(b"this is a larger synthetic archive payload")
        image_path = Path(temp) / "RomFS.img"
        romfs_image.pack(root, image_path)
        image = romfs.Image(image_path)
        key = image.find("small.arc")
        replace_romfs_file(image_path, key, b"tiny")
        final_image = romfs.Image(image_path)
        with romfs.open(str(image_path) + "/small.arc", "rb") as stream:
            assert stream.read() == b"tiny"
        assert final_image.entry(key)[1] == 4
    print("SKYWARD_MYANMAR_ROMFS_APPLY_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--source-romfs", type=Path)
    ap.add_argument("--output-romfs", type=Path)
    ap.add_argument("--translations", type=Path)
    ap.add_argument("--font-replacements", type=Path,
                    help="Private JSON manifest with source_file and replacement_path entries")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.source_romfs, args.output_romfs, args.report)) or not (args.translations or args.font_replacements):
        ap.error("--source-romfs, --output-romfs, --report and at least one of --translations/--font-replacements are required")
    report = apply(args.source_romfs, args.output_romfs, args.translations,
                   args.font_replacements)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "note"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
