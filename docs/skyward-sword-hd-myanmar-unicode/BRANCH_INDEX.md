# Skyward Sword HD Myanmar Subtitles — Consolidated Translation Workspace

This branch consolidates the Skyward Sword HD Myanmar subtitle work found across the repository's Skyward-related branches.

## Branch

- Branch: `SSHD_MMSub_Translation`
- Starting point: `codex/skyward-myanmar-alias-gate-v1`
- Starting commit: `44dbad89e4817c7d4a64af12d2fc68528a9dd7ef`
- Purpose: translation catalog, MSBT extraction/rebuild, Myanmar Unicode/PUA mapping, RFNT font work, message-window layout, RomFS patching, audits, and build/test workflows in one place.

## Main work areas already included from the starting branch

- `docs/skyward-sword-hd-myanmar-unicode/`: Myanmar translation catalog and draft groups, glossary, translation data, and project notes.
- `dm/tools/skyward_msbt_*`: MSBT extraction and inspection.
- `dm/tools/skyward_myanmar_*`: translation draft validation, Myanmar PUA mapping/auditing, font atlas/build, MSBT rebuild, RomFS apply, and related probes.
- `dm/tools/skyward_rfnt_*`: RFNT inspection, Myanmar glyph coverage, expansion, reference and pointer audits.
- `dm/tools/skyward_message_window_*`: message-window layout probe/build/apply tools and layout manifest.
- `.github/workflows/Skyward_Sword_HD_Myanmar_*.yml`: Myanmar validation, shaping, RFNT, RomFS, and isolated Zawgyi conversion diagnostic workflows.

## Imported from other branches in this consolidation

| Source branch | Imported paths |
|---|---|
| `codex/skyward-sword-hd-myanmar-unicode` | `.github/workflows/Skyward_Sword_HD_Diagnostic_Compile_XLarge.yml` |
| `links-awakening-v101-a16` | `.github/workflows/skyward-sword-hd-full-ipa.yml` (Skyward IPA workflow only) |
| `no-bc` | message-window source probe, source assets archive, and fslog snapshot under `source-artifacts/` |

The original branches are left unchanged. Files were copied into this branch; this is not a merge of unrelated branch histories.

## Source artifact notes

- `source-artifacts/skyward-message-window-source-probe.json` records the source message-window layout probe.
- `source-artifacts/skyward-message-window-source-assets.zip` preserves the related source assets archive.
- `source-artifacts/skyward-fslog.tsv` is a diagnostic filesystem log snapshot. It is evidence for investigation, not a runtime patch.

## Important status / release gates

1. Translation catalog coverage and label matching do not prove translation quality. Review dialogue meaning, names, control tags, placeholders, and line breaks.
2. MSBT rebuild and strict read-back must pass against the exact target RomFS.
3. RFNT references must resolve to real matching game fonts. Diagnostic aliases are not proof of equivalent production fonts.
4. Verify Myanmar shaping and glyph placement in the actual iOS game. A successful offline atlas or font-structure audit is not device rendering proof.
5. Verify message-window layout and text clipping in-game.
6. Only produce/release a localized RomFS or IPA after all required audits pass. The included IPA workflow builds a **base No-BC IPA only** and explicitly says Myanmar translation is not applied. It is useful as an iOS packaging baseline, not as the final Myanmar-localized IPA workflow.

## Branches audited

The consolidation review checked all repository branches visible at the time:
- `backup/nxnative-pre-xpc-bridge`
- `codex/botw-myanmar-unicode`
- `codex/botw-native-donor-integration`
- `codex/skyward-font-alias-diagnostic`
- `codex/skyward-myanmar-alias-gate-v1`
- `codex/skyward-myanmar-message-window`
- `codex/skyward-sword-hd-myanmar-unicode`
- `codex/zn-donor-allocator-experiment`
- `codex/zn-donor-telemetry`
- `codex/zn-ram-donor-final`
- `codex/zn-runtime-adapter-v1`
- `codex/zn-universal-ram-donor-adapter`
- `links-awakening-v101-a16`
- `no-bc`

BOTW Myanmar files and unrelated RAM-donor / Link's Awakening implementation files were intentionally not copied into this Skyward Sword translation workspace. Skyward-specific files found in those branches were reviewed and included where relevant.

## Next recommended work

- Run the isolated Zawgyi conversion probe; this does not yet build a Zawgyi RFNT font.
- Fix the failing real-MSBT rebuild/read-back step in the RomFS workflow.
- Resolve the two remaining RFNT font references using exact archive/source evidence.
- Add source-to-translation context checks for the full catalog, preserving MSBT control tags.
- Run the font, message-window, RomFS and IPA workflows in sequence, then test on the iPhone.
