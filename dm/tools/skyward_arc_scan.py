#!/usr/bin/env python3
"""Read-only recursive Nintendo U8 archive inventory for Skyward Sword HD."""
import argparse, json, struct, sys, hashlib, re
from pathlib import Path
import skyward_msbt_probe, skyward_msbt_extract
EXTRACT_HANDLE = None
EXTRACT_LOCALE = "US/Object/en_US"
EXTRACTED_COUNT = 0
REBUILD_MSBT_PATH = None
REBUILD_MSBT_OUTPUT = None
REBUILD_MSBT_COUNT = 0
EXTRACT_MSBTS_DIR = None
EXTRACTED_MSBTS = []
EXTRACT_FONT_DIR = None
EXTRACTED_FONTS = []
EXTRACTED_RFNAs = []
FONT_REFERENCES = []
FONT_NAME_OCCURRENCES = []
FONT_NAME_TOKENS = ('al_00.brfnt', 'al_01.brfnt', 'Type1.brfna', 'WiiBitmapFontType1.brfna', 'WiiBitmapFontType1_CHN.brfna')
FONT_REF_RE = re.compile(r"(?<![A-Za-z0-9_./-])((?:[A-Za-z]{2}/)?Font/[A-Za-z0-9_./-]{1,180}\.(?:brfnt|brfna|bffnt|bcfnt))", re.IGNORECASE)
U8=b"\x55\xaa\x38\x2d"; YAZ0=b"Yaz0"
TEXT=(b"MESGbmg1",b"BMG1",b"MsgStdBn",b"MsgFlwBn",b"MSBT",b"MSBF")
FONTS=(b"RFNT",b"RFNA",b"FFNT",b"CFNT",b"BFNT",b"FNT0")
LAYOUTS=(b"RLYT",b"FLYT",b"BFLYT",b"BRLYT",b"FLAN",b"BFLAN",b"BRLAN")
IMAGES=(b"TEX1",b"TPL\x00",b"BFLIM",b"FLIM",b"BRRES")
MAX_OUTPUT=128*1024*1024; MAX_DEPTH=8
def be32(d,o):
    if o<0 or o+4>len(d): raise ValueError("truncated 32-bit field")
    return struct.unpack_from(">I",d,o)[0]
def yaz0_decode(d):
    if not d.startswith(YAZ0) or len(d)<16: raise ValueError("invalid Yaz0 stream")
    wanted=be32(d,4)
    if wanted>MAX_OUTPUT: raise ValueError("Yaz0 output exceeds safety limit")
    src=16; out=bytearray()
    while len(out)<wanted:
        if src>=len(d): raise ValueError("truncated Yaz0 control byte")
        code=d[src]; src+=1
        for bit in range(7,-1,-1):
            if len(out)>=wanted: break
            if code&(1<<bit):
                if src>=len(d): raise ValueError("truncated Yaz0 literal")
                out.append(d[src]); src+=1
            else:
                if src+1>=len(d): raise ValueError("truncated Yaz0 back-reference")
                a,b=d[src],d[src+1]; src+=2
                distance=((a&15)<<8)|b; count=a>>4
                if count: count+=2
                else:
                    if src>=len(d): raise ValueError("truncated Yaz0 extended length")
                    count=d[src]+0x12; src+=1
                pos=len(out)-distance-1
                if pos<0: raise ValueError("invalid Yaz0 distance")
                for _ in range(count):
                    if len(out)>=wanted: break
                    out.append(out[pos]); pos+=1
    return bytes(out)
