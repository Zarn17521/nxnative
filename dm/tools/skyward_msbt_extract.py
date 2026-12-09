#!/usr/bin/env python3
"""Extract label-indexed MSBT strings for private localization work."""
import argparse, json, struct
from pathlib import Path

MAGIC = b"MsgStdBn"
BOMS = {b"\xfe\xff": ">", b"\xff\xfe": "<"}

def u16(data, off, order):
    if off < 0 or off + 2 > len(data): raise ValueError("truncated u16")
    return struct.unpack_from(order + "H", data, off)[0]

def u32(data, off, order):
    if off < 0 or off + 4 > len(data): raise ValueError("truncated u32")
    return struct.unpack_from(order + "I", data, off)[0]

def sections(data):
    if len(data) < 0x20 or data[:8] != MAGIC: raise ValueError("not an MSBT file")
    bom = data[8:10]
    if bom not in BOMS: raise ValueError("unknown byte order")
    order = BOMS[bom]
    enc = data[0x0c]
    if enc not in (0, 1, 2): raise ValueError("unsupported encoding")
    count = u16(data, 0x0e, order)
    declared = u32(data, 0x12, order)
    if declared and declared != len(data): raise ValueError("file size mismatch")
    pos = 0x20; out = {}
    for _ in range(count):
        if pos + 16 > len(data): raise ValueError("truncated section header")
        tag = data[pos:pos+4].decode("ascii", "replace")
        size = u32(data, pos+4, order)
        start, end = pos+16, pos+16+size
        if end > len(data): raise ValueError(f"{tag} exceeds file")
        if tag in out: raise ValueError(f"duplicate {tag} section")
        out[tag] = (data[start:end], size)
        pos = (end + 15) & ~15
    return order, enc, out

def parse_labels(payload, order, text_count):
    if len(payload) < 4: raise ValueError("short LBL1")
    groups = u32(payload, 0, order)
    if groups > 100000: raise ValueError("unreasonable LBL1 group count")
    table_end = 4 + groups * 8
    if table_end > len(payload): raise ValueError("truncated LBL1 group table")
    labels = [[] for _ in range(text_count)]
    seen = set()
    for g in range(groups):
        n = u32(payload, 4 + g*8, order)
        off = u32(payload, 8 + g*8, order)
        if n > 1000000: raise ValueError("unreasonable LBL1 group size")
        if n == 0: continue
        if off < table_end or off >= len(payload): raise ValueError("invalid LBL1 group offset")
        p = off
        for _ in range(n):
            if p >= len(payload): raise ValueError("truncated LBL1 label")
            ln = payload[p]; p += 1
            if p + ln + 4 > len(payload): raise ValueError("truncated LBL1 label record")
            raw = payload[p:p+ln]; p += ln
            try: name = raw.decode("utf-8")
            except UnicodeDecodeError: name = raw.decode("latin-1")
            idx = u32(payload, p, order); p += 4
            if idx >= text_count: raise ValueError("LBL1 text index out of range")
            if name in seen: raise ValueError("duplicate LBL1 label")
            seen.add(name); labels[idx].append(name)
    return labels

def decode_string(raw, encoding, order):
    if encoding == 0:
        return raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    if encoding == 2:
        unit = 4; codec = "utf-32-be" if order == ">" else "utf-32-le"
    else:
        unit = 2; codec = "utf-16-be" if order == ">" else "utf-16-le"
    raw = raw[:len(raw) - (len(raw) % unit)]
    values = [u16(raw, i, order) for i in range(0, len(raw), 2)] if unit == 2 else [u32(raw, i, order) for i in range(0, len(raw), 4)]
    out=[]; plain=[]; i=0
    def flush():
        if plain:
            out.append(bytes(plain).decode(codec, "replace")); plain.clear()
    while i < len(values):
        v=values[i]
        if unit == 2 and v == 0x000e:
            flush()
            if i+3 >= len(values): out.append("⟦CTRL_MALFORMED⟧"); break
            group, tag, size = values[i+1:i+4]
            n_units = (size + 1)//2
            if i+4+n_units > len(values): out.append("⟦CTRL_MALFORMED⟧"); break
            params = raw[(i+4)*2:(i+4)*2+size].hex()
            out.append(f"⟦CTRL:{group}:{tag}:{params}⟧")
            i += 4+n_units; continue
        if unit == 2 and v == 0x000f:
            flush()
            if i+2 >= len(values): out.append("⟦END_MALFORMED⟧"); break
            out.append(f"⟦END:{values[i+1]}:{values[i+2]}⟧")
            i += 3; continue
        if v == 0: break
        if unit == 2: plain.extend(raw[i*2:i*2+2])
        else: plain.extend(raw[i*4:i*4+4])
        i += 1
    flush()
    return "".join(out)

def extract(data, path):
    order, enc, secs = sections(data)
    if "TXT2" not in secs: raise ValueError("missing TXT2")
    txt, _ = secs["TXT2"]
    if len(txt) < 4: raise ValueError("short TXT2")
    count = u32(txt, 0, order)
    if count > 1000000 or 4 + count*4 > len(txt): raise ValueError("invalid TXT2 offsets")
    offsets = [u32(txt, 4+i*4, order) for i in range(count)]
    table_end = 4 + count*4
    if offsets != sorted(offsets) or any(x < table_end or x >= len(txt) for x in offsets):
        raise ValueError("invalid TXT2 section-relative offsets")
    labels = parse_labels(secs["LBL1"][0], order, count) if "LBL1" in secs else [[] for _ in range(count)]
    rows=[]
    for i, off in enumerate(offsets):
        end = offsets[i+1] if i+1 < count else len(txt)
        if end < off: raise ValueError("TXT2 offsets are not monotonic")
        raw = txt[off:end]
        rows.append({"source_file":path,"string_index":i,"labels":labels[i],
                     "source_text":decode_string(raw,enc,order),"raw_hex":raw.hex()})
    return rows

def self_test():
    label=b"HELLO"
    lbl=struct.pack(">I",1)+struct.pack(">II",1,12)+bytes([len(label)])+label+struct.pack(">I",0)
    txt=struct.pack(">II",1,8)+"Hello".encode("utf-16-be")+b"\0\0"
    blocks=[]
    for tag,payload in [(b"LBL1",lbl),(b"ATR1",b""),(b"TXT2",txt)]:
        b=tag+struct.pack(">I",len(payload))+bytes(8)+payload
        b+=bytes((-len(b))%16); blocks.append(b)
    body=b"".join(blocks); h=bytearray(32); h[:8]=MAGIC; h[8:10]=b"\xfe\xff"; h[12]=1; h[13]=3
    struct.pack_into(">H",h,14,3); struct.pack_into(">I",h,18,32+len(body))
    rows=extract(bytes(h)+body,"synthetic.msbt")
    assert rows[0]["labels"]==["HELLO"] and rows[0]["source_text"]=="Hello"
    print("MSBT_EXTRACT_SELF_TEST=PASS")

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--self-test",action="store_true")
    ap.add_argument("--input"); ap.add_argument("--source-path",default=""); ap.add_argument("--output")
    a=ap.parse_args()
    if a.self_test: self_test()
    if a.input:
        rows=extract(Path(a.input).read_bytes(),a.source_path or Path(a.input).name)
        target=Path(a.output or "msbt-extract.jsonl")
        target.write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in rows),encoding="utf-8")
        print(json.dumps({"file":a.source_path,"strings":len(rows),"labeled":sum(bool(x["labels"]) for x in rows),"output":str(target)}))
if __name__=="__main__": main()
