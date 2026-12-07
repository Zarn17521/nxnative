# BOTW Native RAM Donor Integration

Status: source audit in progress; no BOTW allocation path is routed to Donor yet.

Target: `01007EF00011E000` (Breath of the Wild, Switch).

## Confirmed source facts

- The `no-bc` branch's BOTW profile declares a 4 GiB guest reservation, a 256 MiB alias region, a 256 MiB stack region, and an app pool of `0xCD500000`. These are existing guest memory-layout parameters and must not be replaced with a Donor mapping.
- The BOTW profile identifies the Nintendo EPD engine (sead / agl / gsys / ksys, NintendoWare, Havok, NVN), not Unreal Engine.
- The existing `dm/host/hle_uemalloc.c` adapter is specifically for Unreal Engine's `FMallocBinned3`. It relies on UE-specific vtable layouts, allocator callbacks, and free/TLS-cache behavior. It is not a BOTW allocator adapter.
- The existing `dm/host/hle_stack_alloc.c` intercepts Nintendo SDK `AddressSpaceAllocator::AllocateSpace` only to identify stack-region allocations and place guest stacks. Non-stack allocators deliberately pass through to the SDK.
- The current `no-bc` branch does not contain the donor bridge sources (`zn_donor_bridge.m/.h`) or donor pool implementation used on the separate donor telemetry branch.
- The iOS project compiles generated host sources from `dm/host/Makefile` into `dm/ios/Gen/src`; adding an adapter requires both host build inclusion and iOS source/link integration.

## Safety constraints

1. Do not redirect `SetHeapSize`, the guest heap, alias region, app pool, GPU resources, or stack allocations to Donor.
2. Do not infer BOTW allocation/free callbacks from the UE adapter.
3. Do not publish a Donor allocation unless the adapter can prove the exact allocation family, alignment, lifetime, matching free/realloc behavior, and safe fallback.
4. Preserve the original BOTW allocator as the fallback for every unsupported or failed request.
5. Keep this work on a dedicated branch; do not change the `no-bc` baseline.

## Required evidence before enabling BOTW allocations

- Identify a BOTW-specific native allocator entry point from the exact BOTW executable/module version.
- Verify its allocation, zeroing, realloc/move, free, and shutdown semantics, including thread and pool ownership.
- Add a BOTW-only adapter with explicit allocation classification and ownership checks.
- Add host tests for size/alignment boundaries, realloc, free, double-free, disconnect, pressure fallback, and session shutdown.
- Build the iOS target and verify the donor bridge is actually linked into the produced app executable.
- On-device, show nonzero BOTW Donor allocation counters while the game is running; a connected XPC session or a nonzero mapped pool alone is not proof.

## Current decision

The existing source does not yet establish a safe BOTW heap allocation/free contract. Therefore this branch intentionally contains no production allocator redirection. The next source-audit step is to trace the BOTW SDK memory APIs and the guest heap implementation before implementing an adapter. This is a fail-closed checkpoint, not a completed Donor integration.

## Additional audit: guest memory is a fixed-address contract

The existing `dm/host/hle_svc.c` implementation confirms why a generic heap redirect is unsafe:

- `SetHeapSize` returns the single reserved `g_heap` base to the guest and changes only the accessible span with `mprotect`; shrinking calls `guest_release`, and regrowth may call `guest_zero`.
- The heap is part of one contiguous guest address-space reservation. Guest heap bounds checks, direct guest reads/writes, and the application-pool accounting all depend on that address range.
- `guest_release` has different semantics when `DM_GUEST_FILE` is enabled: it protects the range and punches sparse-file blocks; it does not transfer the storage to another allocator.
- The alias region is mapped/unmapped as a separate high-churn region (the source comments report Zelda workloads around 0.5 GB/s). It has its own page bitmap, zeroing, device-shared tracking, and release behavior.
- GPU-shared ranges are tracked separately because a Metal buffer may continue to own the old pages after guest unmap; reclaiming them prematurely can split CPU and GPU views.

Therefore, a Donor pointer cannot simply be substituted for a BOTW guest-heap pointer or be returned by `SetHeapSize`. Any future adapter must intercept a verified BOTW engine-owned allocation API above this guest address-space layer, and must prove that the corresponding consumer accepts non-guest addresses and that all realloc/free/device-sharing paths preserve ownership. Until that evidence exists, the only safe behavior is the existing guest allocator with Donor disabled for BOTW.

## Native allocator investigation (2026-12-07)

The BOTW profile and existing host hooks were inspected directly on `no-bc`.

### What the source does establish

