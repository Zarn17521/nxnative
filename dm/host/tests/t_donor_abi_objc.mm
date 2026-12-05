#include "zn_donor_contract.h"

#if defined(__cplusplus)
#define ZN_STATIC_ASSERT(c, m) static_assert((c), m)
#else
#define ZN_STATIC_ASSERT(c, m) _Static_assert((c), m)
#endif

ZN_STATIC_ASSERT(sizeof(void *) == 8u, "ABI tests require a 64-bit target");
ZN_STATIC_ASSERT(sizeof(ZNDonorCapabilities) == 48u, "capabilities size");
ZN_STATIC_ASSERT(sizeof(ZNDonorAllocRequest) == 24u, "request size");
ZN_STATIC_ASSERT(offsetof(ZNDonorCapabilities, _reserved) == 44u, "caps tail offset");
ZN_STATIC_ASSERT(offsetof(ZNDonorAllocRequest, size) == 16u, "request size offset");
ZN_STATIC_ASSERT(ZN_DONOR_CAPS_V1_MIN_SIZE == 48u, "caps V1 minimum size");
ZN_STATIC_ASSERT(ZN_DONOR_REQUEST_V1_MIN_SIZE == 24u, "request V1 minimum size");

/* Exercise Objective-C++ parsing without requiring Foundation or an ObjC runtime link. */
@protocol ZNDonorABICompileProbe
- (int)startupStatus;
@end

int (*zn_donor_objcxx_startup_probe)(void) = &zn_donor_runtime_startup;
int main() { return zn_donor_objcxx_startup_probe == nullptr ? 1 : 0; }
