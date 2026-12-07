# BOTW 1.9.0 — ZN RAM Donor integration gate

Status: **research complete; production allocator routing is not implemented**.

This note separates three things that must not be conflated:

1. BOTW's native allocator and guest heap.
2. Strata's shared-region / XPC transport.
3. An allocator adapter that actually returns Donor-backed pointers to BOTW.

## Verified BOTW allocator facts

- The BOTW 1.9.0 profile is `01007EF00011E000`, package `v1114112`, SDK 20.5.22.
- The matching main and SDK NSO modules were extracted and their Build IDs checked by the dedicated audit workflow.
- BOTW creates a 32 MiB backing block with `nn::os::AllocateMemoryBlock` and initializes `nn::mem::StandardAllocator` over that block.
- The SDK implementation uses its process-global `MemoryHeapManager` free list. The backing block therefore belongs to the guest's managed heap; it is not already a Donor mapping.
- The `StandardAllocator` family includes Initialize, Allocate(size), Allocate(size, alignment), Free, Reallocate, and Finalize. All of these lifetime paths must be covered before the backing arena can be changed.
- The existing `dm/host/hle_uemalloc.c` is an Unreal Engine adapter. BOTW uses Nintendo EPD's engine and does not match that adapter.

## Verified Strata transport boundary

Strata's `LiveProcess/StrataRAMDonorTest.h` defines `ZNDonorGuestBridgeV1`, but its own comment explicitly scopes it to an **opt-in diagnostic endpoint**. It is not yet the always-on production channel and is not an NxNative allocator adapter.

The Strata Host implementation can create an App Group-backed shared region, and the diagnostic test can map, acknowledge, unmap, and release it. That proves the transport/lifecycle path; it does not prove BOTW can allocate from it.

The NxNative BOTW branch currently has no `ZNDonorGuestBridgeV1`, `ZNDonor`, or `donor_alloc` implementation. Therefore there is not yet a production Guest endpoint for BOTW to request and own a Donor region.

## Safe implementation gates

Do not redirect BOTW's `SetHeapSize`, `AllocateMemoryBlock`, alias memory, GPU/NVN pools, or arbitrary guest pointers to Donor memory.

A production adapter must not be enabled until all of the following are true:

1. Strata exposes a production, authenticated Guest endpoint to the NxNative process (not only the diagnostic endpoint).
2. NxNative can map the agreed App Group region in the same process/address space in which BOTW executes, and can verify its identity, size, alignment, and lifetime.
3. The adapter covers the complete StandardAllocator lifecycle, including realloc semantics, alignment, zeroing, and failure behavior.
4. Every pointer escaping to GPU/NVN, audio, DMA, kernel-backed mappings, or other guest subsystems is classified. Donor pointers must be rejected for unsupported consumers.
5. Disconnect, shutdown, and app lifecycle paths cannot unmap a region while any BOTW allocation remains live.
6. A synthetic allocator/lifetime test passes, followed by signed install and real iPhone 15 A16 gameplay tests. Diagnostics must report actual allocated bytes; a connected session or reserved region alone is not an allocation.

## Current conclusion

The safe next task is to implement and validate the production Strata Guest endpoint and NxNative transport client first. Only after that exists should the BOTW StandardAllocator adapter be implemented behind a default-off feature gate. Until then, BOTW Donor support must be reported as **not implemented**, not as connected or working.

The disk-cleanup workflow change in commit `e9b9a05` is independent of this allocator integration. Its successful SDK audit run does not change the implementation status above.
