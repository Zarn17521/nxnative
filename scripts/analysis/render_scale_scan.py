#!/usr/bin/env python3
"""Find candidate code for a render scale stub in a game's main (text report only, no game bytes are written).

Usage: render_scale_scan.py <ExeFS/main> <report.txt> [--dump N] [--insns M]

What it reports:
  1. the module's build ID, segment sizes and function count (eh_frame)
  2. defined dynamic symbols and read-only strings whose names hint at resolution / views / render targets
  3. callers of SDK imports that decide or report the output size (nn::oe::GetOperationMode, GetPerformanceMode,
     nn::vi::SetLayerCrop, GetDefaultDisplayResolution, ...): the game picks its 3D size near them
  4. functions that build both halves of a resolution pair as integer or float immediates
     (1280x720, 1920x1080, 1600x900, 960x540, 640x360, ...), ranked
  5. a short disassembly of the strongest candidates (bl targets named), for writing the stub by hand

The disassembly listing is a few hundred instructions per function: enough to place a patch, not a copy of the game.
"""
import argparse, bisect, collections, os, re, struct, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'dm', 'tools'))
import nso, nso_code  # noqa: E402

PAIRS = [(1280, 720), (1920, 1080), (1600, 900), (1440, 810), (960, 540), (640, 360), (1280, 1080), (1920, 1088), (1280, 736)]
DIMS = sorted({v for p in PAIRS for v in p})
F32 = {struct.unpack('<I', struct.pack('<f', float(v)))[0]: v for v in DIMS}
HINT = re.compile(r'resol|viewport|scissor|render.?target|rendertarget|frame.?buffer|screen.?size|screensize|drs\b|dynamic.?res|'
                  r'reduce|scale|handheld|docked|opmode|operation.?mode|performance.?mode|gbuffer|g_buffer|offscreen|backbuffer|'
                  r'1280|1920|720p|1080p|setsize|texturebuilder', re.I)
SDK_ANCHORS = ('GetOperationMode', 'GetPerformanceMode', 'SetLayerCrop', 'GetDefaultDisplayResolution', 'GetDisplayResolution',
               'SetLayerSize', 'SetLayerScalingMode', 'nvnBootstrapLoader', 'GetCurrentFocusState')


def sext(v, bits): return v - (1 << bits) if v & (1 << (bits - 1)) else v


def dyn_table(img):
    m = struct.unpack_from('<I', img, 4)[0]; dyn = m + struct.unpack_from('<i', img, m + 4)[0]
    t, o = {}, dyn
    while o + 16 <= len(img):
        tag, v = struct.unpack_from('<qQ', img, o); o += 16
        if tag == 0: break
        t.setdefault(tag, v)
    return t


def symbols(img, t):
    if 5 not in t or 6 not in t: return {}, {}, {}
    SYM, STR = t[6], t[5]
    def cstr(off):
        e = img.index(b'\0', off); return img[off:e].decode('utf-8', 'replace')
    nsym = (STR - SYM) // 24
    defs, names = {}, {}
    for i in range(1, nsym):
        nm, info, oth, shn, val, sz = struct.unpack_from('<IBBHQQ', img, SYM + i * 24)
        n = cstr(STR + nm); names[i] = n
        if shn and val: defs[val] = n
    got = {}
    if 23 in t and 2 in t:   # JUMP_SLOT relocations: GOT slot -> imported name
        for i in range(0, t[2], 24):
            off, info, add = struct.unpack_from('<QQq', img, t[23] + i)
            got[off] = names.get(info >> 32, '?')
    return defs, names, got


def demangle_hint(n):   # nn::oe::GetOperationMode() from _ZN2nn2oe16GetOperationModeEv, enough to read
    parts, i = [], 0
    m = re.match(r'_ZN(.*)E', n)
    if not m: return n
    s = m.group(1)
    while i < len(s):
        j = i
        while j < len(s) and s[j].isdigit(): j += 1
        if j == i: break
        k = int(s[i:j]); parts.append(s[j:j + k]); i = j + k
    return '::'.join(parts) or n


def words(img, end):
    return struct.unpack_from(f'<{end // 4}I', img, 0)


