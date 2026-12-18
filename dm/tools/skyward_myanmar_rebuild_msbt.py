#!/usr/bin/env python3
"""Rebuild one private LMS MSBT from a source-matched Myanmar translation JSONL.

Only TXT2 is rewritten. All other sections and the MSBT header are preserved.
This does not rebuild SARC/U8/ARC archives, RomFS, or an IPA.
"""
from __future__ import annotations
import argparse, json, re, struct, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skyward_msbt_extract import sections, extract

CTRL_RE = re.compile(r"⟦CTRL:(\d+):(\d+):([0-9a-fA-F]*)⟧")
END_RE = re.compile(r"⟦END:(\d+):(\d+)⟧")
TOKEN_RE = re.compile(r"⟦(?:CTRL:[^⟧]*|END:[^⟧]*|[^⟧]*)⟧")

def pack_u16(value, order):
    if not 0 <= value <= 0xffff:
        raise ValueError(f"16-bit control field out of range: {value}")
    return struct.pack(order + "H", value)

def encode_text(text, encoding, order):
    if encoding not in (0, 1):
        raise ValueError(f"unsupported MSBT encoding for rebuild: {encoding}")
    codec = "utf-8" if encoding == 0 else ("utf-16-be" if order == ">" else "utf-16-le")
    out = bytearray()
    pos = 0
    for match in TOKEN_RE.finditer(text):
        out.extend(text[pos:match.start()].encode(codec))
        token = match.group(0)
        cm = CTRL_RE.fullmatch(token)
        em = END_RE.fullmatch(token)
        if cm:
            if encoding != 1:
                raise ValueError("CTRL tokens require UTF-16 MSBT encoding")
            group, tag, hx = int(cm.group(1)), int(cm.group(2)), cm.group(3)
            if len(hx) % 2:
                raise ValueError(f"CTRL parameter hex must have an even length: {token}")
            params = bytes.fromhex(hx)
            if len(params) > 0xffff:
                raise ValueError("CTRL parameter block too large")
            out += pack_u16(0x000e, order) + pack_u16(group, order) + pack_u16(tag, order) + pack_u16(len(params), order)
            out += params
            if len(params) % 2:
                out += b"\0"
        elif em:
            if encoding != 1:
                raise ValueError("END tokens require UTF-16 MSBT encoding")
            out += pack_u16(0x000f, order) + pack_u16(int(em.group(1)), order) + pack_u16(int(em.group(2)), order)
        else:
            raise ValueError(f"unrecognized markup token: {token}")
        pos = match.end()
    out.extend(text[pos:].encode(codec))
    out += b"\0" if encoding == 0 else b"\0\0"
    return bytes(out)

