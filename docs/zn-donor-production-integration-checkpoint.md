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

## Cross-repository transport and bootstrap audit

The Strata build branch codex/zn-full-switch-ui-donor-merge at commit
11ee01f3eca5eb07ede15e01df08894cc123342f contains a production-shaped
NSXPC Host path in addition to the separate ExtensionKit diagnostic helper:

- MultitaskSupport/AppSceneViewController.m creates and retains an
  anonymous NSXPCListener for the selected guest when that guest's
  ZN_RAM_DONOR_APPS opt-in is enabled. It passes the listener endpoint,
  App Group ID, selected guest bundle ID, and opt-in flags through the
  LiveProcess extension request.
- LiveProcess/main.m defines ZNLiveProcessDonorBootstrap.copyBootstrap.
  It returns the endpoint, group, selected guest identity, protocol
  version, and enabled/test flags to the embedded NxNative runtime.
- LiveProcess/StrataRAMDonorTest.h declares ZNDonorGuestBridgeV1. Its
  session, region request, map confirmation, release, and close selectors
  match the protocol declared by dm/ios/Sources/zn_donor_bridge.m.
- The Host creates App Group backing files under
  Library/StrataDonor/Regions, which is the path expected by the
  NxNative guest bridge.

Therefore, the previous statement that Strata had no matching bootstrap or
that its only transport was ExtensionKit/XPCSession was outdated. The
ExtensionKit xpc_shmem proof is a separate diagnostic path; it is not the
NSXPC transport consumed by this NxNative bridge.

## Current integration boundary

The source-level contract now appears aligned across the inspected Strata
and NxNative branches, but this is not yet a device-verified production
integration. The next work is verification, not inventing a second transport:

1. Build/install Strata commit 11ee01f with the NxNative runtime-adapter
   revision and enable Donor for one selected guest.
2. Confirm the embedded LiveProcess receives the endpoint and that
   ZNLiveProcessDonorBootstrap.copyBootstrap returns a valid bootstrap.
3. Confirm the guest identity accepted by the Host equals the selected
   bundle ID, then complete the version-1 XPC handshake.
4. Verify the Host and Guest map the same backing file, exchange bytes,
   acknowledge map/unmap, and clean up the region.
5. Only after those pass, exercise the persistent 16 MiB pool and the
   existing Unreal allocator route on device.
6. Keep all other allocation classes on native fallback until each has
   a proven caller, pointer lifetime, realloc/free route, and device test.

Do not treat the separate 128 MiB ExtensionKit diagnostic allocation as
production capacity or proof of allocator use.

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
