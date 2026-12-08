# BOTW Full Myanmar Translation (Unicode)

Target: The Legend of Zelda: Breath of the Wild, Switch title ID `01007EF00011E000`, nxnative `no-bc` fork, iPhone 15 (A16).

## Scope

- Translate all player-visible text: dialogue, quest names/descriptions, item and equipment descriptions, menus, system prompts, tutorials, signs and loading/help text.
- Use Myanmar Unicode (not Zawgyi).
- Preserve message IDs, control tags, ruby/formatting tags, line breaks, choice order and timing.
- Do not redistribute Nintendo game data, extracted message archives, fonts, or copyrighted game assets. Keep user-owned extracted assets local/private and commit only original translation tables, tooling and documentation.

## Confirmed game format

BOTW text is stored in message archives inside locale-specific `content/Pack/Bootup_XXxx.pack` files. The common message format is MSBT; community tooling can represent it as MSYT/YAML. Switch message strings are UTF-16 little-endian. Text includes control tags for font, size, color, page breaks, choices and other game-specific behavior.

## Unicode implementation gates

UTF-16 storage alone does not prove that Myanmar will render correctly. Before translating the full game:

1. Inventory the target build's locale packs, message archive names, font resources and font-loading path.
2. Inspect the game's actual glyph coverage and renderer behavior for Myanmar Unicode code points.
3. Build a tiny private test overlay containing representative Myanmar text with combining marks, stacked consonants, kinzi, asat and punctuation.
4. Verify shaping, glyph coverage, line wrapping, dialogue pagination, choice labels and menu clipping in-game.
5. If the renderer cannot shape Myanmar, add a narrowly scoped text-layout/shaping solution or a tested glyph-atlas path. Do not assume that merely bundling a TTF enables shaping.
6. Only after the test passes, extract all message archives, create a stable key-based translation catalog, translate in batches, and repack the locale packs.
7. Validate message counts/IDs/control tags and compare untouched entries byte-for-byte where possible.
8. Build the No-BC IPA using the existing BOTW profile; do not change its memory, graphics, frame-step or ASTC settings as part of localization.

## Translation data rules

- Keep source text and translation text in a separate catalog keyed by archive + message ID.
- Preserve placeholders, controller glyph codes and all MSBT control instructions.
- Record translator notes for context-dependent names and terminology.
- Use a glossary consistently for locations, characters, items, abilities and quest terminology.
- Flag uncertain strings for review rather than inventing context.
- Store no NSP/NSZ/XCI, prod.keys, RomFS, original font files, or extracted copyrighted message packs in this repository.

## Build and device validation

The current project documents a Mac/Xcode 27.2 build prerequisite; the iPhone 15 A16 is a supported runtime target for BOTW on this fork, not a standalone IPA build environment. GitHub Actions can run repeatable validation/build steps only when the required source inputs, toolchain and legally owned game assets are supplied securely. Do not claim an installable IPA until the workflow produces it and a device test confirms the Myanmar sample renders correctly.

## Current status

- [x] Isolated work branch created from `no-bc`.
- [x] Confirmed BOTW profile and existing No-BC build path.
- [x] Documented MSBT locale-pack route and Unicode validation gates.
- [ ] Inspect the target RomFS font resources and actual Myanmar glyph coverage.
- [ ] Produce and test a minimal Myanmar Unicode font/text overlay.
- [ ] Build the full key-based translation catalog.
- [ ] Translate and QA all player-visible text.
- [ ] Repack, build IPA and verify on iPhone 15 A16.
