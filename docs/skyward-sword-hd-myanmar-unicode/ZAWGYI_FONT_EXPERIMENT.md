# Zawgyi Font Experiment (Private / Experimental)

This experiment is deliberately separate from the Unicode + HarfBuzz + PUA
pipeline. It tests the simpler Zawgyi route suggested for the Skyward Sword HD
Myanmar localization.

## Current scope

- Convert only `translation_text` from Myanmar Unicode to Zawgyi.
- Preserve every MSBT `⟦CTRL:...⟧` / `⟦END:...⟧` token and format placeholder.
- Keep source IDs, labels, source text, raw bytes, and all other JSONL fields.
- Keep converted text and any extracted game/font data private.
- Do not change the existing Unicode catalog or the PUA mapping.

## Text conversion probe

Install the pinned MIT-licensed converter and run:

```sh
python -m pip install burmese-tools==0.1.2
python3 dm/tools/skyward_myanmar_zawgyi_convert.py --self-test
python3 dm/tools/skyward_myanmar_zawgyi_convert.py \
  --input path/to/skyward-myanmar-unicode.jsonl \
  --output "$RUNNER_TEMP/skyward-myanmar-zawgyi.jsonl" \
  --report "$RUNNER_TEMP/skyward-myanmar-zawgyi-report.json"
```

The converted JSONL is private output and must not be uploaded as a public
artifact. The report contains counts only.

## Font integration is a separate gate

Text conversion passing does **not** mean the game can render Zawgyi. A matching
Zawgyi font must be rasterized into the actual Skyward RFNT/BFFNT atlas and
mapped to the exact character codes emitted by the converter. Combining marks
and stacked-consonant glyphs need verified zero-advance/overhang metrics where
the chosen font encoding requires them. The expanded RFNT must pass pointer,
CMAP, CWDH, TGLP, atlas, and strict read-back checks.

No Zawgyi-One font binary is stored in this repository. Do not download a font
from an unverified mirror or redistribute a modified font without permission.
A privately supplied font file with an explicit license/permission can be used
as a local CI input. The experiment must not overwrite the current Unicode/PUA
font path.

## Acceptance tests still required

1. Converter self-test and full-catalog conversion pass.
2. Compare representative Zawgyi strings with the selected Zawgyi font's
   rendered output, including pre-vowels, medials, stacked consonants, kinzi,
   upper/lower marks, asat, punctuation, Latin, and controller prompts.
3. Build a private RFNT copy from the actual game font; verify codepoint mapping,
   glyph metrics, atlas capacity, and all RFNT pointers.
4. Rebuild one real MSBT with converted text and prove strict read-back while
   retaining every control tag.
5. Package a LayeredFS test mod and verify on the actual game/device.

Until all five gates pass, this is only a conversion probe—not a working
localized font or LayeredFS mod.