def parse_u8(d):
    if not d.startswith(U8) or len(d)<0x20: raise ValueError("not a U8 archive")
    no=be32(d,4)
    if no+12>len(d) or be32(d,no)>>24!=1: raise ValueError("invalid U8 root")
    count=be32(d,no+8)
    if count<1 or count>1000000: raise ValueError("invalid U8 node count")
    end=no+count*12
    if end>len(d): raise ValueError("truncated U8 node table")
    nodes=[]
    for i in range(count):
        off=no+i*12; word,a,b=be32(d,off),be32(d,off+4),be32(d,off+8)
        kind,nameoff=word>>24,word&0xffffff
        if kind not in (0,1): raise ValueError("unknown U8 node kind")
        p=end+nameoff
        if p>=len(d): raise ValueError("U8 name offset outside archive")
        q=d.find(b"\0",p,min(len(d),p+4096))
        if q<0: raise ValueError("unterminated U8 name")
        nodes.append((kind,d[p:q].decode("utf-8","replace"),a,b))
    entries=[]
    def walk(idx,prefix,depth):
        if depth>128: raise ValueError("U8 directory nesting too deep")
        kind,_,_,last=nodes[idx]
        if kind!=1 or last<=idx or last>count: raise ValueError("invalid U8 directory range")
        i=idx+1
        while i<last:
            kind,name,a,b=nodes[i]; path=prefix+"/"+name if prefix else name
            if kind==1:
                if b<=i or b>last: raise ValueError("invalid U8 child directory range")
                walk(i,path,depth+1); i=b
            else:
                start,size=a,b
                if start>len(d) or size>len(d)-start:
                    entries.append({"path":path,"size":size,"offset":start,"data":None,"error":"file range outside archive"})
                else: entries.append({"path":path,"size":size,"offset":start,"data":d[start:start+size],"error":None})
                i+=1
    walk(0,"",0); return entries
def extract_font_references(blob):
    """Extract font asset names from layout payloads; return metadata only."""
    found = set()
    ascii_font_ref_re = re.compile(
        rb"(?<![A-Za-z0-9_./-])((?:[A-Za-z]{2}/)?Font/[A-Za-z0-9_./-]{1,180}\.(?:brfnt|brfna|bffnt|bcfnt))",
        re.IGNORECASE,
    )
    for match in ascii_font_ref_re.finditer(blob):
        try:
            found.add(match.group(1).decode("ascii"))
        except UnicodeDecodeError:
            pass
    # Layout payloads may place UTF-16 strings at odd byte offsets after
    # single-byte fields. Scan both byte alignments; restrict matches to a
    # known Font/ path component so a preceding ASCII terminator byte cannot
    # be mistaken for part of the font path (for example, "tFont/...").
    for encoding in ("utf-16-le", "utf-16-be"):
        for alignment in (0, 1):
            view = blob[alignment:]
            if len(view) % 2:
                view = view[:-1]
            text = view.decode(encoding, "ignore")
            for match in FONT_REF_RE.finditer(text):
                found.add(match.group(1))
    return sorted(found)


def parse_brlyt_font_bindings(blob):
    """Parse NW4R RLYT fnl1 resource names and txt1 font indices."""
    if not blob.startswith(b"RLYT"):
        return None
    if len(blob) < 0x10 or blob[4:6] != b"\xfe\xff":
        return {"error": "invalid_or_unsupported_header"}
    try:
        version = struct.unpack_from(">H", blob, 6)[0]
        file_size = be32(blob, 8)
        header_size = struct.unpack_from(">H", blob, 0x0C)[0]
        section_count = struct.unpack_from(">H", blob, 0x0E)[0]
        if version not in (8, 10) or header_size < 0x10 or file_size > len(blob) or file_size < header_size or section_count > 4096:
            return {"error": "invalid_header_fields"}
        pos = header_size
        sections = []
        for _ in range(section_count):
            if pos + 8 > file_size:
                return {"error": "truncated_section_header"}
            tag = blob[pos:pos+4].decode("ascii", "replace")
            size = be32(blob, pos+4)
            if size < 8 or pos + size > file_size:
                return {"error": "invalid_section_size"}
            sections.append((tag, pos, size))
            pos += size
        fonts = []
        for tag, off, size in sections:
            if tag != "fnl1":
                continue
            if size < 12:
                return {"error": "short_fnl1"}
            count = struct.unpack_from(">H", blob, off+8)[0]
            table_end = off + 12 + count*4
            if count > 4096 or table_end > off+size:
                return {"error": "invalid_fnl1_count"}
            for i in range(count):
                rel = be32(blob, off+12+i*4)
                # NW4R fnl1 offsets are relative to the start of the
                # offset table (section offset 0x0C), not the section header.
                # See the retail-validated BRLYT resource-list layout.
                string_at = off + 12 + rel
                if rel < count * 4 or string_at < table_end or string_at >= off+size:
                    fonts.append(None)
                    continue
                end = blob.find(b"\0", string_at, off+size)
                fonts.append(blob[string_at:end].decode("ascii", "replace") if end >= 0 else None)
        txt_font_ids = []
        for tag, off, size in sections:
            if tag == "txt1" and size >= 0x54:
                txt_font_ids.append(struct.unpack_from(">H", blob, off+0x52)[0])
        used = sorted({i for i in txt_font_ids if i < len(fonts)})
        return {
            "version": version,
            "section_tags": [tag for tag, _, _ in sections],
            "font_names": fonts,
            "txt1_font_indices": txt_font_ids,
            "referenced_font_names": [fonts[i] for i in used],
            "unresolved_txt1_font_indices": sorted({i for i in txt_font_ids if i >= len(fonts)}),
        }
    except (ValueError, struct.error):
        return {"error": "malformed_layout"}

