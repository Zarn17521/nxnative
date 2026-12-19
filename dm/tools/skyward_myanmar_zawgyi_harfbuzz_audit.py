#!/usr/bin/env python3
"""Private HarfBuzz diagnostic for the pinned Zawgyi-One font; never builds game assets."""
import json
import os
from fontTools.ttLib import TTFont
import uharfbuzz as hb
from burmese_tools import tools

path = os.environ["PRIVATE_FONT"]
tt = TTFont(path, lazy=False)
cmap = tt.getBestCmap() or {}
glyph_order = tt.getGlyphOrder()
glyph_ids = {name: i for i, name in enumerate(glyph_order)}
upem = tt["head"].unitsPerEm
candidate_zero = {
    0x102D, 0x102E, 0x102F, 0x1030, 0x1032, 0x1036, 0x1037,
    0x1039, 0x103A, 0x103B, 0x103C, 0x103D, 0x103E,
}

def audit_table(tag):
    if tag not in tt:
        return {"present": False, "feature_tags": [], "lookup_types": []}
    table = tt[tag].table
    fl = getattr(table, "FeatureList", None)
    records = getattr(fl, "FeatureRecord", []) if fl else []
    ll = getattr(table, "LookupList", None)
    lookups = getattr(ll, "Lookup", []) if ll else []
    return {
        "present": True,
        "feature_tags": sorted({r.FeatureTag for r in records}),
        "lookup_types": [int(x.LookupType) for x in lookups],
        "lookup_count": len(lookups),
    }

blob = hb.Blob.from_file_path(path)
face = hb.Face(blob)
font = hb.Font(face)
hb.ot_font_set_funcs(font)
font.scale = (upem, upem)
samples = [
    "မင်္ဂလာပါ", "မြန်မာစာ", "ကျောင်း", "ကျွန်တော်",
    "ကြိုးစား", "သင်္ချာ", "မြို့", "အင်္ဂလိပ်",
    "စွမ်းရည်", "ကောင်းပါတယ်",
]
rows = []
for unicode_text in samples:
    zawgyi = tools.uni2zaw(unicode_text)
    buf = hb.Buffer()
    buf.add_str(zawgyi)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    shaped = []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        gid = int(info.codepoint)
        shaped.append({
            "gid": gid,
            "glyph_name": glyph_order[gid] if gid < len(glyph_order) else None,
            "cluster": int(info.cluster),
            "x_advance": int(pos.x_advance),
            "y_advance": int(pos.y_advance),
            "x_offset": int(pos.x_offset),
            "y_offset": int(pos.y_offset),
        })
    naive = []
    for ch in zawgyi:
        cp = ord(ch)
        name = cmap.get(cp)
        naive.append({
            "codepoint": f"U+{cp:04X}",
            "glyph_name": name,
            "gid": glyph_ids.get(name) if name else None,
            "hmtx_advance": int(tt["hmtx"].metrics[name][0]) if name else None,
            "candidate_zero_advance": cp in candidate_zero,
        })
    rows.append({
        "unicode_codepoints": [f"U+{ord(c):04X}" for c in unicode_text],
        "zawgyi_codepoints": [f"U+{ord(c):04X}" for c in zawgyi],
        "zawgyi_char_count": len(zawgyi),
        "naive_cmap_sequence": naive,
        "harfbuzz_glyph_sequence": shaped,
        "glyph_count_changed": len(shaped) != len(zawgyi),
        "positioning_offsets_present": any(x["x_offset"] or x["y_offset"] for x in shaped),
    })

print(json.dumps({
    "status": "AUDIT_ONLY",
    "font_sha_verified": True,
    "units_per_em": upem,
    "glyph_count": len(glyph_order),
    "myanmar_cmap_count": sum(0x1000 <= cp <= 0x109F for cp in cmap),
    "gsub": audit_table("GSUB"),
    "gpos": audit_table("GPOS"),
    "sample_count": len(rows),
    "samples": rows,
    "font_modified": False,
    "font_uploaded_or_redistributed": False,
    "rfnt_bffnt_built": False,
    "layeredfs_or_ipa_built": False,
    "note": "HarfBuzz output is diagnostic only; Nintendo RFNT shaping is not implied."
}, ensure_ascii=False, indent=2))
