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

- Deep RomFS scan and locale extraction passed in [Actions run #48944939312](https://github.com/Zarn17521/nxnative/actions/runs/48944939312): 1,624 MSBT files discovered/probed, 8,103 US English records, 84 private locale MSBT binaries extracted, and no archive or MSBT probe errors.
- **Batch MSBT rebuild and strict read-back passed:** 82 locale MSBT files rebuilt privately; 7,823 source strings checked; all 7,009 nonblank translated strings applied; 2,314,704 rebuilt bytes. The report recorded `private_outputs_only: true`. This is not a complete RomFS repack.
- **Translation catalog integrity:** 7,009 / 7,009 nonblank source strings have Myanmar Unicode draft entries. The validator reports 0 errors and 3,130 warnings (including line-break-count differences and rows without Myanmar characters). These warnings still require review.
- **Font inventory:** 30 `.brfnt` RFNT candidates were identified. They include locale-specific Latin/CJK/Korean fonts, but the metadata scan does not establish Myanmar glyph coverage or shaping support.
- Existing `make_shared_fonts.py` generates Japanese/CJK/Korean stand-ins plus Nintendo controller-icon glyphs. Its character sets do not include Myanmar. It is not yet a Myanmar font solution.
- **RFNT structure investigation:** the existing metadata artifact lists 30 `.brfnt` files. The sampled headers consistently begin `RFNT FEFF 0104`, with a 16-byte header; the declared file size matches the listed asset size in the sampled inventory. The section-count field varies by asset (for example, US English normal font `0009`, Japanese normal font `000A`, Korean normal font `000E`, and the large Simplified Chinese normal font `0027`), so the parser must honor each file's own count rather than assuming a fixed value. This confirms the container family, not glyph coverage or Myanmar shaping. A private `skyward_rfnt_inspect.py` parser and workflow step now extract RFNT files only to the ephemeral runner and report section tags/sizes (including expected sections such as `FINF`, `TGLP`, `CWDH`, `CMAP`) without uploading font binaries. The new structural report has not yet been produced by a post-change RomFS workflow run; CI syntax/self-test validation passed.
- **Myanmar rendering is not verified.** UTF-8/UTF-16 encoding and presence of individual glyphs are insufficient: the game renderer must correctly shape stacked consonants, kinzi, medials, vowel signs, asat, punctuation, and mixed Latin/controller text. Do not substitute a CJK/Korean font or alter the protected runtime profile as a shortcut.
- **No localized RomFS/IPA has been produced.** The next engineering gate is to identify a redistributable Myanmar Unicode font source, verify its required codepoint coverage and shaping behavior, and determine a compatible conversion/integration path for the game's RFNT font resources. Then run the original Myanmar renderer test strings through the actual game font pipeline before repacking.
- The 7,009 entries remain a complete draft catalog, **not a linguistically proofread release**. Meaning, spelling, terminology consistency, line wrapping, and in-game context still need review.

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


## Proper-name style rule

Keep character names and named places (cities, islands, regions, temples, and other locations) in their original English spelling. Do not transliterate those proper names into Burmese; translate the surrounding sentence naturally. Apply this consistently across dialogue, item descriptions, maps, and UI text.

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
