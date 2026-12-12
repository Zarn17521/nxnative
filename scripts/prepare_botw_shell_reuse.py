#!/usr/bin/env python3
"""Prepare a no-ROMFS BOTW rebuild from the existing slim IPA and reconstructed modules."""
import hashlib
import json
import plistlib
import re
import shlex
import shutil
import sys
import zipfile
from pathlib import Path

TITLE = "01007EF00011E000"
PACKAGE = "v1114112"
PROFILE_TABLES = {
    "shader_map.tsv", "c1_full.tsv", "cb_extent.tsv", "bc3_keep_rgba8.tsv",
    "shader_pairs.tsv", "pso_pairs.tsv", "pso_manifest.tsv", "pso_manifest.tsv.gz",
    "gl_capture.tsv",
}


def fail(message):
    raise SystemExit(f"FAIL: {message}")


def app_root(names):
    apps = sorted({"/".join(n.split("/")[:2]) for n in names
                   if n.startswith("Payload/") and len(n.split("/")) >= 3
                   and n.split("/")[1].endswith(".app")})
    if len(apps) != 1:
        fail(f"expected exactly one Payload .app, found {apps}")
    return apps[0]


def main():
    if len(sys.argv) != 5:
        fail("usage: prepare_botw_shell_reuse.py SHELL.ipa MODULES.zip REPO_ROOT WORK_ROOT")
    ipa, module_zip, repo, work = map(Path, sys.argv[1:])
    repo, work = repo.resolve(), work.resolve()
    if not ipa.is_file() or not module_zip.is_file():
        fail("input IPA or reconstructed-module artifact is missing")

    profile_source = repo / "dm/games" / TITLE
    if not (profile_source / "game.tsv").is_file():
        fail(f"BOTW profile is missing: {profile_source}")
    profile_root = work / "profile"
    profile = profile_root / TITLE
    if profile.exists():
        shutil.rmtree(profile)
    shutil.copytree(profile_source, profile)

    patched = work / "patched"
    if patched.exists():
        shutil.rmtree(patched)
    patched.mkdir(parents=True)
    with zipfile.ZipFile(module_zip) as z:
        for name in ("main", "subsdk0", "sdk"):
            for suffix in ("patched.bin", "fixups.tsv", "cuts.tsv", "gates.tsv", "obs.tsv"):
                member = f"{name}.{suffix}"
                try:
                    data = z.read(member)
                except KeyError:
                    fail(f"reconstructed artifact is missing {member}")
                (patched / member).write_bytes(data)
            if (patched / f"{name}.patched.bin").stat().st_size == 0:
                fail(f"{name}.patched.bin is empty")
        sums = z.read("SHA256SUMS").decode("ascii").splitlines()
        for row in sums:
            digest, filename = row.split(None, 1)
            if hashlib.sha256((patched / filename.strip()).read_bytes()).hexdigest() != digest:
                fail(f"SHA-256 mismatch for {filename.strip()}")

    work_data = work / "data"
    version_dir = work_data / PACKAGE
    romfs_stub = version_dir / "RomFS"
    control_out = work_data / "v0" / "control.nacp"
    control_out.parent.mkdir(parents=True, exist_ok=True)
    version_dir.mkdir(parents=True, exist_ok=True)

    chain_header = repo / "dm/gfx/nvn/dmsh_chain.h"
    match = re.search(r'^#define DMSH_CHAIN "([^"]+)"', chain_header.read_text(), re.M)
    if not match:
        fail("cannot read DMSH_CHAIN from dm/gfx/nvn/dmsh_chain.h")
    chain = match.group(1)

    with zipfile.ZipFile(ipa) as z:
        names = z.namelist()
        app = app_root(names)
        plist = plistlib.loads(z.read(app + "/Info.plist"))
        bundle = plist.get("CFBundleIdentifier", "")
        allowed = {f"org.nxnative.{TITLE.lower()}", f"org.nxnative.{TITLE.lower()}.app"}
        if bundle not in allowed:
            fail(f"unexpected source IPA bundle ID: {bundle}")
        plist_title = plist.get("DMTitleID")
        if plist_title and str(plist_title).upper() != TITLE:
            fail(f"source IPA title ID mismatch: {plist_title}")
        version = plist.get("CFBundleShortVersionString", "")
        display_name = plist.get("CFBundleDisplayName", "The Legend of Zelda: Breath of the Wild")
        language = plist.get("DMLanguage", "en-US")
        identity_path = app + "/romfs.id"
        try:
            identity = z.read(identity_path).decode("utf-8").strip()
        except KeyError:
            fail("source IPA has no romfs.id; cannot preserve the existing phone ROMFS identity")
        m = re.fullmatch(r"DMROMFSID1 title=(\S+) version=(\S+) build=(\S+) size=(\d+) index=([0-9a-fA-F]{16})", identity)
        if not m:
            fail("source IPA romfs.id is invalid")
        ident_title, ident_version, ident_build, ident_size, ident_index = m.groups()
        if (ident_title.upper(), ident_version, ident_build) != (TITLE, version, PACKAGE):
            fail(f"ROMFS identity does not match expected BOTW build: {identity}")

        control_member = next((p for p in (app + "/dm/control.nacp", app + "/control.nacp")
                               if p in names), None)
        if not control_member:
            fail("source IPA does not contain dm/control.nacp")
        control = z.read(control_member)
        if not control:
            fail("source control.nacp is empty")
        control_out.write_bytes(control)
        (version_dir / "control.nacp").write_bytes(control)

        # The current branch's shader-chain stamp is checked by build_ipa.sh before linking.
        msl_members = [n for n in names if n.startswith(app + "/msl/")]
        if not msl_members:
            fail("source IPA has no bundled iOS shader libraries")
        msl_root = work / "build/ios/dmsh_b"
        msl_root.mkdir(parents=True, exist_ok=True)
        for member in msl_members:
            rel = member[len(app + "/msl/"):]
            if not rel or member.endswith("/"):
                continue
            target = msl_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(member))
        expected_shader = msl_root / f"b-{chain}.img"
        expected_folder = msl_root / f"b-{chain}"
        if not expected_shader.is_file() and not expected_folder.is_dir():
            found = sorted(p.name for p in msl_root.iterdir())
            fail(f"source IPA shader chain does not match current source chain b-{chain}; found {found}")

        # Reuse generated profile tables that are intentionally not committed to the repository.
        for filename in PROFILE_TABLES:
            member = app + "/dm/" + filename
            if member in names:
                (profile / filename).write_bytes(z.read(member))
        if not (profile / "shader_map.tsv").is_file():
            fail("source IPA has no dm/shader_map.tsv for the BOTW profile")
        if not (profile / "c1_full.tsv").is_file():
            fail("source IPA has no dm/c1_full.tsv; cannot validate the reused shader library stamp")

    marker = None
    for line in (profile / "game.tsv").read_text(encoding="utf-8").splitlines():
        if line.startswith("romfs_marker\t"):
            marker = line.split("\t", 1)[1].strip()
            break
    if not marker:
        fail("BOTW profile has no romfs_marker")
    marker_file = romfs_stub / marker
    marker_file.parent.mkdir(parents=True, exist_ok=True)
    marker_file.touch()
    (work / "romfs.id").write_text(identity + "\n", encoding="utf-8")

    env = {
        "GAME": TITLE,
        "W": str(work),
        "PATCHED": str(patched),
        "ROMFS": str(romfs_stub),
        "MSL_IOS": str(msl_root),
        "AOC": "",
        "DM_GAMES_DIR": str(profile_root),
        "DM_GAMES_FIRST": "1",
        "DM_ROMFS_ID_FILE": str(work / "romfs.id"),
        "DM_DISPLAY_NAME": display_name,
        "DM_APP_VERSION": version,
        "DM_LANG": language,
        "DM_BUNDLE_ID": f"org.nxnative.{TITLE.lower()}.app",
        "DM_ZN_LAUNCHER_GROUP": "group.com.zarn17521.znuniversallauncher",
        "DM_COPY_ROMFS": "NO",
        "DM_PSO_GPUS": "none",
        "DM_SHOW_FPS": "1",
    }
    (work / "build.env").write_text(
        "".join(f"export {key}={shlex.quote(value)}\n" for key, value in env.items()),
        encoding="utf-8",
    )
    print(json.dumps({
        "source_bundle_id": bundle,
        "new_bundle_id": env["DM_BUNDLE_ID"],
        "title": TITLE,
        "version": version,
        "package": PACKAGE,
        "romfs_identity": identity,
        "romfs_size": int(ident_size),
        "romfs_index": ident_index,
        "shader_chain": chain,
        "modules": {n: (patched / f"{n}.patched.bin").stat().st_size for n in ("main", "subsdk0", "sdk")},
        "work": str(work),
        "profile": str(profile),
        "env_file": str(work / "build.env"),
    }, indent=2))


if __name__ == "__main__":
    main()