def find_font_name_occurrences(blob):
    """Find known layout font identifiers anywhere in nested archive members."""
    found = []
    for name in FONT_NAME_TOKENS:
        for encoding, needle in (("ascii", name.encode("ascii")),
                                 ("utf-16-le", name.encode("utf-16-le")),
                                 ("utf-16-be", name.encode("utf-16-be"))):
            start = 0
            while True:
                offset = blob.find(needle, start)
                if offset < 0:
                    break
                found.append({"font_reference": name, "offset": offset, "encoding": encoding})
                start = offset + 1
    return found
def identify(blob,path):
    h=blob[:32]; ext=Path(path).suffix.lower()
    magic=next((x.decode("ascii","replace") for x in TEXT+FONTS+LAYOUTS+IMAGES if h.startswith(x)),None)
    if any(h.startswith(x) for x in TEXT) or ext in {".bmg",".msbt",".msbf",".txt",".csv",".xml",".json"}: kind="text_candidate"
    elif any(h.startswith(x) for x in FONTS) or ext in {".brfnt",".brfna",".bffnt",".bcfnt",".ttf",".otf"}: kind="font_candidate"
    elif any(h.startswith(x) for x in LAYOUTS) or ext in {".brlyt",".brlan",".bflyt",".bflan"}: kind="layout_candidate"
    elif any(h.startswith(x) for x in IMAGES) or ext in {".tpl",".bflim"}: kind="image_candidate"
    elif blob.startswith(U8) or blob.startswith(YAZ0): kind="nested_archive"
    else: kind="other"
    return kind,magic or ("U8" if blob.startswith(U8) else "Yaz0" if blob.startswith(YAZ0) else None)
