#ifndef DM_ZN_DONOR_BRIDGE_H
#define DM_ZN_DONOR_BRIDGE_H

#ifdef __cplusplus
extern "C" {
#endif

// The smoke test validates XPC session, App Group mapping, map/release acknowledgements,
// and bounded pool behavior. The persistent pool can back supported Unreal Engine
// allocator paths through hle_uemalloc.c; unsupported game allocators and GPU heaps
// continue using their existing allocation paths.
void dm_zn_donor_startup_smoke_test(void);
void dm_zn_donor_runtime_startup(void);
void dm_zn_donor_runtime_shutdown(void);
void *dm_zn_donor_alloc(size_t size, size_t alignment);
void dm_zn_donor_free(void *address);
int dm_zn_donor_owns(const void *address);
size_t dm_zn_donor_allocation_size(const void *address);

#ifdef __cplusplus
}
#endif
#endif