def plt_map(w, got):
    plt = {}
    for i in range(len(w) - 3):
        a = w[i]
        if a & 0x9F00001F != 0x90000010: continue            # adrp x16
        b = w[i + 1]
        if b & 0xFFC003FF != 0xF9400211: continue            # ldr x17,[x16,#imm]
        if w[i + 3] != 0xD61F0220: continue                   # br x17
        pc = i * 4
        imm = sext((((a >> 5) & 0x7FFFF) << 2) | ((a >> 29) & 3), 21) << 12
        slot = (pc & ~0xFFF) + imm + ((b >> 10) & 0xFFF) * 8
        if slot in got: plt[pc] = got[slot]
    return plt


def scan(w, starts, ends, plt, strings_at):
    """One linear pass: bl targets per caller, string xrefs (adrp+add), resolution immediates per function."""
    calls = collections.defaultdict(list)          # callee -> [call sites]
    sxref = collections.defaultdict(set)           # string address -> {function starts}
    imms = collections.defaultdict(collections.Counter)  # function start -> Counter(dim)
    fimms = collections.defaultdict(collections.Counter)
    adrp = {}
    fi = 0; nf = len(starts)
    for i, x in enumerate(w):
        pc = i * 4
        while fi + 1 < nf and starts[fi + 1] <= pc: fi += 1; adrp.clear()
        fn = starts[fi] if nf and starts[fi] <= pc < ends[fi] else None
        if x & 0xFC000000 == 0x94000000:                                  # bl
            calls[pc + sext(x & 0x3FFFFFF, 26) * 4].append(pc); continue
        if x & 0x9F000000 == 0x90000000:                                  # adrp
            adrp[x & 31] = (pc & ~0xFFF) + (sext((((x >> 5) & 0x7FFFF) << 2) | ((x >> 29) & 3), 21) << 12); continue
        if x & 0xFFC00000 == 0x91000000:                                  # add xd,xn,#imm12
            n = (x >> 5) & 31
            if n in adrp:
                a = adrp[n] + ((x >> 10) & 0xFFF)
                if a in strings_at and fn is not None: sxref[a].add(fn)
            continue
        if fn is None: continue
        if x & 0x7F800000 == 0x52800000:                                  # movz w/x
            imm, hw = (x >> 5) & 0xFFFF, (x >> 21) & 3
            if hw == 0 and imm in DIMS: imms[fn][imm] += 1
            elif hw == 1 and (imm << 16) in F32: fimms[fn][F32[imm << 16]] += 1
    return calls, sxref, imms, fimms


def ro_strings(img, lo, hi, minlen=5):
    out = {}
    for m in re.finditer(rb'[\x20-\x7e]{%d,}' % minlen, bytes(img[lo:hi])):
        s = m.group().decode()
        if HINT.search(s): out[lo + m.start()] = s
    return out