def scan_archive(path,blob,r,depth=0):
    global EXTRACTED_COUNT
    if depth>MAX_DEPTH: r["errors"].append({"path":path,"error":"maximum nested archive depth reached"}); return
    try: raw=yaz0_decode(blob) if blob.startswith(YAZ0) else blob; entries=parse_u8(raw)
    except Exception as e:
        r["unparsed_archives"].append({"path":path,"size":len(blob),"header_hex":blob[:32].hex(),"error":str(e)}); return
    r["archives_parsed"]+=1; r["archive_members"]+=len(entries)
    for e in entries:
        full=path+"::"+e["path"]
        row={"archive":path,"member_path":e["path"],"size":e["size"],"offset":e["offset"],"error":e["error"]}
        if e["data"] is None: r["errors"].append({"path":full,"error":e["error"]}); r["members"].append(row); continue
        blob=e["data"]
        for occurrence in find_font_name_occurrences(blob):
            FONT_NAME_OCCURRENCES.append({"source_file": full, **occurrence})
        kind,magic=identify(blob,e["path"])
        global REBUILD_MSBT_COUNT
        if REBUILD_MSBT_PATH is not None and full == REBUILD_MSBT_PATH:
            if REBUILD_MSBT_COUNT:
                raise ValueError(f"selected MSBT path matched more than once: {full}")
            Path(REBUILD_MSBT_OUTPUT).parent.mkdir(parents=True, exist_ok=True)
            Path(REBUILD_MSBT_OUTPUT).write_bytes(blob)
            REBUILD_MSBT_COUNT += 1
        row.update({"kind":kind,"magic":magic,"header_hex":blob[:16].hex()})
        if kind == "layout_candidate":
            parsed_layout = parse_brlyt_font_bindings(blob)
            if parsed_layout is not None:
                row["brlyt_font_bindings"] = parsed_layout
                for font_name in parsed_layout.get("referenced_font_names", []):
                    if font_name:
                        FONT_REFERENCES.append({"source_file": full, "font_reference": font_name, "source": "fnl1_txt1_binding"})
            for reference in extract_font_references(blob):
                FONT_REFERENCES.append({"source_file": full, "font_reference": reference})
        # RFNT payloads inside U8 archives are extracted only to the ephemeral runner.
        # The output artifact contains metadata only; no font binary or atlas pixels.
        if magic in ("RFNT", "RFNA") and EXTRACT_FONT_DIR is not None:
            # Keep RFNA/BRFNA separate from the RFNT atlas pipeline.
            suffix = ".brfnt" if magic == "RFNT" else ".brfna"
            safe_name = hashlib.sha256(full.encode("utf-8")).hexdigest()[:24] + suffix
            format_dir = "fonts" if magic == "RFNT" else "brfna"
            font_payload_dir = EXTRACT_FONT_DIR / format_dir
            dest = font_payload_dir / safe_name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
            row = {"source_file": full, "file": safe_name, "bytes": len(blob), "format": magic}
            if magic == "RFNT":
                EXTRACTED_FONTS.append(row)
            else:
                EXTRACTED_RFNAs.append(row)
        if magic == "MsgStdBn":
            try:
                row["msbt_probe"] = skyward_msbt_probe.probe(blob)
                r["msbt_files"].append({"path":full, **row["msbt_probe"]})
                if EXTRACT_HANDLE is not None and (full.startswith(EXTRACT_LOCALE + "/") or ("::" + EXTRACT_LOCALE + "/") in full):
                    extracted = skyward_msbt_extract.extract(blob, full)
                    for message in extracted:
                        EXTRACT_HANDLE.write(json.dumps(message, ensure_ascii=False) + "\n")
                        EXTRACTED_COUNT += 1
                    if EXTRACT_MSBTS_DIR is not None:
                        EXTRACT_MSBTS_DIR.mkdir(parents=True, exist_ok=True)
                        name = hashlib.sha256(full.encode("utf-8")).hexdigest()[:24] + ".msbt"
                        (EXTRACT_MSBTS_DIR / name).write_bytes(blob)
                        EXTRACTED_MSBTS.append({"source_file": full, "file": name, "bytes": len(blob), "strings": len(extracted)})
            except Exception as exc:
                row["msbt_probe_error"] = str(exc)
                r["msbt_probe_errors"].append({"path":full,"error":str(exc)})
        r["members"].append(row)
        if kind.endswith("_candidate"): r[kind.replace("_candidate","_candidates")].append(row)
        if blob.startswith(U8) or blob.startswith(YAZ0): scan_archive(full,blob,r,depth+1)
