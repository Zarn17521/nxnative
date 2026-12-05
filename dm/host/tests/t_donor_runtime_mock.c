#include "../../include/zn_donor_contract.h"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MOCK_MAX_ALLOCS 32u
#define MOCK_DEFAULT_ALIGNMENT 16u

typedef struct {
    void *ptr;
    size_t size;
} mock_allocation;

static mock_allocation g_allocations[MOCK_MAX_ALLOCS];
static int g_started;
static int g_connected;

static int is_power_of_two(size_t n) {
    return n != 0 && (n & (n - 1)) == 0;
}

static size_t normalize_alignment(uint32_t requested) {
    if (requested == 0 || requested == 1) return MOCK_DEFAULT_ALIGNMENT;
    return (size_t)requested;
}

int zn_donor_runtime_startup(void) {
    g_started = 1;
    g_connected = 1;
    return ZN_DONOR_OK;
}

void zn_donor_runtime_shutdown(void) {
    for (size_t i = 0; i < MOCK_MAX_ALLOCS; ++i) {
        free(g_allocations[i].ptr);
        g_allocations[i].ptr = NULL;
        g_allocations[i].size = 0;
    }
    g_connected = 0;
    g_started = 0;
}

static int mock_is_owned(void *ptr, size_t *slot) {
    for (size_t i = 0; i < MOCK_MAX_ALLOCS; ++i) {
        if (g_allocations[i].ptr == ptr && ptr != NULL) {
            if (slot) *slot = i;
            return 1;
        }
    }
    return 0;
}

void *zn_donor_alloc(const ZNDonorAllocRequest *request) {
    if (!request || request->struct_size < ZN_DONOR_REQUEST_V1_MIN_SIZE ||
        request->size == 0) return NULL;
    if (!g_started || !g_connected) return NULL;
    if (request->allocation_type != ZN_DONOR_ALLOC_HOST_GENERAL) return NULL;
    if (request->lifetime_class == ZN_DONOR_LIFETIME_UNKNOWN) return NULL;

    size_t alignment = normalize_alignment(request->alignment);
    if (!is_power_of_two(alignment) || alignment < MOCK_DEFAULT_ALIGNMENT ||
        alignment > 65536u) return NULL;
    if (request->size > SIZE_MAX) return NULL;

    size_t slot = MOCK_MAX_ALLOCS;
    for (size_t i = 0; i < MOCK_MAX_ALLOCS; ++i) {
        if (!g_allocations[i].ptr) { slot = i; break; }
    }
    if (slot == MOCK_MAX_ALLOCS) return NULL;

    void *ptr = NULL;
    if (posix_memalign(&ptr, alignment, (size_t)request->size) != 0) return NULL;
    g_allocations[slot].ptr = ptr;
    g_allocations[slot].size = (size_t)request->size;
    return ptr;
}

int zn_donor_free(void *ptr) {
    if (!ptr) return ZN_DONOR_OK;
    size_t slot = 0;
    if (!mock_is_owned(ptr, &slot)) return ZN_DONOR_ERR_NOT_OWNED;
    free(g_allocations[slot].ptr);
    g_allocations[slot].ptr = NULL;
    g_allocations[slot].size = 0;
    return ZN_DONOR_OK;
}

int zn_donor_query_caps(ZNDonorCapabilities *caps) {
    if (!caps || caps->struct_size < ZN_DONOR_CAPS_V1_MIN_SIZE)
        return ZN_DONOR_ERR_INVALID_ARG;
    if (!g_started || !g_connected) return ZN_DONOR_ERR_NOT_READY;
    caps->protocol_version = ZN_DONOR_ABI_VERSION_1;
    caps->feature_flags = ZN_DONOR_FEAT_ALIGNED_POOL | ZN_DONOR_FEAT_TELEMETRY;
    caps->supported = 1;
    caps->max_region_bytes = 4u * 1024u * 1024u;
    caps->available_bytes = 4u * 1024u * 1024u;
    caps->min_alloc_bytes = 1;
    caps->max_alignment = 65536u;
    caps->_reserved = 0;
    return ZN_DONOR_OK;
}

/* Test-only transport loss: production disconnect handling is not exercised here. */
static void mock_disconnect(void) { g_connected = 0; }