def rebuild(data, source_file, translations):
    order, encoding, found_sections = sections(data)
    if encoding not in (0, 1):
        raise ValueError(f"unsupported MSBT encoding id {encoding}")
    if "TXT2" not in found_sections:
        raise ValueError("MSBT has no TXT2 section")
    source_rows = extract(data, source_file)
    by_index = {}
    for row in translations:
        if row.get("source_file") != source_file:
            continue
        idx = row.get("string_index")
        if not isinstance(idx, int) or idx in by_index:
            raise ValueError(f"duplicate or invalid translation index: {idx}")
        by_index[idx] = row
    encoded = []
    translated_count = 0
    for src in source_rows:
        text = src.get("source_text", "")
        if not text.strip():
            encoded.append(bytes.fromhex(src["raw_hex"]))
            continue
        row = by_index.get(src["string_index"])
        if row is None:
            # Partial localization is valid: preserve untranslated source bytes exactly.
            encoded.append(bytes.fromhex(src["raw_hex"]))
            continue
        if row.get("labels", []) != src.get("labels", []):
            raise ValueError(f"label mismatch at string index {src['string_index']}")
        if row.get("raw_hex") != src.get("raw_hex"):
            raise ValueError(f"source raw bytes mismatch at string index {src['string_index']}")
        translated = row.get("translation_text")
        if not isinstance(translated, str) or not translated.strip():
            raise ValueError(f"empty translation at string index {src['string_index']}")
        encoded.append(encode_text(translated, encoding, order))
        translated_count += 1

    count = len(encoded)
    table_end = 4 + count * 4
    offsets, pool, cursor = [], bytearray(), table_end
    for item in encoded:
        offsets.append(cursor)
        pool.extend(item)
        cursor += len(item)
        if encoding == 1 and cursor % 2:
            pool.extend(b"\0")
            cursor += 1
    txt2 = struct.pack(order + "I", count)
    if count:
        txt2 += struct.pack(order + str(count) + "I", *offsets)
    txt2 += bytes(pool)

    # Rebuild sections in their original order; only TXT2 payload changes.
    pos, blocks = 0x20, []
    section_count = struct.unpack_from(order + "H", data, 0x0e)[0]
    for _ in range(section_count):
        if pos + 16 > len(data):
            raise ValueError("truncated MSBT section header during rebuild")
        header = bytearray(data[pos:pos+16])
        tag = bytes(header[:4])
        size = struct.unpack_from(order + "I", header, 4)[0]
        start, end = pos + 16, pos + 16 + size
        if end > len(data):
            raise ValueError("section exceeds source file")
        payload = txt2 if tag == b"TXT2" else data[start:end]
        struct.pack_into(order + "I", header, 4, len(payload))
        block = bytes(header) + payload
        block += bytes((-len(block)) % 16)
        blocks.append(block)
        pos = (end + 15) & ~15
    result = bytearray(data[:0x20] + b"".join(blocks))
    struct.pack_into(order + "I", result, 0x12, len(result))

    # Strict read-back: every translated string must decode exactly as authored.
    rebuilt_rows = extract(bytes(result), source_file)
    for src, actual in zip(source_rows, rebuilt_rows):
        row = by_index.get(src["string_index"])
        if row and src.get("source_text", "").strip():
            if actual["labels"] != src["labels"] or actual["source_text"] != row["translation_text"]:
                raise ValueError(f"read-back mismatch at string index {src['string_index']}")
    return bytes(result), len(source_rows), translated_count

def self_test():
    # Synthetic UTF-16BE MSBT with one label, one control token, and one plain string.
    order = ">"
    label = b"HELLO"
    lbl = struct.pack(">I", 1) + struct.pack(">II", 1, 12) + bytes([len(label)]) + label + struct.pack(">I", 0)
    original_text = "Hello".encode("utf-16-be") + b"\0\0"
    txt = struct.pack(">II", 1, 8) + original_text
    blocks = []
    for tag, payload in [(b"LBL1", lbl), (b"ATR1", b""), (b"TXT2", txt)]:
        block = tag + struct.pack(">I", len(payload)) + bytes(8) + payload
        block += bytes((-len(block)) % 16)
        blocks.append(block)
    body = b"".join(blocks)
    header = bytearray(32)
    header[:8] = b"MsgStdBn"; header[8:10] = b"\xfe\xff"
    header[12] = 1; header[13] = 3
    struct.pack_into(">H", header, 14, 3)
    struct.pack_into(">I", header, 18, 32 + len(body))
    data = bytes(header) + body
    src = extract(data, "US/Object/en_US/test.msbt")[0]
    row = dict(src, translation_text="မြန်မာ ⟦CTRL:0:3:0000⟧စာ⟦CTRL:0:3:ffff⟧")
    result, strings, nonblank = rebuild(data, "US/Object/en_US/test.msbt", [row])
    out = extract(result, "US/Object/en_US/test.msbt")[0]
    assert strings == 1 and nonblank == 1
    assert out["source_text"] == row["translation_text"]
    assert out["labels"] == ["HELLO"]
    print("SKYWARD_MSBt_REBUILD_SELF_TEST=PASS")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--input")
    ap.add_argument("--source-file", default="")
    ap.add_argument("--translations")
    ap.add_argument("--output")
    args = ap.parse_args()
    if args.self_test:
        self_test()
    if args.input:
        if not args.source_file or not args.translations or not args.output:
            ap.error("--input requires --source-file, --translations, and --output")
        rows = [json.loads(x) for x in Path(args.translations).read_text(encoding="utf-8").splitlines() if x.strip()]
        result, count, nonblank = rebuild(Path(args.input).read_bytes(), args.source_file, rows)
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_bytes(result)
        print(json.dumps({"source_file":args.source_file,"strings":count,"translated_nonblank":nonblank,"output":args.output,"bytes":len(result)}))
if __name__ == "__main__":
    main()