def self_test():
    # Minimal NW4R big-endian RLYT: fnl1 font string + txt1 font index 0.
    layout = bytearray(0x10)
    layout[:4] = b"RLYT"
    layout[4:8] = b"\xfe\xff\x00\x0a"
    # Offset 4 is relative to the start of the offset table at section+0x0C.
    fnl = bytearray(b"fnl1" + struct.pack(">IHHI", 27, 1, 0, 4) + b"test.brfnt\0")
    txt = bytearray(0x54)
    txt[:4] = b"txt1"
    struct.pack_into(">I", txt, 4, len(txt))
    struct.pack_into(">H", txt, 0x52, 0)
    layout.extend(fnl)
    layout.extend(txt)
    struct.pack_into(">I", layout, 8, len(layout))
    struct.pack_into(">H", layout, 0x0C, 0x10)
    struct.pack_into(">H", layout, 0x0E, 2)
    parsed = parse_brlyt_font_bindings(bytes(layout))
    assert parsed["font_names"] == ["test.brfnt"], parsed
    assert parsed["referenced_font_names"] == ["test.brfnt"], parsed
    print("SKYWARD_BRLYT_FONT_BINDING_SELF_TEST=PASS")
    sample = (
        b"FNT1\0US/Font/en_US/normal_00.brfnt\0"
        + "Font/normal_00_en.brfnt".encode("utf-16-le")
        + b"\0\0"
    )
    refs = extract_font_references(sample)
    assert "US/Font/en_US/normal_00.brfnt" in refs, refs
    assert "Font/normal_00_en.brfnt" in refs, refs
    assert not any(value.startswith("0US/") or value.startswith("tFont/") for value in refs), refs
    print("SKYWARD_LAYOUT_FONT_REFERENCE_SELF_TEST=PASS")
    hits = find_font_name_occurrences(b"xxal_00.brfnt" + "al_01.brfnt".encode("utf-16-le"))
    assert any(x["font_reference"] == "al_00.brfnt" and x["encoding"] == "ascii" for x in hits), hits
    assert any(x["font_reference"] == "al_01.brfnt" and x["encoding"] == "utf-16-le" for x in hits), hits
    brfna_blob = b"WiiBitmapFontType1.brfna\\0" + "WiiBitmapFontType1_CHN.brfna".encode("utf-16-le")
    brfna_hits = find_font_name_occurrences(brfna_blob)
    assert any(x["font_reference"] == "WiiBitmapFontType1.brfna" for x in brfna_hits), brfna_hits
    assert any(x["font_reference"] == "WiiBitmapFontType1_CHN.brfna" for x in brfna_hits), brfna_hits
    print("SKYWARD_FONT_NAME_OCCURRENCE_SELF_TEST=PASS")


