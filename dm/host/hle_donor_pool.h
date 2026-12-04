#ifndef DM_HLE_DONOR_POOL_H
#define DM_HLE_DONOR_POOL_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct dm_donor_pool dm_donor_pool;

typedef struct {
    size_t region_bytes;
    size_t allocated_bytes;
    size_t free_bytes;
    size_t largest_free_block;
    size_t high_water_bytes;
    size_t allocation_count;
} dm_donor_pool_stats;

// region is an already mapped, caller-owned shared region. The pool does not
// map/unmap it, zero it, or extend its lifetime. Keep it mapped until destroy.
dm_donor_pool *dm_donor_pool_create(void *region, size_t region_size, size_t minimum_alignment);
void *dm_donor_pool_alloc(dm_donor_pool *pool, size_t size, size_t alignment);
int dm_donor_pool_free(dm_donor_pool *pool, void *address);
int dm_donor_pool_owns(dm_donor_pool *pool, const void *address, size_t size);
size_t dm_donor_pool_allocation_size(dm_donor_pool *pool, const void *address);
int dm_donor_pool_get_stats(dm_donor_pool *pool, dm_donor_pool_stats *stats);
// Fails while any allocations remain. Call only after all allocator users are quiescent; it never unmaps the caller's region.
int dm_donor_pool_destroy(dm_donor_pool *pool);

#ifdef __cplusplus
}
#endif
#endif
