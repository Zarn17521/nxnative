#!/usr/bin/env python3
"""Reconstruct patched BOTW NSO files from the three Mach-O sections emitted by gen_embed.py."""
import os, re, subprocess, sys, zipfile, tempfile
from pathlib import Path

ipa, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    with zipfile.ZipFile(ipa) as z:
        apps = sorted({n.split("/", 2)[1] for n in z.namelist()
                       if n.startswith("Payload/") and n.count("/") >= 2})
        if len(apps) != 1:
            raise SystemExit(f"expected one app, found {apps}")
        app = "Payload/" + apps[0]
        exe_name = None
        info = __import__("plistlib").loads(z.read(app + "/Info.plist"))
        exe_name = info["CFBundleExecutable"]
        exe = root / exe_name
        exe.write_bytes(z.read(app + "/" + exe_name))
        modules = {}
        for n in ("main", "subsdk0", "sdk"):
            fix = z.read(app + f"/dm/{n}.fixups.tsv").decode()
            hdr = {}
            for line in fix.splitlines():
                if line.startswith("# "):
                    k, _, v = line[2:].partition("\t")
                    if not v:
                        k, _, v = line[2:].partition(" ")
                    try: hdr[k] = int(v, 16)
                    except ValueError: pass
            modules[n] = hdr
        listing = subprocess.check_output(["xcrun", "otool", "-l", str(exe)], text=True)
        blocks = re.split(r"(?=\n\s*Section\s)", listing)
        sections = {}
        for b in blocks:
            sm = re.search(r"sectname\s+(\S+)", b)
            gm = re.search(r"segname\s+(\S+)", b)
            zm = re.search(r"size\s+(0x[0-9a-fA-F]+)", b)
            om = re.search(r"offset\s+(\d+)", b)
            if sm and gm and zm and om:
                sections[(gm.group(1), sm.group(1))] = (int(om.group(1)), int(zm.group(1), 16))
        with exe.open("rb") as f:
            for n, h in modules.items():
                names = [("__TEXT", f"__dm{n}x0"), (f"__DM{n}W", "__img"), ("__TEXT", f"__dm{n}x1")]
                parts = []
                for key in names:
                    if key not in sections:
                        raise SystemExit(f"{n}: missing Mach-O section {key}")
                    off, size = sections[key]
                    if size % 0x4000:
                        raise SystemExit(f"{n}: section {key} size {size:#x} is not 16K aligned")
                    f.seek(off); data = f.read(size)
                    if len(data) != size: raise SystemExit(f"{n}: short read for {key}")
                    parts.append(data)
                text_end = h["TEXT_END"]
                patch_off = h["PATCH_OFF"]
                if patch_off <= 0:
                    raise SystemExit(f"{n}: non-positive PATCH_OFF requires special FAR/TWO reconstruction; refusing")
                expected_x0 = (text_end + 0x3fff) & ~0x3fff
                if len(parts[0]) != expected_x0:
                    raise SystemExit(f"{n}: x0 size {len(parts[0]):#x} != rounded TEXT_END {expected_x0:#x}")
                if len(parts[0]) + len(parts[1]) != patch_off:
                    raise SystemExit(f"{n}: x0+W {len(parts[0])+len(parts[1]):#x} != PATCH_OFF {patch_off:#x}")
                target = out / f"{n}.patched.bin"
                target.write_bytes(b"".join(parts))
                if target.stat().st_size != sum(map(len, parts)):
                    raise SystemExit(f"{n}: reconstructed file size mismatch")
                (out / f"{n}.fixups.tsv").write_text(fixups_text := z.read(app + f"/dm/{n}.fixups.tsv").decode())
                for suffix in ("cuts", "gates", "obs"):
                    p = app + f"/dm/{n}.{suffix}.tsv"
                    (out / f"{n}.{suffix}.tsv").write_bytes(z.read(p))
                print(f"{n}: reconstructed {target.stat().st_size} bytes; x0={len(parts[0])} W={len(parts[1])} x1={len(parts[2])}")
print("PASS: three patched module files reconstructed from embedded Mach-O sections")