static ZNDonorAllocRequest request_for(uint64_t size, uint32_t alignment,
                                       uint32_t type, uint32_t lifetime) {
    ZNDonorAllocRequest r;
    memset(&r, 0, sizeof r);
    r.struct_size = sizeof r;
    r.size = size;
    r.alignment = alignment;
    r.allocation_type = type;
    r.lifetime_class = lifetime;
    return r;
}

int main(void) {
    assert(zn_donor_runtime_startup() == ZN_DONOR_OK);

    ZNDonorCapabilities caps;
    memset(&caps, 0, sizeof caps);
    caps.struct_size = sizeof caps;
    assert(zn_donor_query_caps(&caps) == ZN_DONOR_OK);
    assert(caps.supported == 1);
    assert(caps.protocol_version == ZN_DONOR_ABI_VERSION_1);

    ZNDonorCapabilities short_caps;
    memset(&short_caps, 0, sizeof short_caps);
    short_caps.struct_size = sizeof short_caps - 1;
    assert(zn_donor_query_caps(&short_caps) == ZN_DONOR_ERR_INVALID_ARG);
    assert(zn_donor_query_caps(NULL) == ZN_DONOR_ERR_INVALID_ARG);

    ZNDonorAllocRequest r = request_for(4096, 0, ZN_DONOR_ALLOC_HOST_GENERAL,
                                        ZN_DONOR_LIFETIME_MEDIUM);
    void *p = zn_donor_alloc(&r);
    assert(p && ((uintptr_t)p % MOCK_DEFAULT_ALIGNMENT) == 0);
    memset(p, 0xA5, (size_t)r.size);
    assert(zn_donor_free(p) == ZN_DONOR_OK);
    assert(zn_donor_free(p) == ZN_DONOR_ERR_NOT_OWNED);
    assert(zn_donor_free(NULL) == ZN_DONOR_OK);

    r = request_for(8192, 256, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_LONG);
    p = zn_donor_alloc(&r);
    assert(p && ((uintptr_t)p % 256u) == 0);
    assert(zn_donor_free(p) == ZN_DONOR_OK);

    r = request_for(1024, 1, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_SHORT);
    p = zn_donor_alloc(&r);
    assert(p && ((uintptr_t)p % MOCK_DEFAULT_ALIGNMENT) == 0);
    assert(zn_donor_free(p) == ZN_DONOR_OK);

    r = request_for(1024, 3, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_MEDIUM);
    assert(zn_donor_alloc(&r) == NULL);
    r.alignment = 131072;
    assert(zn_donor_alloc(&r) == NULL);
    r = request_for(0, 16, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_MEDIUM);
    assert(zn_donor_alloc(&r) == NULL);
    r = request_for(1024, 16, ZN_DONOR_ALLOC_GUEST_HEAP, ZN_DONOR_LIFETIME_MEDIUM);
    assert(zn_donor_alloc(&r) == NULL);
    r.allocation_type = ZN_DONOR_ALLOC_GPU_RESOURCE;
    assert(zn_donor_alloc(&r) == NULL);
    r = request_for(1024, 16, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_UNKNOWN);
    assert(zn_donor_alloc(&r) == NULL);
    r.struct_size = sizeof r - 1;
    assert(zn_donor_alloc(&r) == NULL);
    assert(zn_donor_alloc(NULL) == NULL);

    /* Native fallback is caller-owned and must never be passed to donor_free. */
    r = request_for(2048, 3, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_MEDIUM);
    void *native = malloc((size_t)r.size);
    assert(native);
    assert(zn_donor_free(native) == ZN_DONOR_ERR_NOT_OWNED);
    free(native);

    mock_disconnect();
    assert(zn_donor_query_caps(&caps) == ZN_DONOR_ERR_NOT_READY);
    r = request_for(4096, 16, ZN_DONOR_ALLOC_HOST_GENERAL, ZN_DONOR_LIFETIME_MEDIUM);
    assert(zn_donor_alloc(&r) == NULL);

    zn_donor_runtime_shutdown();
    assert(zn_donor_query_caps(&caps) == ZN_DONOR_ERR_NOT_READY);
    puts("Donor mock runtime: request validation, alignment, ownership, fallback boundary, disconnect and cleanup passed");
    return 0;
}
