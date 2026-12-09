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

- Existing Skyward Sword HD profile inspected: `dm/games/01002DA013484000/`.
- Profile identifies update 1.0.1, package v65536, NVN, and includes `.brfnt` among stored file extensions.
- The profile README documents Mac testing only; iPhone 15 A16 gameplay remains unverified.
- **RomFS deep scan verified** in GitHub Actions run [#23](https://github.com/Zarn17521/nxnative/actions/runs/48392857248), commit `b26def09ca670a9bbf51aac63d44f024828d9e9c`.
- The scan extracted exactly **8,103 English `en_US` records** (7,009 nonblank and 1,094 blank) from `US/Object/en_US`; Spanish and French locale records are excluded.
- Scan summary: 1,624 MSBT files, 0 MSBT probe errors, 0 unparsed archives, and 0 scan errors. Candidate inventory: 2,744 text, 3 font, 997 layout, and 1,709 image candidates.
- This verifies archive/MSBT extraction and locale filtering only. Myanmar glyph coverage/shaping, line wrapping, and in-game rendering remain unverified.
- Draft action/UI glossary added at `docs/skyward-sword-hd-myanmar-unicode/action-ui-glossary.json`: 102 distinct English prompt strings mapped to Myanmar Unicode for the `001-Action.msbt` message family. It is a context-review draft, not an approved in-game translation; repeated English words may require different Burmese wording depending on context.
- Draft item/dowsing glossary added at `docs/skyward-sword-hd-myanmar-unicode/item-dowsing-and-inventory-draft.json`: 86 label-keyed Myanmar draft entries covering dowsing captions, flame names, menu labels, and inventory item names from `003-ItemGet.msbt`. This is not yet a complete 804-row MSBT translation file and requires source-key application, proofreading, and validator checks.
- First ItemGet description batch added at `docs/skyward-sword-hd-myanmar-unicode/itemget-000-029-draft.json`: 29 nonblank label-keyed translations from the opening `003-ItemGet.msbt` records. It preserves the visible control tokens and is still a draft; it has not yet been merged into the full source JSONL or passed the row-level validator.
- First complete action-prompt translation batch added at `docs/skyward-sword-hd-myanmar-unicode/translations/action-001-Action.my-MM.jsonl`: all **184 nonblank records** from `001-Action.msbt` have Myanmar Unicode draft translations; the 70 blank records are intentionally omitted from this translated-only batch. The batch still requires the repository validator and in-game context/proofreading review before asset injection.
- No complete game translation, translated game assets, or localized IPA have been produced.

## Next engineering step

Inspect a small, privately held sample of the Skyward Sword HD RomFS and enumerate candidate message/font resources. Determine the real message format and whether the current renderer can shape Myanmar Unicode before beginning bulk translation.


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
