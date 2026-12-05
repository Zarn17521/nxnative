#include "zn_donor_contract.h"

#if defined(__cplusplus)
#define ZN_STATIC_ASSERT(c, m) static_assert((c), m)
#else
#define ZN_STATIC_ASSERT(c, m) _Static_assert((c), m)
#endif

ZN_STATIC_ASSERT(sizeof(void *) == 8u, "ABI tests require a 64-bit target");
ZN_STATIC_ASSERT(sizeof(ZNDonorCapabilities) == 48u, "capabilities size");
ZN_STATIC_ASSERT(sizeof(ZNDonorAllocRequest) == 24u, "request size");

ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, struct_size) == 0u, "caps.struct_size");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, protocol_version) == 4u, "caps.protocol_version");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, feature_flags) == 8u, "caps.feature_flags");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, supported) == 12u, "caps.supported");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, max_region_bytes) == 16u, "caps.max_region_bytes");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, available_bytes) == 24u, "caps.available_bytes");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, min_alloc_bytes) == 32u, "caps.min_alloc_bytes");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, max_alignment) == 40u, "caps.max_alignment");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, _reserved) == 44u, "caps._reserved");

ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, struct_size) == 0u, "request.struct_size");
ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, alignment) == 4u, "request.alignment");
ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, allocation_type) == 8u, "request.allocation_type");
ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, lifetime_class) == 12u, "request.lifetime_class");
ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, size) == 16u, "request.size");

ZN_STATIC_ASSERT(ZN_DONOR_CAPS_V1_MIN_SIZE == 48u, "caps V1 minimum size");
ZN_STATIC_ASSERT(ZN_DONOR_REQUEST_V1_MIN_SIZE == 24u, "request V1 minimum size");
ZN_STATIC_ASSERT(ZN_DONOR_ABI_VERSION_1 == 1u, "ABI version");

ZN_STATIC_ASSERT(ZN_DONOR_OK == 0, "status OK");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_INVALID_ARG == -1, "status invalid arg");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_UNSUPPORTED == -2, "status unsupported");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_NOT_READY == -3, "status not ready");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_NO_MEMORY == -4, "status no memory");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_NOT_OWNED == -5, "status not owned");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_BAD_ALIGNMENT == -6, "status bad alignment");
ZN_STATIC_ASSERT(ZN_DONOR_ERR_PROTOCOL == -7, "status protocol");

ZN_STATIC_ASSERT(ZN_DONOR_FEAT_NONE == 0u, "feature none");
ZN_STATIC_ASSERT(ZN_DONOR_FEAT_SHARED_MEM == 1u, "feature shared memory");
ZN_STATIC_ASSERT(ZN_DONOR_FEAT_RECONNECT == 2u, "feature reconnect");
ZN_STATIC_ASSERT(ZN_DONOR_FEAT_TELEMETRY == 4u, "feature telemetry");
ZN_STATIC_ASSERT(ZN_DONOR_FEAT_ALIGNED_POOL == 8u, "feature aligned pool");

ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_UNKNOWN == 0u, "allocation unknown");
ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_HOST_GENERAL == 1u, "allocation host");
ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_CACHE == 2u, "allocation cache");
ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_TEMPORARY == 3u, "allocation temporary");
ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_GUEST_HEAP == 4u, "allocation guest heap");
ZN_STATIC_ASSERT(ZN_DONOR_ALLOC_GPU_RESOURCE == 5u, "allocation GPU");

ZN_STATIC_ASSERT(ZN_DONOR_LIFETIME_UNKNOWN == 0u, "lifetime unknown");
ZN_STATIC_ASSERT(ZN_DONOR_LIFETIME_SHORT == 1u, "lifetime short");
ZN_STATIC_ASSERT(ZN_DONOR_LIFETIME_MEDIUM == 2u, "lifetime medium");
ZN_STATIC_ASSERT(ZN_DONOR_LIFETIME_LONG == 3u, "lifetime long");

#include <type_traits>
static_assert(std::is_same<decltype(&zn_donor_runtime_startup), int (*)(void)>::value,
              "startup declaration is visible with C-compatible signature");
static_assert(std::is_same<decltype(&zn_donor_runtime_shutdown), void (*)(void)>::value,
              "shutdown declaration is visible with C-compatible signature");
int main() { return 0; }
