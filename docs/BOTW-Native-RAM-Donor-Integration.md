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
