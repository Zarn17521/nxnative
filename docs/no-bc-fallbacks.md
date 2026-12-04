# The no-bc branch's fallbacks, for merging upstream

The `no-bc` branch runs games on a GPU without BC texture compression (the iPhone 15's A16: `supportsBCTextureCompression` is 0, working set 4 GB) and on the phone's other limits. Everything it adds on top of upstream is listed here: what it does, the files and hooks it touches, and the test that proves it. Where a count is given it is what the test printed on the Mac (Apple M1 Pro) after the 2026-12-04 merge of upstream `461381c8` (every native count below was read off that run; the forced no-BC counts are from the 2026-12-03 run), first recorded after the 2026-12-02 merge of upstream `7177eaf6` (`d882075e` moved no hook, `7177eaf6` moved the sparse conversion's `RED_ONCE` key from 183 to 188, and the 2026-12-03 merge of `767036e9` moved it again from 188 to 190: 23 `no-bc:` lines; the 2026-12-04 merge of `461381c8` moved only the BC3 keep table's load, see section 1) and the no-BC sparse work; a count marked "not recorded" was not read off a run for this page.

After a merge, work down [the checklist](#after-a-merge) at the end. The one file most upstream changes meet is `dm/gfx/nvn/nvn_mtl.m`; the sparse fallbacks keep their code in `dm/gfx/nvn/nvn_nobc_sparse.inc` and leave only hook lines in it, each marked `// no-bc:` (`grep -n "no-bc:" dm/gfx/nvn/nvn_mtl.m`).

All commands run from the repository root with `GAME=010040801A4C8000` (Blasphemous 2, any profile works); run the tests one `make` at a time. Forced no-BC on a Mac is `DM_TEST_NO_BC=1`.

## 1. BC textures stored without BC (ASTC 4x4, or decompressed)

- **What:** BC1, BC2 and BC3 are stored as ASTC 4x4 (one 16-byte block for one 16-byte or 8-byte BC block, transcoded on upload); BC4, BC5, BC6H, BC7 and every 3D texture are decompressed (R8, RG8, RGBA8, RGBA16F). `DM_NO_BC_ASTC=all|bc1|0` picks what is ASTC; a profile's optional `bc3_keep_rgba8.tsv` keeps listed BC3 textures RGBA8.
- **Files:** `dm/gfx/tex/nvn_bc2astc.{c,h}`, `bc2astc_core.h`, `bc2astc_body.inc`, `bc2astc_msl.h` (the transcoder, one algorithm for the CPU and the GPU kernel `bca`); `dm/gfx/tex/nvn_bcdec.{c,h}` with `dm/third_party/bcdec/` (the CPU decoder); `nvn_texkey.h`; `dm/gfx/nvn/nvn_mtl.h` (`mtl_no_bc`, `mtl_no_bc_astc_mode`); `dm/ios/tools/build_ipa.sh` (copies `bc3_keep_rgba8.tsv`).
- **Hooks in `nvn_mtl.m`:** `no_bc`, `astc_mode`, `bc_astc`, `bc_unpack`, the BC3 keep table (`keep_load`), `tex_desc` (the stored format), `pkg_upload_` (`astc` / `unp` / `gast` / `gdec`: the staging size `sto`, the deswizzle jobs, `nvn_deswz_gpu_encode_m4` with `sparse` after `mo`), `bca_pso` / `bcd_pso` and their dispatch in `up_flush`, `tex_zero_fill` (ASTC-aware: an all-zero ASTC block is invalid).
- **Tests:** `make -C dm/gfx/tex/tests run` (`t_bc2astc`; count not recorded; it needs ARM's `astcenc` binary: `ASTCENC=/path/to/astcenc`, default `astcenc` from PATH, and stops at its first decode without it); in `dm/gfx/tests`: `t_bc2astc_gpu` 22/0 (GPU output byte-identical to the CPU's), `t_astc_hw` (prints "hardware ASTC decode matches bcdec within 4 levels in every layout"), `t_up_order` (prints "up_flush order: ok").
- **Merging:** `attach` keeps our BC-stored-decompressed guard after `bcp_wrote(t, base, <base level>)` (upstream added the third argument). The queue `addResidencySet` lines are gone (upstream `83a74d7d`; `test_residency_naming.py`): do not bring them back. `copy_b2t` keeps our no-BC branches (ASTC transcode and decompress on the CPU from `[sb contents]`, then `return`) BEFORE upstream's misaligned-copy staging (`copy_buf_align`, `3fa4e26e`): the staging moves the source into a GPU-written arena slot the CPU cannot read yet. `copy_t2b` takes upstream's staging after our BC-readback refusal (red line 52). Upstream `04308104` mirrors BC render targets drawn through a `bcrt` shadow back to guest storage and tags them GPU-owned: it does not reach a BC texture stored as ASTC or decompressed (`bc_block_bytes` is 0 for those, so `bcrt_view` refuses and red line 78 drops the attachment as before). Upstream `e4f79bc5` (sibling programs, `DM_PROGRAMS`) moved the `c1_full.tsv` / `cb_extent.tsv` loading out of the shader-map load into `shmap_load_tables()`; our `keep_load` (the BC3 keep table, `DM_NO_BC_ASTC_KEEP_TABLE`) is the line right after `dm_programs_each(shmap_add_sibling_cb, NULL)` and reads only the running program's profile table; `t_shmap_warm` 96/0 covers the table loading it follows, sibling libraries included. Upstream `de89aa13` lets `tex_storage_ok` take sparse textures from their CPU backing, but only uncompressed ones with `DM_GAME_TEX_DIRTY_UPLOAD`: a BC sparse texture still reaches `nobc_sparse_guard`. The upload gate keeps `astc ? gast : (!unp || gdec)` and the GPU sparse gather gets our `!astc && !unp` beside upstream's `nvn_deswz_gpu_sparse_supported()`.

## 2. Compressed aliases, copies and render targets without BC

- **What:** compressed-alias pairs (`bcp`) are off (`bcp_on()` returns 0 under `no_bc()`: the compressed side is ASTC or decompressed); an ASTC source copied into a decompressed destination is converted (`copy_t2t_astc`); a BC texture is never attached as a render target (red line 78) and the CPU and `copy_t2b` readbacks of a GPU-written BC texture return zeros (red lines 51 and 52).
- **Files / hooks:** `nvn_mtl.m` only: `bcp_on`, the `no_bc()` copy branch before `copy_t2t_astc`, `attach` (the "render target in a compressed texture stored decompressed" guard), the CPU readback guards.
- **Tests:** `t_bc_alias` 92/0, `t_compressed_copy` 83/0, `t_copy_alias` 126/0, `t_alias_takeover` 48/0. Forced no-BC: `DM_TEST_NO_BC=1 ./t_bc_alias` fails 39 of 92 (25 older checks plus 14 of upstream's BC6H cubemap alias case, `a4efa1af`, which expects a BC6H pair that `bcp_on()` turns off) and `DM_TEST_NO_BC=1 ./t_compressed_copy` 15 of 83 (read off a run: the 3 old BC3 checks twice, plus 9 new BC1 / BC3 byte-exact checks of upstream's misaligned copies; the RGBA8 and RGB565 cases pass) **by design** (they assert BC3 storage and BC bytes); the other two pass.

## 3. The iOS app does not refuse a GPU without BC

- **What:** upstream's front end refuses such a device; this branch's `front_ios_device_check` (`dm/ios/Sources/main.m`) returns NULL. Cartouche marks a game as converted when the executable has `DM_NO_BC_ASTC` and no refusal: do not rename `DM_NO_BC_ASTC`.
- **Check (no test):** `grep -rn "has no BC texture formats\|supportsBCTextureCompression" dm` must show no refusal: only the `no_bc()` read in `nvn_mtl.m`, `nvn_sparse_probe.h` (it prints the flag), and the stale comments in `dm/gfx/tex/nvn_fmt_mtl.c` and `dm/gfx/tex/README.md`. Vulkan and GL games keep their warning.

## 4. Sparse textures without BC (`nvn_nobc_sparse.inc`)

Four fallbacks in one file, `dm/gfx/nvn/nvn_nobc_sparse.inc`, included by `nvn_mtl.m` just before `sparse_make`.

| Fallback | What it does | Entry points |
|---|---|---|
| Guard | A BC sparse texture is made whole without BC, where `pkg_upload_` converts it, unless it is the 1:1 case (`sparse_sync` would blit raw BC blocks into the stand-in's tiles). One `[RED]` line per format. | `nobc_sparse_guard`, called from `sparse_make` |
| 1:1 path | A 2D BC2 / BC3 texture the game writes (stored as ASTC 4x4) is a placement sparse texture at a 64 KB page, whose Metal tile (256x256 texels of 16-byte blocks; M1 Pro and A16 agree, `probe_sparse_tiles`) is NVN's. Each tile and tail level is converted with `nvn_bc2astc` before the blit. One log line when the first BC2 and the first BC3 take it. | `sp_bc_astc_1to1`, `nobc_sparse_made`, `nobc_bc_to_astc` (called from `sp_tile`) |
| Budget | One running total of the sparse-pool textures made whole (stored-format bytes; a holder object on the `MTLTexture` gives them back) and the placement heaps made for sparse tiles (never released yet). A heap that would pass the budget, or on iOS one that leaves the process less than twice the heap plus 256 MB of `os_proc_available_memory()` (read at each heap), is not made: `sp_slot` / `sp16_slot` give no tile, `RED_ONCE(144)` logs it, and the tile stays unmapped and reads 0. One of 16 MB or more that would pass the budget (`DM_NVN_SPARSE_WHOLE_MB`; a quarter of the working set, 1 GB on the A16) or half of `os_proc_available_memory()` (iOS only, read at each texture) is refused. | `whole_cap`, `whole_admit`, `whole_account`, `whole_size`, `nobc_refuse`, `nobc_heap_refuse`, `nobc_heap_made` |
| Placeholder | A refused texture gets an unmapped placement sparse texture of its size, levels and layers: it reads 0, takes no tiles, is never uploaded (looks are counted). It stays a placeholder for the session. | `sparse_placeholder`, `whole_noop` |
| Heap size | (Upstream `4d256070`, merged with `1dae211a`, now routes small GPU-written 2D sparse textures through the placement heaps and fixes them at 64 MB; ours is kept, same 64 MB on iOS, and differs only on a Mac.) The 2D placement heaps behind sparse tiles are 64 MB on iOS and 256 MB on a Mac (`DM_NVN_SPARSE_HEAP_MB`, 4 to 256, overrides; a test uses 16). A heap is reserved whole at its first tile and none is released yet. | `sp_heap_tiles` (`SP_HEAP_TILES`), in `nvn_mtl.m` |

- **Hooks left in `nvn_mtl.m`** (all marked `// no-bc:`; `sp_slot` and `sp16_slot` each call `nobc_heap_refuse` before the heap is made and `nobc_heap_made` after, and the two forward declarations sit after `SP_HEAP_TILES`): the `NvPkg::refused` and `NvSparse::bcastc` fields; the include; `nobc_sparse_guard` and `nobc_sparse_made` in `sparse_make`; two `nobc_bc_to_astc` calls in `sp_tile`; in `tex_mtl_`: the `refused` early return, `nobc_refuse` at the first upload of a packaged texture and at the GPU-texture path, `whole_account` after each, `nobc_whole_carry` on a re-upload; `g_red_once` (key 190: upstream's frame generation, `nvn_fg.inc`, took 183 in `55d32282` and 188 by `767036e9`, and `nvn_mtl.m` took 189; `t_framegen` checks key 188; the table is 191 long).
- **Tests** (none is in `make run`; run by hand in `dm/gfx/tests`; forced no-BC and the budget are set inside the first two):
  - `make sparse_bc_astc && ./sparse_bc_astc`: 48/0 (the 1:1 path: tiles and tail equal the conversion, unmap and finalize release).
  - `make cap_sparse_whole && ./cap_sparse_whole`: 66/0 (the budget, placeholders for 2D, 2D array and 3D, no-ops on a refused texture, release).
  - `make t_sparse_tiles && ./t_sparse_tiles`: 4391/0 native; `DM_TEST_NO_BC=1 ./t_sparse_tiles`: 4357/0, with the BC1 and BC6H volumes skipped (`whole_volume_ok`). Upstream `08b2819f` replaced our bounded drain loop after the 3D Finalize with its `defer_drain_wait()`. Not in `make run`: it has taken a Mac down in the GPU driver when its 3D volumes were made whole (`DM_TEST_SPARSE_STRESS=1` is the opt-in).
  - `make sparse_heap_cap && ./sparse_heap_cap`: 29/0; the iOS headroom check is not covered by a test, a Mac has no `os_proc_available_memory` (the budget counts heaps: a 20 MB budget with 16 MB heaps refuses the second heap and a 16 MB whole texture; the 257th tile reads 0 without a crash; a freed tile is reused).
  - `t_sparse_copy` 76/0 and `t_sparse_pool_cache` 101/0 (the shared sparse pool code the merge touches).
- **Open:** BC1 / BC4 / BC5 (two Metal tiles per NVN tile), BC7 and BC6H (256 KB pages) are not mapped yet; they stay whole and capped.

## 5. Vulkan without BC

- **What:** a BC image is stored as ASTC or decompressed with the same decision and routines as the NVN layer; its buffer-to-image copies convert on the CPU (`copy_bc_to_image`). `DM_VK_LIB_SHADERS` splits a game's Vulkan shaders into several libraries at build time (a single link of thousands used 28 GB); Godot's SPIR-V is read from its shader cache (`dm/tools/smolv.py`, `dm/gfx/tools/vk_shaders.py`; Until Then).
- **Files:** `dm/gfx/vk/hle_vk.m` (`bc_store`, `copy_bc_to_image`, the refusal of `copy_i2b` of a BC image), `dm/gfx/tools/vk_shaders.py`, `dm/tools/smolv.py`.
- **Tests:** `t_vk_bc` 88/0 and `t_vk_libs` 27/0 in `dm/gfx/tests`; `python3 dm/tools/tests/test_vk_shaders.py`, `test_smolv.py`.
- **Library lookups:** every Vulkan shader function is found through `lib_of(name)` (the library of a split set), not `g_lib`: `vkCreateShaderModule`, `pipe_make` (vertex, geometry viewport, fragment `_d` variants) and, since the 2026-11-29 merge of upstream `613bc92e`, upstream's entry-point shaders (`shader_function`, the `si->entry[0]` fragment variant). A new upstream `g_lib newFunctionWithName` is a conflict with this: `grep -n "g_lib newFunctionWithName" dm/gfx/vk/hle_vk.m` must stay empty. `vk_shaders.py` keeps the Godot, UCFB and Hovercraft `.dtz` readers together with the split output.
- **Merging:** `hle_vk.m` `C_COPYB2I` computes `bpr` / `bpi` / `opt` in `buf_img_layout`; our `if (im->bcm) copy_bc_to_image(...)` goes after `blit()`; `C_COPYI2B` keeps our `im->bcm` refusal before `mem_buf`.

## 6. Memory-pressure response for the phone

- **What:** the app's memory warning, the system's memory-pressure source and a headroom watermark (every 30 frames) request a trim at the next submission: ghost table to 64 entries, view cache, shared textures, malloc relief. It runs beside upstream's own pressure response (`DM_NVN_MEM_PRESSURE`, idle-texture eviction); the two were never merged into one.
- **Files / hooks:** `nvn_mtl.m` (`mtl_mem_pressure_request`, `mtl_mem_pressure_tick`, `mem_trim_if_requested`, called from `mtl_sub_begin`), `nvn_obj.h` (declarations), `hle_nvn.c` (the tick, one line), `nvn_owner.{h,m}` (`own_ghost_limit_set_locked`, `own_ghost_enforce_locked`), `dm/ios/Sources/front_ios.m` (the memory-warning observer).
- **Tests:** `t_serial_owner` 225/0 (the ghost table cases; 217 before upstream `04308104` added its alias cases); the rest is device-only (a 38 minute Blasphemous 2 run showed 0 pressure events).

## 7. The phone as a motion controller

- **What:** CoreMotion feeds the six-axis sensor of the controller (`DM_MOTION`, on by default on iOS), hold both sticks 1 s to recenter.
- **Files:** `dm/host/dm_motion.h`, `dm/host/hle_hid.c` (`dm_phone_motion_set`), `dm/ios/Sources/DmGamepad.m` (`g_recenter_pad`, in `pads_merged`, `pads_slotted`, `dm_gamepad_inactive`, `dm_gamepad_reset`), `dm/games/settings.tsv`.
- **Merging:** upstream's motion code in `DmGamepad.m` (`cca33336`, `deviceMotionBody`) and its text in `docs/development.md` stay replaced by ours. Upstream's physical keyboard (`230a4668`) sits beside it: `publish` calls `recenter_buttons_locked()` before the keyboard axes, `recenter_buttons_locked` ORs `g_kbd_btn` (F + G held 1 s recenters too), and `dm_gamepad_inactive` / `dm_gamepad_reset` call `kbd_clear_locked()` together with our recenter reset.
- **Tests:** `make -C dm/host/tests GAME=<id> run` runs `t_phone_motion` (97/0) and `t_hid` (634/0); on this Mac `make run` stops at `t_audio`'s "device stall" check (real audio output), and `t_crash_diag` and `t_memstat` (dyld shared cache) fail one check each, all three on a clean upstream `main` too, so run `t_hid` and the tests after `t_audio` by hand; `python3 dm/tools/tests/test_launcher_settings.py` (29 tests; the iOS-only set is SHOW_FPS, TOUCH_HAPTICS, MENU_BUTTON, MOTION, ROTATION, VIEWPORT_CUSTOM, VIEWPORT_SCALE, VIEWPORT_X, VIEWPORT_Y).

## 8. The frame-rate override

- **What:** `DM_FPS` Auto / 30 (a Frame rate row for games whose profile sets `fps_cap=1`).
- **Files:** `nvn_mtl.m` (`mtl_fps_user`, `mtl_fps_set`, `mtl_fps_target`), `nvn_obj.h`, `dm/games/game.py` (`fps_cap`), `dm/games/settings.tsv`, `dm/tools/docs_patches.py`.
- **Tests:** `test_launcher_settings.py` (29 tests), `test_docs.py` (9).

## 9. Diagnostics

- `DM_PROBE_SPARSE=1` logs Metal's sparse tile shapes at startup (`dm/gfx/nvn/nvn_sparse_probe.h`; hook in `mtl_init_once`); the same table as the Mac binary `probe_sparse_tiles` (`make GAME=<id> probe_sparse_tiles && ./probe_sparse_tiles`).

## After a merge

1. `grep -n "no-bc:" dm/gfx/nvn/nvn_mtl.m` still lists every hook of section 4 (23 lines at the time of writing); `grep -c nobc_ dm/gfx/nvn/nvn_nobc_sparse.inc` is not zero.
2. The refusal grep of section 3.
3. `DM_GAME=010040801A4C8000 python3 dm/ios/tools/compile_check.py` (349 files, 0 failed), `python3 dm/tools/tests/test_docs.py`, `test_nsp_chain.py`, `test_env_switches.py`, `test_launcher_settings.py`.
4. Regenerate the tables after a conflict: `python3 dm/tools/docs_patches.py`, `python3 dm/tools/docs_symptoms.py`.
5. The tests with their counts above, native, one `make` at a time; then the forced no-BC ones. A new count is a change to explain, not to accept.
6. A new shader chain or profile input means full Mac and iOS shader rebuilds before a game run; `shader_pairs.tsv` of Nine Sols (a profile only this branch has) may need the new split's order (`build_ipa_from_nsp.py` stops with the difference).
