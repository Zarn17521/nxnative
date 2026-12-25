# NxNative RAM Donor v2 XPC shmem integration audit

Date: 2026-12-26

Status: SOURCE AUDIT ONLY — no compile, Codemagic, IPA, or device PASS claim.

Branch: `codex/zn-universal-ram-donor-adapter`

## Current source findings

- `dm/ios/Sources/zn_donor_bridge.m` declares the guest-facing `DMZNRAMDonorGuestBridgeV1` protocol locally.
- The bridge creates an `NSXPCConnection` from the bootstrap `NSXPCListenerEndpoint` and assigns `remoteObjectInterface` using `interfaceWithProtocol:@protocol(DMZNRAMDonorGuestBridgeV1)`.
- The current v1 request returns an App Group relative path and byte count. NxNative opens/maps the file using `mmap(MAP_SHARED)`, then sends a guest-reported mapping acknowledgement.
- The isolated `DMZNXPCShmemEnvelope` in `zn_xpc_shmem_envelope.h/.m` uses `NSSecureCoding` and `NSXPCCoder` to encode/decode an `XPC_TYPE_SHMEM` object and checks the mapped length. It is not referenced by the production bridge.
- `dm/ios/project.yml` includes the `Sources` directory as an XcodeGen source path (excluding only Info.plist). This indicates the prototype files are in the source glob; it is not proof that the project compiles.
- No v2 transfer selector or per-selector `NSXPCInterface setClasses` allowlist is currently wired into the NxNative bridge.

## Integration requirements (do not implement by broad decoder bypass)

1. Keep the v1 protocol and file-backed mapping intact.
2. Add a versioned v2 transfer method whose argument/reply explicitly carries the typed envelope plus region ID, generation ID, and exact length.
3. Add a narrowly scoped secure-coding class allowlist to the exact selector and direction on the receiving `NSXPCInterface`. The receiving side must still validate the concrete wrapper class, `NSXPCCoder`, `XPC_TYPE_SHMEM`, length, and region generation.
4. Implement a real two-process test endpoint before connecting the production donor allocator.
5. For the full Provider → Library → NxNative path, test and record each XPC hop independently. A successful first hop must not be treated as proof of the second.
6. Preserve explicit unmap/release acknowledgement and quarantine ambiguous sessions. Never unmap a region while live allocator pointers may exist.
7. Only after Codemagic compilation and on-device IPC tests pass should v2 be enabled for production; otherwise negotiate v1 fallback.

## Acceptance evidence still missing

- XcodeGen project generation and Objective-C compilation.
- Real two-process NSXPC shmem round-trip on iOS.
- Secure-coding allowlist positive and negative tests.
- Provider-to-Library and Library-to-NxNative transfer/mapping evidence.
- Allocator attach/active and supported game allocation-path evidence.
- Device memory residency and Jetsam/stability observations.

This document records source inspection only. It does not alter runtime code or change the current v1 implementation status.
