# ZN Universal Donor — Source Audit and Contract

Status: design baseline / documentation only  
Target branch: `codex/zn-runtime-adapter-v1`  
Scope: document current boundaries and proposed v1 contract. This document does not change runtime behavior or source code.

## 1. Goals and non-goals

The Donor system is intended to be reusable by multiple host apps, emulators, and guest runtimes. The Universal Core owns transport, sessions, shared-region lifecycle, and common telemetry. Per-emulator behavior belongs in adapters and profiles.

Donor memory is shared/managed memory capacity, not additional physical device RAM. An adapter must not assume that routing an allocation to Donor increases the device's physical memory or jetsam budget.

Non-goals for this audit:
- Enabling guest-heap or GPU-resource allocations.
- Changing NxNative allocator behavior or guest-visible memory layout.
- Modifying Stable/Main, Build #318, Stage 1 Proof, or the `no-bc` branch.
- Implementing the proposed API in this documentation-only commit.

## 2. Current source inventory and responsibility mapping

### `zn_donor_bridge.m`

Current responsibilities to preserve in the generic bridge/core, subject to symbol-level verification during implementation:
- XPC connection, handshake, and peer/identity validation.
- Session and token lifecycle.
- Shared-memory region request, open/map, unmap, and release.
- Disconnect handling and cleanup.
- Runtime startup/shutdown coordination.
- Common transport and session telemetry.

NxNative-specific responsibilities to extract behind an adapter/profile boundary:
- Guest/app-specific bundle identity assumptions and bootstrap interpretation.
- NxNative smoke-test purpose and guest-specific log tags/prefixes.
- Emulator-specific allocation policy and allocation-type assumptions.
- Calls into NxNative-specific allocation hooks.

### `hle_donor_pool.c`

Reusable pool-engine responsibilities:
- Bounded arena/region bookkeeping.
- Alignment validation and aligned allocation.
- Allocation/free bookkeeping and ownership checks.
- Free-block coalescing/reclaim accounting.
- Thread-safety guards and pool statistics.

Responsibilities that must remain outside the generic pool:
- `g_heap`, `g_alias`, guest SVC mappings, or guest-visible memory structures.
- Emulator-specific allocation eligibility and lifetime assumptions.
- Emulator-native fallback allocator calls.

### `hle_donor_policy.h`

The current policy is profile-specific: `UE_GENERAL` is eligible while `GUEST_HEAP` and `GPU_RESOURCE` are rejected. This is not a universal policy and must not be silently promoted into the Universal Core. Preserve the safe denials as defaults; move positive eligibility rules into named adapter/profile policy.

### Layer boundary target

| Existing area / symbol | Target layer | Boundary |
|---|---|---|
| XPC protocol and connection | Universal Core | Emulator-independent transport |
| Handshake, identity, session/token | Universal Core | Generic peer/session model; identity supplied by host bootstrap |
| Region map/unmap/release | Universal Core | Shared-region lifecycle |
| Disconnect cleanup | Universal Core + Safety | Core owns cleanup; adapter receives lifecycle notification |
| `dm_donor_pool_create` | Reusable Pool Engine | Region setup and bounds |
| `dm_donor_pool_alloc` | Reusable Pool Engine | Aligned block allocation and accounting |
| `dm_donor_pool_free` | Reusable Pool Engine | Ownership validation, free and coalesce |
| `dm_zn_donor_policy_allows` | Allocation Router / profile | Extract emulator-specific eligibility |
| `dm_zn_donor_runtime_startup` | NxNative Adapter | Calls the SDK; must not own XPC details |
| `dm_zn_donor_alloc_typed` | NxNative Adapter → SDK | Converts NxNative request into the universal request |

This is a responsibility map, not a claim that all implementation code has already been moved. Exact function bodies and call sites must be rechecked immediately before each refactor.

## 3. Universal architecture responsibilities

