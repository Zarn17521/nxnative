#!/usr/bin/env python3
"""Apply a Myanmar-friendly BRLYT geometry update while preserving every BRLAN.

The tool patches only explicitly declared text-pane geometry in the original
System2D.arc inside a private RomFS copy. All nine original BRLAN files remain
byte-identical; their animation target pane names are checked against the
corresponding patched layout before and after the U8/Yaz0/RomFS rebuild.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import romfs
import romfs_image
from skyward_message_window_builder import patch_layout
from skyward_message_window_probe import parse_animation, parse_layout
from skyward_u8_rebuild import U8, YAZ0, pack_u8, parse_u8, unwrap, wrap_literals

ARCHIVE_PATH = "Layout/System2D.arc"
LAYOUTS = {
    "blyt/messageWindow_00.brlyt": (
        "anim/messageWindow_00_in.brlan",
        "anim/messageWindow_00_loop.brlan",
        "anim/messageWindow_00_out.brlan",
        "anim/messageWindow_00_position.brlan",
    ),
    "blyt/messageWindow_01.brlyt": (
        "anim/messageWindow_01_color.brlan",
        "anim/messageWindow_01_in.brlan",
        "anim/messageWindow_01_loop.brlan",
        "anim/messageWindow_01_out.brlan",
        "anim/messageWindow_01_position.brlan",
    ),
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_romfs_file(image_path: Path, relative_path: str) -> bytes:
    with romfs.open(str(image_path) + "/" + relative_path, "rb") as stream:
        return stream.read()


def replace_romfs_file(image_path: Path, key: int, payload: bytes) -> None:
    romfs_image.replace_file(romfs.Image(image_path), key, payload)
    with image_path.open("r+b") as stream:
        header = stream.read(romfs_image.HEAD.size)
        if len(header) != romfs_image.HEAD.size:
            raise ValueError("truncated RomFS header after System2D replacement")
        magic, index_offset, index_size, _ = romfs_image.HEAD.unpack(header)
        if magic != romfs_image.MAGIC:
            raise ValueError("invalid RomFS magic after System2D replacement")
        stream.truncate(index_offset + index_size)
    romfs.Image(image_path)


def validate_animation_links(files: dict[str, bytes]) -> dict:
    result = {}
    for layout_path, animation_paths in LAYOUTS.items():
        if layout_path not in files:
            raise ValueError(f"missing System2D layout: {layout_path}")
        layout = parse_layout(files[layout_path], layout_path)
        pane_names = {pane["name"] for pane in layout["panes"]}
        animation_reports = []
        for animation_path in animation_paths:
            if animation_path not in files:
                raise ValueError(f"missing System2D animation: {animation_path}")
            animation = parse_animation(files[animation_path], animation_path)
            target_names = {
                row["name"] for row in animation.get("pai1", {}).get("animations", [])
            }
            missing = sorted(target_names - pane_names)
            if missing:
                raise ValueError(
                    f"{animation_path} targets panes absent from {layout_path}: {missing}"
                )
            animation_reports.append({
                "path": animation_path,
                "sha256": sha256(files[animation_path]),
                "target_pane_names": sorted(target_names),
                "track_count": animation["track_count"],
                "keyframe_count": animation["keyframe_count"],
                "status": "PASS",
            })
        result[layout_path] = {
            "pane_count": layout["pane_count"],
            "text_pane_count": layout["text_pane_count"],
            "animation_count": len(animation_reports),
            "animations": animation_reports,
        }
    return result


def apply(source_romfs: Path, output_romfs: Path, manifest_path: Path) -> dict:
    source_romfs = source_romfs.resolve()
    output_romfs = output_romfs.resolve()
    if source_romfs == output_romfs:
        raise ValueError("source and output RomFS paths must differ")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    layout_specs = manifest.get("layouts")
    if not isinstance(layout_specs, dict) or set(layout_specs) != set(LAYOUTS):
        raise ValueError(
            "manifest layouts must contain exactly: " + ", ".join(sorted(LAYOUTS))
        )

    source_hash_before = file_sha256(source_romfs)
    source_image = romfs.Image(source_romfs)
    archive_key = source_image.find(ARCHIVE_PATH)
    original_archive = read_romfs_file(source_romfs, ARCHIVE_PATH)
    archive_raw, was_yaz0 = unwrap(original_archive)
    if not archive_raw.startswith(U8):
        raise ValueError("System2D.arc is not a U8 archive after Yaz0 unwrap")
    source_members = parse_u8(archive_raw)
    original_animation_hashes = {}
    for paths in LAYOUTS.values():
        for path in paths:
            if path not in source_members:
                raise ValueError(f"missing original BRLAN member: {path}")
            original_animation_hashes[path] = sha256(source_members[path])

    output_members = dict(source_members)
    layout_reports = []
    with tempfile.TemporaryDirectory(prefix="skyward-message-window-") as temp:
        temp_root = Path(temp)
        for layout_path, spec in layout_specs.items():
            if not isinstance(spec, dict):
                raise ValueError(f"{layout_path}: expected object with panes")
            source_path = temp_root / "source.brlyt"
            output_path = temp_root / "patched.brlyt"
            manifest_file = temp_root / "layout-manifest.json"
            source_path.write_bytes(source_members[layout_path])
            manifest_file.write_text(
                json.dumps({"panes": spec.get("panes")}, ensure_ascii=False),
                encoding="utf-8",
            )
            report = patch_layout(source_path, output_path, manifest_file)
            patched = output_path.read_bytes()
            parsed = parse_layout(patched, layout_path)
            if parsed["text_pane_count"] != parse_layout(
                source_members[layout_path], layout_path
            )["text_pane_count"]:
                raise AssertionError(f"text-pane inventory changed: {layout_path}")
            output_members[layout_path] = patched
            layout_reports.append({
                "path": layout_path,
                "changed_components": report["changed_components"],
                "pane_count_preserved": report["pane_count_preserved"],
                "text_pane_count_preserved": report["text_pane_count_preserved"],
                "byte_length_preserved": report["byte_length_preserved"],
                "source_unchanged": report["source_unchanged"],
                "status": "PASS",
            })

    # Check animation names against the updated layouts before archive packing.
    animation_links = validate_animation_links(output_members)
    for path, expected_hash in original_animation_hashes.items():
        if sha256(output_members[path]) != expected_hash:
            raise AssertionError(f"BRLAN was unexpectedly modified: {path}")

    rebuilt_u8 = pack_u8(output_members)
    if parse_u8(rebuilt_u8) != output_members:
        raise AssertionError("System2D U8 read-back mismatch")
    rebuilt_archive = wrap_literals(rebuilt_u8) if was_yaz0 else rebuilt_u8

    output_romfs.parent.mkdir(parents=True, exist_ok=True)
    part = output_romfs.with_name(output_romfs.stem + ".part" + output_romfs.suffix)
    part.unlink(missing_ok=True)
    shutil.copyfile(source_romfs, part)
    try:
        replace_romfs_file(part, archive_key, rebuilt_archive)
        final_image = romfs.Image(part)
        final_archive = read_romfs_file(part, ARCHIVE_PATH)
        final_raw, final_was_yaz0 = unwrap(final_archive)
        final_members = parse_u8(final_raw)
        if final_was_yaz0 != was_yaz0:
            raise AssertionError("System2D Yaz0 wrapper state changed")
        if final_members != output_members:
            raise AssertionError("System2D member read-back mismatch")
        final_links = validate_animation_links(final_members)
        for path, expected_hash in original_animation_hashes.items():
            if sha256(final_members[path]) != expected_hash:
                raise AssertionError(f"BRLAN byte hash changed after RomFS read-back: {path}")
        if file_sha256(source_romfs) != source_hash_before:
            raise AssertionError("source RomFS changed during Phase 4 apply")
        output_romfs.parent.mkdir(parents=True, exist_ok=True)
        part.replace(output_romfs)
    except Exception:
        part.unlink(missing_ok=True)
        raise

    return {
        "schema_version": 1,
        "status": "PASS",
        "source_romfs_bytes": source_romfs.stat().st_size,
        "output_romfs_bytes": output_romfs.stat().st_size,
        "source_romfs_sha256": source_hash_before,
        "output_romfs_sha256": file_sha256(output_romfs),
        "romfs_entry_count": final_image.count,
        "system2d_archive_yaz0_wrapped": was_yaz0,
        "manifest_sha256": sha256(manifest_path.read_bytes()),
        "source_system2d_archive_sha256": sha256(original_archive),
        "output_system2d_archive_sha256": sha256(rebuilt_archive),
        "layout_count_patched": len(layout_reports),
        "layouts": layout_reports,
        "brlan_count_preserved": len(original_animation_hashes),
        "brlan_all_byte_identical": True,
        "animation_links": final_links,
        "custom_layout_geometry_only": True,
        "source_romfs_unchanged": True,
        "runtime_rendering_verified": False,
        "runtime_test_required": True,
        "note": "BRLYT text-pane geometry is patched. Original BRLAN tracks/keyframes are preserved and linked to existing panes; in-game rendering and animation playback still require device testing.",
    }


def _synthetic_layout(name: str) -> bytes:
    pane = bytearray(0x54)
    pane[:4] = b"txt1"
    struct.pack_into(">I", pane, 4, len(pane))
    pane[12:36] = name.encode("ascii").ljust(24, b"\0")
    struct.pack_into(">8f", pane, 36, 0, 0, 0, 0, 0, 0, 1, 1)
    struct.pack_into(">ff", pane, 68, 300, 90)
    struct.pack_into(">HH", pane, 0x50, 0, 0)
    data = bytearray(0x10)
    data[:4] = b"RLYT"
    data[4:8] = b"\xfe\xff\x00\x0a"
    data.extend(pane)
    struct.pack_into(">IHH", data, 8, len(data), 0x10, 1)
    return bytes(data)


def _synthetic_animation(name: str) -> bytes:
    pai = bytearray(0x14)
    pai[:4] = b"pai1"
    struct.pack_into(">HBBHHI", pai, 8, 60, 0, 0, 0, 1, 0x14)
    anim_base = 0x18
    anim = bytearray(0x1C)
    anim[:20] = name.encode("ascii").ljust(20, b"\0")
    anim[20] = 1
    struct.pack_into(">I", anim, 0x18, 0x1C)
    tag = bytearray(12)
    tag[:4] = b"RLPA"
    tag[4] = 1
    struct.pack_into(">I", tag, 8, 0x0C)
    track = bytearray(36)
    track[0:4] = bytes([0, 0, 2, 0])
    struct.pack_into(">HHI", track, 4, 2, 0, 12)
    struct.pack_into(">fff", track, 12, 0.0, 1.0, 0.0)
    struct.pack_into(">fff", track, 24, 30.0, 5.0, 0.0)
    pai.extend(struct.pack(">I", anim_base))
    pai.extend(anim)
    pai.extend(tag)
    pai.extend(track)
    struct.pack_into(">I", pai, 4, len(pai))
    rlan = bytearray(0x10)
    rlan[:4] = b"RLAN"
    rlan[4:8] = b"\xfe\xff\x00\x0a"
    rlan.extend(pai)
    struct.pack_into(">IHH", rlan, 8, len(rlan), 0x10, 1)
    return bytes(rlan)


def self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="skyward-message-window-apply-test-") as temp:
        root = Path(temp)
        tree = root / "tree"
        (tree / "Layout").mkdir(parents=True)
        members = {
            "blyt/messageWindow_00.brlyt": _synthetic_layout("T_message_00"),
            "blyt/messageWindow_01.brlyt": _synthetic_layout("T_message_00"),
        }
        for paths in LAYOUTS.values():
            for path in paths:
                members[path] = _synthetic_animation("T_message_00")
        (tree / "Layout" / "System2D.arc").write_bytes(
            wrap_literals(pack_u8(members))
        )
        source = root / "source.img"
        output = root / "output.img"
        romfs_image.pack(tree, source)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({
            "layouts": {
                "blyt/messageWindow_00.brlyt": {
                    "panes": {"T_message_00": {"size_xy": {"width": 430, "height": 120}}}
                },
                "blyt/messageWindow_01.brlyt": {
                    "panes": {"T_message_00": {"size_xy": {"width": 440, "height": 120}}}
                },
            }
        }), encoding="utf-8")
        before = source.read_bytes()
        report = apply(source, output, manifest)
        assert source.read_bytes() == before
        assert report["status"] == "PASS"
        assert report["brlan_count_preserved"] == 9
        assert report["brlan_all_byte_identical"] is True
        image = romfs.Image(output)
        archive_raw, wrapped = unwrap(read_romfs_file(output, ARCHIVE_PATH))
        assert wrapped
        files = parse_u8(archive_raw)
        for layout_path, expected_width in (
            ("blyt/messageWindow_00.brlyt", 430.0),
            ("blyt/messageWindow_01.brlyt", 440.0),
        ):
            layout = parse_layout(files[layout_path], layout_path)
            assert layout["text_panes"][0]["size_xy"]["width"] == expected_width
        for paths in LAYOUTS.values():
            for path in paths:
                assert files[path] == members[path]
        assert image.count == romfs.Image(source).count
    print("SKYWARD_MESSAGE_WINDOW_PHASE4_APPLY_SELF_TEST=PASS")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-romfs", type=Path)
    ap.add_argument("--output-romfs", type=Path)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not all((args.source_romfs, args.output_romfs, args.manifest, args.report)):
        ap.error("--source-romfs, --output-romfs, --manifest and --report are required")
    report = apply(args.source_romfs, args.output_romfs, args.manifest)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
