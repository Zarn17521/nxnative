# Link's Awakening v1.0.1 — A16 port work plan

Target: The Legend of Zelda: Link's Awakening (Switch), title ID `01006BB00C6F0000`, update v1.0.1 (`v65536`), iPhone 15 / A16, NxNative No-BC.

This branch is an isolated preparation branch. It does not change the existing `no-bc` branch and does not claim that a v1.0.1 IPA or any game patch has been validated.

## Verified repository baseline

- The current `no-bc` game profile at `dm/games/01006BB00C6F0000/game.tsv` is explicitly registered for update v1.1.0 (`v131072`).
- Its `main` build ID is `909e904af78ac1b8deefe97ab2ccdb51`; the other registered modules are also specific to v1.1.0.
- The current full-IPA workflow downloads update `v131072`, requires the `no-bc` branch, and invokes the build with `--package v131072`. It is not a v1.0.1 workflow.
- The existing game profile says gameplay already runs at the game's native 60 fps; event cutscenes intentionally run at 30 fps. The current registered patch addresses a PhysX completion-task lifetime race, not a frame-rate unlock.
- LASRecomp publishes a v1.0.1 address header. Its frame-step, dynamic-resolution, and tilt-shift initialization addresses are useful audit leads, but they are not proof that a given NSP has matching executable bytes.

## Required v1.0.1 validation before a profile or patch is registered

1. Obtain the exact owned base NSP and v1.0.1 update NSP (`v65536`).
2. Extract the actual ExeFS modules and record each module's build ID and SHA-256.
3. Compare the v1.0.1 main module against every proposed instruction site, including the original instruction word and surrounding function. Abort on any mismatch.
4. Identify the v1.0.1 module build IDs and register a separate version entry only after the binary identity and all required module versions are known.
5. Re-run shader split and rendering checks for the v1.0.1 RomFS. Do not reuse v1.1.0 shader tables merely because the title ID is the same.

## Feature status and acceptance gates

| Feature | Current status | Required acceptance test |
|---|---|---|
| Native 60 fps gameplay | Game already targets 60 fps in the registered v1.1.0 profile | Measure native game FPS in the same areas on v1.0.1; keep 30 fps event cutscenes if that is the game's intended pacing |
| FPS-drop reduction | Not implemented as a v1.0.1-specific change | Capture CPU/GPU timing, shader compile events, present waits and memory pressure in repeatable locations; optimize only the measured bottleneck |
| No Blur / No DOF | Not ported | Verify the tilt-shift/DOF parameter lifetime and postprocess behavior on v1.0.1; compare indoor, outdoor, and transition scenes |
| Strata Frame Generation 2x | Not integrated with this NxNative branch | Add the explicit Strata Metal 4 reserve/complete/native-completed guest bridge and validate synchronization, drawable lifetime, and fallback; never infer completion from unrelated command buffers |
| Render Scale 1x | Target setting; no scale change is made in this branch | Confirm the game and host both stay at 1x, including dynamic-resolution paths |
| RAM / thermal protection | Must remain enabled | Verify memory-pressure and thermal fallback remain active; no buffer-count or memory-limit increase without measurements |

## Frame Generation integration contract

Strata's Frame Generation implementation expects an explicit Metal 4 guest bridge for the Metal 4 path. The bridge symbols identified in Strata are:

- `StrataFrameGenMetal4Reserve`
- `StrataFrameGenMetal4Complete`
- `StrataFrameGenMetal4NativeCompleted`

The NxNative guest must call the bridge at the correct render/present lifecycle points and preserve GPU completion ordering. Until that integration exists and is tested on-device, the launcher may report that no compatible surface/bridge is available. Do not force interpolation through the ordinary `presentDrawable:` path.

## Performance test protocol

Record native FPS separately from generated/displayed FPS. On the iPhone 15's 60 Hz display, 2x frame generation does not produce 120 distinct physical refreshes. Test the same route with FG off and on, at 1x render scale, and record:

- native FPS and frame-time percentiles;
- CPU and GPU frame time;
- shader/pipeline compilation and cache misses;
- present wait duration and queued presents;
- app footprint, available memory, and memory warnings;
- thermal state and whether Strata falls back to native presentation.

Do not call the build stable until repeat runs pass the same route without a crash, missing effects, or sustained memory/thermal fallback.

## Safety rule

No executable patch offsets, replacement bytes, build IDs, or game-version metadata may be copied from v1.0.1 reference projects into NxNative without verifying them against the user's exact v1.0.1 modules. This branch is intentionally non-invasive until that evidence exists.