def disasm(img, start, end, maxn, plt, defs):
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    lines = []
    for ins in md.disasm(bytes(img[start:min(end, start + 4 * maxn)]), start):
        note = ''
        if ins.mnemonic in ('bl', 'b') and ins.op_str.startswith('#'):
            t = int(ins.op_str[1:], 16)
            if t in plt: note = '   ; ' + demangle_hint(plt[t])
            elif t in defs: note = '   ; ' + demangle_hint(defs[t])
        if ins.mnemonic == 'movz' or ins.mnemonic == 'mov':
            m = re.search(r'#(0x[0-9a-f]+)', ins.op_str)
            v = int(m.group(1), 16) if m else None
            if v in DIMS: note = f'   ; {v}'
            elif v in F32: note = f'   ; {F32[v]}.0f'
        lines.append(f'  main+{ins.address:#09x}  {ins.bytes.hex()}  {ins.mnemonic:8s} {ins.op_str}{note}')
    if end > start + 4 * maxn: lines.append(f'  ... ({(end - start) // 4 - maxn} more instructions)')
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('main'); ap.add_argument('report')
    ap.add_argument('--dump', type=int, default=12, help='functions to disassemble')
    ap.add_argument('--insns', type=int, default=320, help='instructions per disassembled function')
    a = ap.parse_args()
    mod = nso.read(a.main); img = mod.image
    (t0, ts), (r0, rs), (d0, ds) = mod.segments
    out = []
    p = out.append
    p(f'build ID {mod.build_id[:16].hex()}  text {ts:#x}  ro {r0:#x}+{rs:#x}  data {d0:#x}+{ds:#x}')
    ranges = nso_code.fde_ranges(img)
    starts = [s for s, _ in ranges]; ends = [e for _, e in ranges]
    p(f'functions (eh_frame): {len(ranges)}')
    def fn_of(pc):
        i = bisect.bisect_right(starts, pc) - 1
        return starts[i] if i >= 0 and pc < ends[i] else None
    def fn_end(s): return ends[bisect.bisect_left(starts, s)]

    t = dyn_table(img); defs, names, got = symbols(img, t)
    p(f'dynamic symbols: {len(names)} ({len(defs)} defined here), imports through the PLT: {len(got)}')
    w = words(img, ts)
    plt = plt_map(w, got)
    strs = ro_strings(img, r0, r0 + rs)
    calls, sxref, imms, fimms = scan(w, starts, ends, plt, strs)

    p('\n== 1. defined symbols with a hint')
    hits = sorted((v, n) for v, n in defs.items() if HINT.search(n))
    for v, n in hits[:300]: p(f'  main+{v:#09x}  {demangle_hint(n)}')
    if not hits: p('  (none)')

    p('\n== 2. SDK anchors: who calls them')
    anchor_fns = collections.Counter()
    for pc, n in sorted(plt.items()):
        if not any(k in n for k in SDK_ANCHORS): continue
        sites = calls.get(pc, [])
        p(f'  {demangle_hint(n)} (PLT main+{pc:#x}): {len(sites)} call sites')
        for s in sites[:40]:
            f = fn_of(s)
            p(f'    main+{s:#09x} in function main+{f:#x}' if f is not None else f'    main+{s:#09x}')
            if f is not None: anchor_fns[f] += 3 if 'Crop' in n or 'Resolution' in n else 2
    p('\n== 3. read-only strings with a hint and the functions that load them')
    for addr, s in sorted(strs.items())[:400]:
        fns = sorted(sxref.get(addr, ()))
        p(f'  ro {addr:#09x} {s[:90]!r}' + (f'  <- {", ".join(f"main+{f:#x}" for f in fns[:8])}' if fns else ''))
        for f in fns: anchor_fns[f] += 1

    p('\n== 4. functions building a resolution pair (integer movz / float movz lsl 16)')
    scored = []
    for f in set(imms) | set(fimms):
        c, fc = imms.get(f, collections.Counter()), fimms.get(f, collections.Counter())
        pairs = [f'{x}x{y}' + ('f' if fc[x] and fc[y] else '') for x, y in PAIRS if (c[x] or fc[x]) and (c[y] or fc[y])]
        if not pairs: continue
        score = 4 * len(pairs) + sum(c.values()) + sum(fc.values()) + 2 * anchor_fns.get(f, 0)
        scored.append((score, f, pairs, dict(c), dict(fc)))
    scored.sort(reverse=True)
    for score, f, pairs, c, fc in scored[:80]:
        p(f'  score {score:3d}  main+{f:#09x} ({(fn_end(f) - f) // 4} insns)  pairs {",".join(pairs)}  int {c}  float {fc}')
    if not scored: p('  (none)')

    p('\n== 5. disassembly of the strongest candidates')
    pick = []
    for _, f, *_ in scored:
        if f not in pick: pick.append(f)
        if len(pick) >= a.dump // 2: break
    for f, _ in anchor_fns.most_common():
        if f not in pick: pick.append(f)
        if len(pick) >= a.dump: break
    for f in pick:
        e = fn_end(f)
        why = []
        if f in anchor_fns: why.append(f'anchor weight {anchor_fns[f]}')
        if f in imms or f in fimms: why.append('resolution immediates')
        p(f'\n-- function main+{f:#x} .. main+{e:#x} ({(e - f) // 4} insns; {", ".join(why)})')
        callers = sorted({fn_of(s) for s in calls.get(f, []) if fn_of(s) is not None})
        p(f'   called from {len(calls.get(f, []))} sites: ' + ', '.join(f'main+{c:#x}' for c in callers[:12]))
        out.extend(disasm(img, f, e, a.insns, plt, defs))

    with open(a.report, 'w') as fh: fh.write('\n'.join(out) + '\n')
    print('\n'.join(out[:400]))
    print(f'\nreport: {a.report} ({len(out)} lines)')


if __name__ == '__main__':
    main()