1. **Universal Donor Core:** host bootstrap, generic session lifecycle, XPC transport, shared-region lifecycle, protocol negotiation, disconnect handling, and common telemetry.
2. **Adapter SDK:** stable C ABI for startup/shutdown, allocation/free, capability query, and lifecycle notifications. SDK hides XPC and shared-region implementation details.
3. **Allocation Router:** evaluates size, type, alignment, lifetime, runtime capabilities, and adapter profile. Generic classifications do not themselves grant eligibility.
4. **Fallback:** every failed/ineligible Donor allocation returns control to the caller's native allocator path. Free must dispatch by recorded ownership and must never guess the allocator.
5. **Safety:** validates bounds/alignment, serializes or atomically protects shared state, handles disconnect/reclaim, and never mutates guest heaps or GPU-owned resources.

## 4. Proposed v1 C contract (design draft)

The following is the proposed public shape for discussion and implementation planning. It is not yet an implemented header.

### 4.1 ABI and versioning rules

- Use fixed-width integer fields in public structs. Prefer `uint32_t supported` over C `bool` in the ABI to avoid cross-language/compiler layout ambiguity.
- Keep explicit reserved fields and initialize them to zero.
- `struct_size` is a size/versioning guard. A receiver must reject a struct smaller than the minimum v1 prefix it needs; it should accept a larger struct and ignore unknown trailing fields. Do not require exact equality with the receiver's `sizeof`.
- `protocol_version` identifies the wire/API contract. A v1 implementation accepts the supported v1 version and fails closed on an incompatible major version. Future negotiation rules must be explicit.
- Do not reorder or repurpose published fields or enum numeric values. Add new feature bits and append new enum values only.
- Shared-memory/XPC wire structs require separately defined fixed-width layout and packing rules; do not assume an in-process C ABI struct is automatically a safe wire format.

### 4.2 Feature flags and classifications

```c
#define ZN_DONOR_PROTOCOL_VERSION_1 1u

typedef enum {
    ZN_DONOR_FEAT_NONE         = 0u,
    ZN_DONOR_FEAT_SHARED_MEM   = 1u << 0,
    ZN_DONOR_FEAT_RECONNECT    = 1u << 1,
    ZN_DONOR_FEAT_TELEMETRY    = 1u << 2,
    ZN_DONOR_FEAT_ALIGNED_POOL = 1u << 3
} ZNDonorFeatureFlags;

typedef enum {
    ZN_DONOR_ALLOC_UNKNOWN      = 0,
    ZN_DONOR_ALLOC_HOST_GENERAL = 1,
    ZN_DONOR_ALLOC_CACHE        = 2,
    ZN_DONOR_ALLOC_TEMPORARY    = 3,
    ZN_DONOR_ALLOC_GUEST_HEAP   = 4,
    ZN_DONOR_ALLOC_GPU_RESOURCE = 5
} ZNDonorAllocationType;

typedef enum {
    ZN_DONOR_LIFETIME_UNKNOWN = 0,
    ZN_DONOR_LIFETIME_SHORT   = 1,
    ZN_DONOR_LIFETIME_MEDIUM  = 2,
    ZN_DONOR_LIFETIME_LONG    = 3
} ZNDonorLifetimeClass;
```

Allocation type and lifetime are classifications, not permissions. In particular, `GUEST_HEAP` and `GPU_RESOURCE` must be denied by the default router profile. A profile may only enable a class after its pointer visibility, ownership, lifetime, and teardown semantics have been proven safe.

### 4.3 Capabilities and allocation request

```c
typedef struct {
    uint32_t struct_size;
    uint32_t protocol_version;
    uint32_t feature_flags;
    uint32_t supported;          /* 0 = unavailable, 1 = available */
    uint64_t max_region_bytes;
    uint64_t available_bytes;    /* snapshot; may change immediately */
    uint64_t min_alloc_bytes;
    uint32_t max_alignment;
    uint32_t reserved0;
} ZNDonorCapabilities;

typedef struct {
    uint32_t struct_size;
    uint32_t alignment;          /* 0 = implementation default */
    uint32_t allocation_type;    /* ZNDonorAllocationType */
    uint32_t lifetime_class;     /* ZNDonorLifetimeClass */
    uint64_t size;
} ZNDonorAllocRequest;
```

