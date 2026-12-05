#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ABI revision of this public in-process contract; protocol_version is negotiated separately. */
#define ZN_DONOR_ABI_VERSION_1 1u

#define ZN_DONOR_CAPS_V1_MIN_SIZE \
    ((uint32_t)sizeof(ZNDonorCapabilities))
#define ZN_DONOR_REQUEST_V1_MIN_SIZE \
    ((uint32_t)sizeof(ZNDonorAllocRequest))

typedef enum {
    ZN_DONOR_OK                =  0,
    ZN_DONOR_ERR_INVALID_ARG   = -1,
    ZN_DONOR_ERR_UNSUPPORTED   = -2,
    ZN_DONOR_ERR_NOT_READY     = -3,
    ZN_DONOR_ERR_NO_MEMORY     = -4,
    ZN_DONOR_ERR_NOT_OWNED     = -5,
    ZN_DONOR_ERR_BAD_ALIGNMENT = -6,
    ZN_DONOR_ERR_PROTOCOL      = -7
} ZNDonorStatus;

typedef enum {
    ZN_DONOR_FEAT_NONE         = 0u,
    ZN_DONOR_FEAT_SHARED_MEM   = 1u << 0,
    ZN_DONOR_FEAT_RECONNECT    = 1u << 1,
    ZN_DONOR_FEAT_TELEMETRY    = 1u << 2,
    ZN_DONOR_FEAT_ALIGNED_POOL = 1u << 3
} ZNDonorFeatureFlags;

typedef enum {
    ZN_DONOR_ALLOC_UNKNOWN      = 0u,
    ZN_DONOR_ALLOC_HOST_GENERAL = 1u,
    ZN_DONOR_ALLOC_CACHE        = 2u,
    ZN_DONOR_ALLOC_TEMPORARY    = 3u,
    ZN_DONOR_ALLOC_GUEST_HEAP   = 4u,
    ZN_DONOR_ALLOC_GPU_RESOURCE = 5u
} ZNDonorAllocationType;

typedef enum {
    ZN_DONOR_LIFETIME_UNKNOWN = 0u,
    ZN_DONOR_LIFETIME_SHORT   = 1u,
    ZN_DONOR_LIFETIME_MEDIUM  = 2u,
    ZN_DONOR_LIFETIME_LONG    = 3u
} ZNDonorLifetimeClass;

typedef struct {
    uint32_t struct_size;
    uint32_t protocol_version;
    uint32_t feature_flags;
    uint32_t supported;
    uint64_t max_region_bytes;
    uint64_t available_bytes;
    uint64_t min_alloc_bytes;
    uint32_t max_alignment;
    uint32_t _reserved;
} ZNDonorCapabilities;

typedef struct {
    uint32_t struct_size;
    uint32_t alignment;
    uint32_t allocation_type;
    uint32_t lifetime_class;
    uint64_t size;
} ZNDonorAllocRequest;

#if defined(__cplusplus)
static_assert(sizeof(ZNDonorCapabilities) == 48u, "ZNDonorCapabilities must be 48 bytes");
static_assert(sizeof(ZNDonorAllocRequest) == 24u, "ZNDonorAllocRequest must be 24 bytes");
#elif defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(ZNDonorCapabilities) == 48u, "ZNDonorCapabilities must be 48 bytes");
_Static_assert(sizeof(ZNDonorAllocRequest) == 24u, "ZNDonorAllocRequest must be 24 bytes");
#endif

/* available_bytes is an advisory snapshot, not a reservation. Lifetime is a policy hint.
 * struct_size must be >= the V1 minimum; larger future structs may append fields.
 * Enum classifications do not grant eligibility: guest heaps and GPU resources remain denied
 * unless a future policy explicitly opts them in. NULL from alloc means rejection/failure;
 * callers retain native-allocator fallback and must never mix pointer ownership domains.
 * These native structs are not a serialized XPC/shared-memory wire format.
 */
int   zn_donor_runtime_startup(void);
void  zn_donor_runtime_shutdown(void);
void *zn_donor_alloc(const ZNDonorAllocRequest *request);
int   zn_donor_free(void *ptr);
int   zn_donor_query_caps(ZNDonorCapabilities *caps);

#ifdef __cplusplus
}
#endif