def main():
    global EXTRACT_HANDLE, EXTRACT_LOCALE, EXTRACTED_COUNT, REBUILD_MSBT_PATH, REBUILD_MSBT_OUTPUT, EXTRACT_MSBTS_DIR, EXTRACT_FONT_DIR
    p=argparse.ArgumentParser(); p.add_argument("--self-test",action="store_true"); p.add_argument("--romfs-image"); p.add_argument("--output")
    p.add_argument("--extract-locale", default=None); p.add_argument("--extract-output", default=None)
    p.add_argument("--extract-msbt-dir", default=None, help="Write matching private MSBT binaries to a runner-local directory")
    p.add_argument("--extract-font-dir", default=None, help="Write RFNT members found inside U8 archives to a private runner-local directory")
    p.add_argument("--rebuild-msbt-path", default=None, help="Exact archive::member path to write privately for an in-run rebuild test")
    p.add_argument("--rebuild-msbt-output", default=None, help="Runner-local output path; do not upload this file")
    a=p.parse_args()
    if a.self_test:
        self_test(); return
    if not a.romfs_image or not a.output: p.error("--romfs-image and --output are required")
    if bool(a.rebuild_msbt_path) != bool(a.rebuild_msbt_output): p.error("--rebuild-msbt-path and --rebuild-msbt-output must be used together")
    REBUILD_MSBT_PATH, REBUILD_MSBT_OUTPUT = a.rebuild_msbt_path, a.rebuild_msbt_output
    if bool(a.extract_locale) != bool(a.extract_output): p.error("--extract-locale and --extract-output must be used together")
    EXTRACT_LOCALE = a.extract_locale or "US/Object/en_US"
    if a.extract_msbt_dir and not a.extract_output: p.error("--extract-msbt-dir requires --extract-output and --extract-locale")
    EXTRACT_MSBTS_DIR = Path(a.extract_msbt_dir) if a.extract_msbt_dir else None
    EXTRACT_FONT_DIR = Path(a.extract_font_dir) if a.extract_font_dir else None
    if EXTRACT_FONT_DIR is not None:
        EXTRACT_FONT_DIR.mkdir(parents=True, exist_ok=True)
    if a.extract_output: EXTRACT_HANDLE = open(a.extract_output, "w", encoding="utf-8")
    sys.path.insert(0,"dm/tools"); import romfs, skyward_msbt_probe
    image_path=Path(a.romfs_image); image=romfs.Image(image_path)
    r={"schema_version":2,"game":"The Legend of Zelda: Skyward Sword HD","title_id":"01002DA013484000",
       "scan_type":"read-only recursive U8 archive inventory","archive_format":"Nintendo U8 (55 AA 38 2D); Yaz0 wrappers decompressed in memory",
       "note":"Inventory only. No game files are modified and no asset payloads are included.",
       "romfs_entry_count":image.count,"outer_arc_count":0,"archives_parsed":0,"archive_members":0,
       "text_candidates":[],"font_candidates":[],"layout_candidates":[],"image_candidates":[],"msbt_files":[],"msbt_probe_errors":[],"members":[],"unparsed_archives":[],"errors":[]}
    def visit(parent,index):
        for name,child in image.children(index):
            rel=parent+"/"+name if parent else name
            _,_,_,_,is_file,_=image.entry(child)
            if not is_file:
                visit(rel,child)
            elif Path(name).suffix.lower()==".arc":
                r["outer_arc_count"]+=1
                try:
                    with romfs.open(str(image_path)+"/"+rel,"rb") as f: scan_archive(rel,f.read(),r)
                except Exception as e: r["errors"].append({"path":rel,"error":str(e)})
            elif Path(name).suffix.lower() in {".bflyt", ".brlyt", ".flyt", ".rlyt"}:
                try:
                    with romfs.open(str(image_path)+"/"+rel,"rb") as f: layout_blob = f.read(8 * 1024 * 1024 + 1)
                    if len(layout_blob) > 8 * 1024 * 1024:
                        r["errors"].append({"path":rel,"error":"direct layout exceeds 8 MiB reference-scan limit"})
                    else:
                        for reference in extract_font_references(layout_blob):
                            FONT_REFERENCES.append({"source_file":rel,"font_reference":reference})
                except Exception as e:
                    r["errors"].append({"path":rel,"error":str(e)})
    visit("",0)
    r["font_references"] = FONT_REFERENCES
    r["font_name_occurrences"] = FONT_NAME_OCCURRENCES
    r["summary"]={"font_reference_count":len(FONT_REFERENCES),"text_candidate_count":len(r["text_candidates"]),"font_candidate_count":len(r["font_candidates"]),
      "layout_candidate_count":len(r["layout_candidates"]),"image_candidate_count":len(r["image_candidates"]),
      "unparsed_archive_count":len(r["unparsed_archives"]),"error_count":len(r["errors"]),"msbt_file_count":len(r["msbt_files"]),"msbt_probe_error_count":len(r["msbt_probe_errors"]),
      "font_name_occurrence_count":len(FONT_NAME_OCCURRENCES)}
    Path(a.output).write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if EXTRACT_HANDLE is not None:
        EXTRACT_HANDLE.close()
        EXTRACT_HANDLE = None
    if REBUILD_MSBT_PATH is not None and REBUILD_MSBT_COUNT != 1:
        raise SystemExit(f"Expected exactly one selected MSBT match; found {REBUILD_MSBT_COUNT}: {REBUILD_MSBT_PATH}")
    if EXTRACT_MSBTS_DIR is not None:
        manifest = EXTRACT_MSBTS_DIR / "manifest.jsonl"
        manifest.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in EXTRACTED_MSBTS), encoding="utf-8")
    if EXTRACT_FONT_DIR is not None:
        manifest = EXTRACT_FONT_DIR / "manifest.jsonl"
        manifest.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in EXTRACTED_FONTS), encoding="utf-8")
        brfna_manifest = EXTRACT_FONT_DIR / "brfna-manifest.jsonl"
        brfna_manifest.write_text("".join(json.dumps(x, ensure_ascii=False) + "\\n" for x in EXTRACTED_RFNAs), encoding="utf-8")
    print(json.dumps({"outer_arc_count":r["outer_arc_count"],"archives_parsed":r["archives_parsed"],"archive_members":r["archive_members"],"extracted_us_strings":EXTRACTED_COUNT,"private_msbt_binaries":len(EXTRACTED_MSBTS),"private_rfnt_binaries":len(EXTRACTED_FONTS),"private_rfna_binaries":len(EXTRACTED_RFNAs),"private_rebuild_source_matches":REBUILD_MSBT_COUNT,**r["summary"]}))
if __name__=="__main__": main()
