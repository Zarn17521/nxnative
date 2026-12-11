# Skyward Sword HD — Myanmar Unicode Localization

Target game: The Legend of Zelda: Skyward Sword HD
Base title ID: `01002DA013484000`
Update title ID: `01002DA013484800`
Target device: iPhone 15 (A16)
Existing runtime profile: update 1.0.1 / package v65536, Docked Mode, render scale 1.0x, 60 FPS target, No-BC ASTC.

## Goal

Produce a complete, natural Burmese localization using Myanmar Unicode. Translation quality is a release requirement: correct spelling and orthography, faithful meaning, consistent terminology, and readable in-game presentation.

This branch starts from the existing `no-bc` runtime profile. Localization work must remain an overlay/tooling change where possible; do not alter the protected game profile or runtime settings merely to add text.

## Quality gates

1. **Asset discovery:** inspect the user's legally obtained game dump locally; identify message archives, message-table format, locale selection, font resources, glyph encoding, and control tags. Do not assume the format from the file extension or from another Zelda title.
2. **Unicode feasibility:** verify actual Myanmar glyph coverage and shaping in the game's renderer. UTF-8/UTF-16 encoding alone does not guarantee correct Myanmar rendering. Test stacked consonants, kinzi, medials, vowel signs, asat, punctuation, and mixed Latin/controller glyphs.
3. **Extraction:** preserve archive paths, message IDs, source text, control codes, placeholders, and ordering. Never rewrite IDs or strip runtime tags.
4. **Translation:** maintain a key-based catalog with source text, Burmese text, context, and review status. Use a consistent glossary for characters, places, items, abilities, quests, and UI terms.
5. **Proofreading:** perform a separate Burmese spelling/grammar pass and a meaning/context pass. Flag ambiguous lines rather than guessing.
6. **In-game QA:** verify glyph shaping, line breaks, text-box fit, menus, dialogue, quest descriptions, item names, and controller prompts on device.

## Initial Myanmar Unicode test set

Use original test strings, not extracted game dialogue:

- မြန်မာစာ
- ကောင်းကင်
- ကြိုးစားပါ
- ကျေးဇူးတင်ပါတယ်
- မြှား၊ ဓား၊ ဒိုင်း
- ကင်ဇီ၊ ဗျည်းတွဲ၊ သရ/အသတ် စမ်းသပ်မှု

The test must include combining marks and stacked forms at the game's real font size and UI scale.

## Repository and data rules

- Keep copyrighted game archives, extracted RomFS files, Nintendo fonts, and other proprietary assets out of Git.
- Commit only original tools, documentation, and translation material that is appropriate to distribute.
- Keep user-provided game data local/private; do not ask the user to publish it.
- Do not claim the font pipeline, full translation, IPA, or iPhone runtime is complete until each has been built and tested.

## Current status

- RomFS deep scan verified in GitHub Actions run [#23](https://github.com/Zarn17521/nxnative/actions/runs/48392857248): 8,103 English `en_US` records (7,009 nonblank and 1,094 blank), 1,624 MSBT files, and no scan/probe errors.
- **All 7,009 / 7,009 nonblank source strings now have Myanmar Unicode draft entries (100.00%).**
- Latest merge + strict source-integrity validation passed in [Actions run](https://github.com/Zarn17521/nxnative/actions/runs/48891212307). The merged artifact is [Skyward-Sword-HD-Myanmar-Merged-Draft](https://github.com/Zarn17521/nxnative/actions/runs/48891212307/artifacts/16577980136).
- Validation result: **0 errors, 0 duplicate/unmatched catalog problems**. It confirms source file/index, labels, raw bytes, control-tag order, and placeholders for all 7,009 rows.
- The validator reports **3,130 warnings**: 3,055 line-break-count differences requiring text-box review, and 75 entries with no Myanmar code point. Some are expected icon-only or font-test strings, but all 75 still need individual review to distinguish intentional Latin/controller labels from untranslated text.
- The 7,009 entries are a complete draft catalog, **not yet a linguistically proofread release**. Translation meaning, spelling, terminology consistency, line wrapping, and context still need a separate review pass.
- **No localized game assets or IPA have been produced.** A strict per-MSBT rebuild prototype now exists at `dm/tools/skyward_myanmar_rebuild_msbt.py`; its synthetic UTF-16BE/control-tag round-trip self-test passes in [Actions run](https://github.com/Zarn17521/nxnative/actions/runs/48891696098). It has not yet been tested against a real game MSBT, and it does not rebuild SARC/U8/ARC archives or RomFS.
- Myanmar font coverage and shaping remain unverified in the actual game renderer. The shared-font generator currently creates Japanese/CJK/Korean stand-ins and Nintendo controller icons; it is not yet a Myanmar shaping solution.
- Next gates: review all 75 no-Myanmar warnings and the 3,055 line-wrap warnings; run the MSBT rebuild prototype against a real private game MSBT and verify byte/tag round-trip; implement a reversible SARC/U8/ARC replacement path; identify the actual font-loading path and test Myanmar shaping (stacked consonants, kinzi, medials, vowel signs, asat, punctuation, and mixed Latin/controller glyphs) before attempting the IPA build.
 
## Translation JSONL contract and validation

The translation working file must contain one JSON object per source row. Keep the
original source_file, string_index, labels, source_text, and raw_hex fields
unchanged, and add translation_text for the Burmese Unicode text. Do not translate
blank source rows. Preserve every ⟦CTRL:...⟧ and ⟦END:...⟧ token exactly and in
the same order.

Validate before any game-asset rebuild:

```sh
python3 dm/tools/skyward_myanmar_validate.py --self-test
python3 dm/tools/skyward_myanmar_validate.py \
  --source skyward-us-strings.jsonl \
  --translated skyward-us-myanmar.jsonl \
  --report skyward-translation-validation.json
```

The validator fails on missing/extra rows, changed labels or raw bytes, missing
translations (unless --allow-untranslated is explicitly used), changed control
tags, or changed formatting placeholders. It warns about changed line-break
counts and translations with no Myanmar Unicode characters. A successful
validation is a data-integrity gate only; it does not prove that the game's font
supports Myanmar shaping or that the translation is linguistically correct.


## Provisional terminology glossary

These are working terms for the first item-description review. They remain
provisional until checked against the in-game context and the Spanish/French
reference strings:

| English | Myanmar Unicode |
|---|---|
| Potion | ဆေးရည် |
| Hearts | နှလုံး |
| Stamina Gauge | သက်လုံဘား |
| Oxygen Gauge | အောက်ဆီဂျင်ဘား |
| Iron Bow | သံလေး |
| Bomb Bag | ဗုံးအိတ် |
| Piece of Heart | နှလုံးသားအပိုင်းအစ |

Use the same term consistently in item captions, menus, tutorials, and dialogue.
If a term has a lore-specific meaning, record that context before changing the
glossary.
