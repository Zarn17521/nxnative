# ZN Universal Donor — production integration checkpoint

Date: 2026-12-06  
Target: `codex/zn-runtime-adapter-v1`  
Scope: cross-repository interface audit; no runtime behavior changes.

## Verified NxNative state

The NxNative adapter is already present on this branch:

- `dm/ios/Sources/main.m` calls `dm_zn_donor_runtime_startup()` before `dm_main()`, then drains the Unreal freed ring and calls `dm_zn_donor_runtime_shutdown()` after the host returns.
- `dm/host/hle_uemalloc.c` attempts typed Donor allocation for Unreal general-heap requests and keeps native malloc-zone fallback.
- `dm/ios/Sources/zn_donor_bridge.m` implements the guest-side persistent pool lifecycle, but obtains its bootstrap dynamically through `ZNLiveProcessDonorBootstrap.copyBootstrap`.
- If that provider is absent or returns no bootstrap, startup intentionally remains in native allocator fallback.
- The current policy only permits UE general-heap allocations from 64 KiB through 1 MiB, with explicit-free lifetime and bounded alignment. Guest heap and GPU resources remain denied. BOTW does not use this Unreal allocator hook and therefore does not receive Donor allocations through this adapter.

## Cross-repository blocker

The inspected Strata branch `codex/zn-ram-donor-hyperprocess-integration` contains:

- `LiveContainer/ZNMemoryDonorClient.swift`
- `LiveContainer/ZNMemoryHelperExtensionPoint.swift`
- `MemoryHelperExtension/MemoryHelper.swift`

That implementation is a diagnostic ExtensionKit client/helper pair. It launches the helper with `AppExtensionProcess`, communicates with `XPCSession`, and exchanges an `xpc_shmem` object for a 128 MiB shared-mapping proof.

It is **not wire-compatible** with the current NxNative bridge:

| Current NxNative bridge expects | Strata diagnostic helper currently provides |
|---|---|
| `NSXPCConnection` from an `NSXPCListenerEndpoint` | ExtensionKit `XPCSession` |
| `openDonorSessionForGuestBundleID` and versioned feature negotiation | `identify`, `allocate`, `verify`, `release` diagnostic operations |
| App Group relative region path under `Library/StrataDonor/Regions` | XPC shared-memory object (`xpc_shmem`) |
| Host-supplied `ZNLiveProcessDonorBootstrap.copyBootstrap` | No matching provider implementation found in the inspected branch |

Consequently, the presence of the Strata diagnostic helper does not currently satisfy NxNative's bootstrap contract. Without a provider, NxNative safely falls back and does not use the Donor pool.

## Integration decision required before production code

Do not paper over this mismatch by fabricating an `NSXPCListenerEndpoint`, returning a placeholder bootstrap, or treating the diagnostic 128 MiB allocation as production capacity.

The next implementation must choose and implement one end-to-end transport contract:

1. **ExtensionKit/XPCSession path (recommended starting point):** evolve the existing helper protocol into a versioned session/region API and add a narrow LiveProcess-facing bridge that NxNative can call. Preserve explicit map acknowledgement, unmap/release acknowledgement, disconnect handling, and native allocator fallback.
2. **NSXPC path:** add a real NSXPC listener/service and bootstrap endpoint on the Strata side, then implement the exact protocol and App Group backing-file lifecycle NxNative currently expects. This is a separate service implementation; the existing XPCSession helper cannot be treated as that service.

Whichever path is selected must be proven with a two-process device test before enabling persistent allocation.

## Required acceptance gates

1. Host/helper discovery and identity validation pass on the signed SideStore-installed build.
2. A versioned handshake rejects unsupported protocol versions and reports negotiated capabilities.
3. Both processes map the same bounded region and verify bidirectional read/write.
4. Guest mapping is acknowledged before the allocator publishes the pool.
5. Allocations are tracked by ownership; native and Donor free/realloc paths never cross.
6. Release occurs only after all Donor allocations are freed and the guest unmaps; disconnect retains live mappings until safe cleanup.
7. iPhone tests record host and helper footprints, available memory, pressure, and jetsam outcomes. Donor bytes are not described as extra physical RAM.

## Current status

- Header ABI matrix: PASS on Linux and macOS (workflow run #3).
- Isolated Runtime Contract Mock: PASS on Linux and macOS (workflow run #4).
- NxNative iOS compile/link checks: previously passed in the branch CI.
- Strata-to-NxNative production bootstrap/transport: **not implemented or verified**.
- Physical iPhone XPC/shared-mapping test: **not run**.

This checkpoint intentionally changes documentation only. It does not enable Donor allocation or alter BOTW/TOTK guest memory behavior.
