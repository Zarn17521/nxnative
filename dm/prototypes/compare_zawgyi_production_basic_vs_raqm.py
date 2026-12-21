#!/usr/bin/env python3
"""Compare production-style BASIC per-codepoint composition with RAQM clusters.

This is a diagnostic approximation of the game's PUA sequence layout: each
Zawgyi codepoint is rasterized independently with Pillow BASIC; configured
combining marks retain zero advance; other codepoints advance the pen by the
font's BASIC glyph advance. It is NOT a Nintendo renderer or semantic oracle.
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFont

ZERO_ADVANCE = {
    0x102D, 0x102E, 0x102F, 0x1030, 0x1032, 0x1036, 0x1037,
    0x1039, 0x103A, 0x103B, 0x103C, 0x103D, 0x103E,
}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--font",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--summary",type=Path,required=True)
    p.add_argument("--font-size",type=int,default=28)
    p.add_argument("--scale",type=int,default=4)
    a=p.parse_args()
    report=json.loads(a.report.read_text(encoding="utf-8"))
    basic=ImageFont.truetype(str(a.font),a.font_size*a.scale,layout_engine=ImageFont.Layout.BASIC)
    raqm=ImageFont.truetype(str(a.font),a.font_size*a.scale,layout_engine=ImageFont.Layout.RAQM)
    entries=report["glyphs"]
    cols, cw, ch=2, 600, 190
    sheet=Image.new("RGB",(cols*cw,((len(entries)+cols-1)//cols)*ch),"white")
    d=ImageDraw.Draw(sheet); label=ImageFont.load_default()
    details=[]; exact=0; differing=0; diff_count=0; pixel_count=0
    for i,e in enumerate(entries):
        text=e["cluster"]
        # Shared baseline canvas. Compose codepoints like the production
        # one-PUA-per-codepoint model: marks in ZERO_ADVANCE do not move pen.
        cp_boxes=[basic.getbbox(c,anchor="ls") for c in text]
        minx=min([0]+[b[0] for b in cp_boxes]); maxx=max([0]+[b[2] for b in cp_boxes])
        miny=min([0]+[b[1] for b in cp_boxes]); maxy=max([0]+[b[3] for b in cp_boxes])
        pad=12
        width=max(1,maxx-minx+pad*2+sum(max(0,round(basic.getlength(c))) for c in text if ord(c) not in ZERO_ADVANCE))
        height=max(1,maxy-miny+pad*2)
        prod=Image.new("L",(width,height),0); pen=pad-minx; baseline=pad-miny
        for c in text:
            ImageDraw.Draw(prod).text((pen,baseline),c,font=basic,fill=255,anchor="ls")
            if ord(c) not in ZERO_ADVANCE:
                pen += round(basic.getlength(c))
        rb=raqm.getbbox(text,anchor="ls")
        # Render RAQM onto the same text-origin and baseline as the
        # per-codepoint composition; do not align by ink bbox/top.
        canvas_w=max(prod.width, pad-minx+rb[2]+pad, pad-minx+rb[0]+pad)
        canvas_h=max(prod.height, baseline+rb[3]+pad, baseline+rb[1]+pad)
        pc=Image.new("L",(canvas_w,canvas_h),0); rc=Image.new("L",(canvas_w,canvas_h),0)
        pc.paste(prod,(0,0))
        ImageDraw.Draw(rc).text((pad-minx,baseline),text,font=raqm,fill=255,anchor="ls")
        diff=ImageChops.difference(pc,rc)
        changed=diff.getbbox() is not None
        exact += int(not changed); differing += int(changed)
        diff_count += sum(v>0 for v in diff.getdata()); pixel_count += canvas_w*canvas_h
        x=(i%cols)*cw; y=(i//cols)*ch
        for im,xx in ((pc,x+8),(rc,x+306)):
            preview=im.copy(); preview.thumbnail((280,130))
            sheet.paste(preview.convert("RGB"),(xx,y+4))
        cps=" ".join(f"U+{ord(c):04X}" for c in text)
        d.text((x+8,y+145),f"{e['pua']}  {cps}",fill="black",font=label)
        d.text((x+8,y+162),"BASIC per-codepoint + zero-advance",fill="black",font=label)
        d.text((x+306,y+162),"RAQM whole cluster",fill="black",font=label)
        details.append({"pua":e["pua"],"source_codepoints":[f"U+{ord(c):04X}" for c in text],
          "production_style_bbox":list(prod.getbbox() or (0,0,0,0)),
          "raqm_bbox":list(shaped.getbbox() or (0,0,0,0)),"pixel_exact":not changed})
    a.out.parent.mkdir(parents=True,exist_ok=True); sheet.save(a.out,optimize=True)
    summary={"comparison":"BASIC per-codepoint composition with production ZERO_ADVANCE rules vs RAQM whole grapheme cluster",
      "glyph_count":len(entries),"pixel_exact_matches":exact,"pixel_differing_glyphs":differing,
      "differing_pixel_ratio":diff_count/max(1,pixel_count),
      "production_layout":"APPROXIMATED_NOT_GAME_RENDERED",
      "semantic_correctness":"NOT_VERIFIED","rfnt":"NOT_RUN","ipa":"NOT_RUN","in_game":"NOT_VERIFIED",
      "note":"The production builder stores each codepoint in a separate PUA glyph; this composite models BASIC bearings and zero-advance marks but cannot reproduce Nintendo's runtime glyph positioning or prove Zawgyi semantics.",
      "glyphs":details}
    a.summary.write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
    print(f"PRODUCTION_STYLE_BASIC_VS_RAQM=CREATED count={len(entries)}")
    print(f"PIXEL_EXACT_MATCHES={exact}")
    print(f"PIXEL_DIFFERING_GLYPHS={differing}")
    print("PRODUCTION_LAYOUT=APPROXIMATED_NOT_GAME_RENDERED")
    print("SEMANTIC_CORRECTNESS=NOT_VERIFIED")
    print("RFNT_BUILD=NOT_RUN")
    print("IPA_BUILD=NOT_RUN")
if __name__=="__main__": main()