- `dm/games/01007EF00011E000/game.tsv` identifies BOTW main build ID `cd57b23fa4bbad65803d9788c01821ee`, with SDK 20.5.22 and the EPD / sead / agl / gsys / ksys engine stack.
- The BOTW `patches.py` has build-specific hooks for VFR timing, render scale, screen aspect and UI layout. The only `allocate` match in its early VFR contract is a VFR clock initializer, not a memory allocator.
- The generic host allocator replacement `hle_uemalloc.c` installs only after the rewriter identifies an Unreal `FMallocBinned3` vtable and constructor. Its allocation functions use a host malloc zone and its ownership check explicitly excludes addresses inside the guest address-space block. This mechanism cannot identify or replace BOTW's Nintendo EPD allocator.
- `hle_stack_alloc.c` intercepts Nintendo SDK `AddressSpaceAllocator::AllocateSpace` only when the allocator instance is proven to own the guest stack region. All other instances call the original SDK implementation. It is not a general game-object allocator hook.
- The iOS project links generated host C sources from the Makefile compile graph; adding an isolated source file without proving its HLE registration and build inclusion would not create a functioning BOTW integration.

### Why no allocator patch is being guessed

The available source identifies the BOTW main build ID and contains other verified patches, but it does not yet provide a verified EPD allocator vtable, allocator instance, or matching allocate/free/reallocate entry points. A generic search term or a function named `allocate` is insufficient to establish ownership semantics. The exact BOTW main NSO / executable image must be examined against this build ID and its relocations, then every candidate call path must be traced to its free and move/realloc behavior.

### Next implementation gate

Before writing a production adapter, the audit must produce all of the following from the exact BOTW main image:

1. A uniquely identified allocator interface and its construction / installation path.
2. Exact allocation and deallocation call sites, with sizes, alignments, zeroing rules and error behavior.
3. Reallocation / move behavior and any thread-local caches or deferred frees.
4. Proof that the returned memory is used only by CPU-side EPD objects and is not passed to NVN / Metal as device-shared backing.
5. A fallback-preserving interception point that can be disabled at runtime and cannot return a Donor pointer after a session disconnect.

Until those facts are proven, the BOTW donor adapter remains disabled. This branch currently records an audit only; it does not yet change the executable, allocator, HUD, or IPA.


## Ordered delivery plan and current gates

The requested deliverable is a Donor-enabled **slim IPA shell only**. Do not package ROMFS, NSP, ExeFS, or other game data into that IPA. The previously edited IPA+ROMFS workflow is not the build path for this deliverable.

| Order | Work item | State | Exit condition |
|---|---|---|---|
| 1 | Audit BOTW guest heap, alias, stack and GPU memory ownership | Done (source audit) | Keep SetHeapSize / g_heap / alias mapping unchanged |
| 2 | Identify the exact BOTW EPD allocator in the matching executable | Blocked: executable required | Exact main image matches profile build ID `cd57b23fa4bbad65803d9788c01821ee`; unique allocation and free hooks identified |
| 3 | Trace allocate / free / realloc / move / alignment / zeroing / thread-cache semantics | Not started; depends on 2 | Documented call graph and tests for all ownership paths |
| 4 | Implement BOTW-only adapter with native fallback and runtime opt-in | Not started; depends on 3 | No donor pointer escapes after disconnect; all unknown/unsupported requests use original allocator |
| 5 | Add host tests and BOTW binary-signature validation | Not started; depends on 4 | Positive fixture plus negative/wrong-build fixtures; CI green |
| 6 | Integrate adapter with the existing ZN Donor bootstrap/session contract | Not started; depends on 4 | XPC handshake, map/release, disconnect and telemetry tests pass |
| 7 | Add truthful in-game HUD telemetry | Not started for this branch | Connected status separate from bytes actually allocated; no fake Donated RAM |
| 8 | Build a separate slim-IPA-only workflow | Blocked: exact IPA bytes and signing inputs required | Replaces only the compatible NxNative executable; preserves app metadata/resources and signs successfully |
| 9 | Install and test on iPhone 15 A16 | Not started | App launches, BOTW loads, donor allocations are nonzero, fallback/disconnect and memory-pressure tests pass |

### Required input to unblock steps 2–3

The profile's build ID is known, but the source repository does not contain BOTW's proprietary main executable. The supplied Google Drive URL identifies the slim IPA shell, which the user has said contains no game data; it therefore cannot supply the BOTW main image needed for allocator reverse engineering.

Provide the **matching BOTW 1.9.0 ExeFS `main.nso`** (or a legally obtained, user-supplied ExeFS/main executable package containing it) as an upload in this chat. The required build ID is `cd57b23fa4bbad65803d9788c01821ee`. Do not substitute a different update, a different region/build, the ROMFS image, or the slim IPA shell. The separate slim IPA file will also be needed as an upload if the Drive service account cannot retrieve it when the packaging stage begins.

### Packaging safety

The final IPA workflow must verify the input IPA's bundle identifier, executable name, architecture, minimum iOS version, entitlements and embedded provisioning profile before replacing anything. Replacing a signed executable invalidates the original code signature; the resulting app must be re-signed with compatible signing assets. If the required signing assets or matching bundle identity are unavailable, publish an unsigned build artifact only when explicitly requested, and do not label it installable.

### Current honest status

Steps 1 and the repository-side audit notes are complete. The adapter, donor-backed BOTW allocations, BOTW HUD telemetry, slim IPA artifact and device validation are **not complete**. No production allocator hook has been guessed or enabled. This is intentional: without the matching executable, writing offsets or selecting a C++ vtable would be unsafe.
