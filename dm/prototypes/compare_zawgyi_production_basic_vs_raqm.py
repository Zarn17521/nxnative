#!/usr/bin/env python3
"""Production-geometry BASIC/RAQM comparison; not a Nintendo runtime oracle."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dm" / "tools"))
from skyward_myanmar_zawgyi_glyph_builder import ZERO_ADVANCE, _fit_glyph_font

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--font",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--summary",type=Path,required=True)
    p.add_argument("--font-size",type=int,default=22)
    p.add_argument("--supersample",type=int,default=4)
    p.add_argument("--cell-width",type=int,default=45)
    p.add_argument("--cell-height",type=int,default=56)
    p.add_argument("--baseline",type=int,default=23)
    p.add_argument("--raqm-font-size",type=int,default=22)
    a=p.parse_args()
    report=json.loads(a.report.read_text(encoding="utf-8"))
    entries=report["glyphs"]
    raqm=ImageFont.truetype(str(a.font),a.raqm_font_size*a.supersample,layout_engine=ImageFont.Layout.RAQM)
    basic_cells=[]
    # Use the production builder's exact font fitting, zero-advance set,
    # supersampling, cell dimensions, baseline and downsampling behavior.
    for e in entries:
        cluster=e["cluster"]
        high=Image.new("L",(a.cell_width*a.supersample,a.cell_height*a.supersample),0)
        pen=0
        advances=[]
        for ch in cluster:
            font,(left,top,right,bottom),raster_size=_fit_glyph_font(
                a.font,ch,a.font_size,a.supersample,a.cell_width,a.cell_height,a.baseline)
            x=max(0,-left)
            ImageDraw.Draw(high).text((pen+x,a.baseline*a.supersample),ch,font=font,fill=255,anchor="ls")
            adv=0 if ord(ch) in ZERO_ADVANCE else max(1,round(font.getlength(ch)/a.supersample))
            advances.append(adv)
            pen += adv*a.supersample
        # Production atlas stores separate codepoint glyph cells. Recompose their
        # visible cells using the builder's integer advances for a diagnostic.
        # This deliberately records that cell cropping/metrics are approximated.
        basic_cells.append((high.resize((a.cell_width,a.cell_height),Image.Resampling.LANCZOS),sum(advances)))
    cols,cw,ch=2,600,190
    sheet=Image.new("RGB",(cols*cw,((len(entries)+cols-1)//cols)*ch),"white")
    d=ImageDraw.Draw(sheet); label=ImageFont.load_default()
    exact=differing=diff_count=pixel_count=0; details=[]
    for i,e in enumerate(entries):
        cluster=e["cluster"]
        prod_cell,prod_advance=basic_cells[i]
        # Compare a single cluster on a common baseline, using actual production
        # cell dimensions; RAQM is rendered at the same effective 22px size.
        pad=8; base=a.baseline+pad
        prod=Image.new("L",(max(a.cell_width+pad*2,prod_advance+pad*2),a.cell_height+pad*2),0)
        prod.paste(prod_cell,(pad, pad))
        rb=raqm.getbbox(cluster,anchor="ls")
        rw=max(1,rb[2]-rb[0]); rh=max(1,rb[3]-rb[1])
        rc=Image.new("L",prod.size,0)
        ImageDraw.Draw(rc).text((pad,base),cluster,font=raqm,fill=255,anchor="ls")
        # The production atlas cell has baseline at pad+baseline. RAQM shares it.
        diff=ImageChops.difference(prod,rc)
        changed=diff.getbbox() is not None
        exact+=int(not changed); differing+=int(changed)
        diff_count+=sum(v>0 for v in diff.getdata()); pixel_count+=prod.width*prod.height
        x=(i%cols)*cw; y=(i//cols)*ch
        for im,xx in ((prod,x+8),(rc,x+306)):
            preview=im.copy(); preview.thumbnail((280,130))
            sheet.paste(preview.convert("RGB"),(xx,y+4))
        cps=" ".join(f"U+{ord(c):04X}" for c in cluster)
        d.text((x+8,y+145),f"{e['pua']}  {cps}",fill="black",font=label)
        d.text((x+8,y+162),"Production-sized BASIC glyph cell",fill="black",font=label)
        d.text((x+306,y+162),"RAQM whole cluster (22px)",fill="black",font=label)
        details.append({"pua":e["pua"],"source_codepoints":[f"U+{ord(c):04X}" for c in cluster],
          "production_cell_size":[a.cell_width,a.cell_height],"production_advance_px":prod_advance,
          "raqm_bbox":list(rb),"pixel_exact":not changed})
    a.out.parent.mkdir(parents=True,exist_ok=True); sheet.save(a.out,optimize=True)
    summary={"comparison":"production builder fitting/cell/supersample/downsample settings vs RAQM whole cluster at matching nominal size",
      "glyph_count":len(entries),"pixel_exact_matches":exact,"pixel_differing_glyphs":differing,
      "differing_pixel_ratio":diff_count/max(1,pixel_count),
      "production_layout":"PRODUCTION_GLYPH_FIT_AND_ATLAS_CELL_APPROXIMATION_NOT_GAME_RENDERED",
      "semantic_correctness":"NOT_VERIFIED","rfnt":"NOT_RUN","ipa":"NOT_RUN","in_game":"NOT_VERIFIED",
      "production_settings":{"font_size":a.font_size,"supersample":a.supersample,"cell_width":a.cell_width,
        "cell_height":a.cell_height,"baseline":a.baseline,"zero_advance_codepoints":len(ZERO_ADVANCE)},
      "note":"Uses the production builder's exact per-character fit helper and ZERO_ADVANCE set, but recomposition cannot reproduce Nintendo RFNT glyph positioning or prove Zawgyi semantics.",
      "glyphs":details}
    a.summary.write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
    print(f"PRODUCTION_GEOMETRY_BASIC_VS_RAQM=CREATED count={len(entries)}")
    print(f"PIXEL_EXACT_MATCHES={exact}")
    print(f"PIXEL_DIFFERING_GLYPHS={differing}")
    print("PRODUCTION_LAYOUT=APPROXIMATION_NOT_GAME_RENDERED")
    print("SEMANTIC_CORRECTNESS=NOT_VERIFIED")
    print("RFNT_BUILD=NOT_RUN")
    print("IPA_BUILD=NOT_RUN")
if __name__=="__main__": main()