Rules:
- Callers set `struct_size = sizeof(their struct)`. Receivers validate the minimum v1 prefix and ignore unknown trailing bytes.
- `supported` is a fixed-width 0/1 value. Capability values are a point-in-time snapshot, not a reservation or guarantee.
- `available_bytes` is advisory and can change between query and allocation; allocation must still handle capacity exhaustion.
- `alignment == 0` requests the implementation's documented default. Otherwise alignment must be a non-zero power of two and within advertised limits.
- Reject `NULL` requests, zero-sized requests, undersized structs, unknown enum values, overflow, invalid alignment, or unsupported protocol/features. The adapter then follows its native fallback path.
- Lifetime is a policy hint, not a promise that the Core will reclaim a live allocation at a particular time. Short-lived/high-churn requests may be denied by profile policy.

### 4.4 Proposed SDK entry points and result semantics

```c
int   zn_donor_runtime_startup(void);
void  zn_donor_runtime_shutdown(void);
void *zn_donor_alloc(const ZNDonorAllocRequest *request);
int   zn_donor_free(void *ptr);
int   zn_donor_query_caps(ZNDonorCapabilities *caps);
```

Required semantics:
- `zn_donor_alloc` returns a Donor-owned pointer on success and `NULL` for any unavailable/ineligible/failure case. The adapter is responsible for invoking the native allocator after `NULL`.
- `zn_donor_free(NULL)` is a successful no-op.
- `zn_donor_free(ptr)` releases only a pointer proven to belong to the Donor pool. A non-Donor/unknown pointer returns a defined error and must not be passed to the native allocator by the Core.
- The adapter/router must maintain unambiguous ownership metadata so native pointers are freed by the native allocator and Donor pointers by Donor. Never infer ownership from a failed free attempt.
- Startup failure is non-fatal to the host app; the adapter remains in native-fallback mode.
- Shutdown and disconnect must prevent new allocations, safely release/reclaim only resources whose ownership and lifetime are established, and avoid freeing memory still in use by a guest.

Before implementation, define stable status/error constants for startup, capability query, and free. Do not overload errno values or undocumented magic numbers.

## 5. Safety, ownership, and fallback invariants

- Never mutate `g_heap`, `g_alias`, guest SVC mappings, guest-visible pointers, or guest memory layout as part of the generic Donor integration.
- Default-deny guest heap and GPU-resource classifications.
- Donor and native allocator ownership must be tracked separately; free/realloc paths must not cross allocator boundaries.
- Bounds, integer-overflow, alignment, and region-lifetime checks are mandatory.
- Shared state must be safe under concurrent allocation/free and disconnect.
- On service unavailable, handshake failure, unsupported capability, policy denial, exhausted pool, or disconnect, allocation fails closed and the adapter uses its native allocator.
- Donor telemetry should distinguish requested bytes, active/allocated bytes, allocation failures, fallback counts/reasons, disconnects, and host footprint observations. Donor byte counts must not be presented as extra physical RAM.
- Device footprint/jetsam behavior remains governed by iOS; Donor integration must not claim to bypass OS memory limits.

## 6. Incremental implementation and validation plan

1. **Documentation-only audit commit:** add this file on `codex/zn-runtime-adapter-v1`; no source changes.
2. **Contract header proposal:** implement and review the public C header plus stable status codes and ABI tests.
3. **Universal Core extraction:** isolate generic session/transport/region lifecycle from guest-specific identity and policy.
4. **Reusable Pool + Router:** keep the pool generic; move eligibility into named adapter profiles.
5. **Safety and fallback:** prove pointer ownership, concurrency, disconnect cleanup, and native fallback.
6. **NxNative adapter integration:** connect existing NxNative startup/allocation hooks through the SDK without exposing XPC internals.
7. **CI and device validation:** run host tests, sanitizers, iOS compile/link, then device tests. Only after evidence supports it should another emulator adapter be onboarded.

Protected baselines/branches: Stable/Main, Build #318, Stage 1 Proof, and `no-bc` remain untouched. All work in this plan is limited to `codex/zn-runtime-adapter-v1`.
