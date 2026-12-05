#include "../hle_donor_pool.h"
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    dm_donor_pool *pool;
    unsigned id;
    unsigned successes;
} worker_args;

static void *worker(void *opaque) {
    worker_args *args = opaque;
    for (unsigned i = 0; i < 3000; i++) {
        size_t size = 16 + ((i * 37u + args->id * 101u) % 2048u);
        size_t alignment = (size_t)1 << (4 + ((i + args->id) % 5));
        uint8_t *p = dm_donor_pool_alloc(args->pool, size, alignment);
        if (!p) continue;
        if (((uintptr_t)p & (alignment - 1)) != 0) return &args->id;
        memset(p, (int)(args->id + 1), size);
        for (size_t j = 0; j < size; j++)
            if (p[j] != (uint8_t)(args->id + 1)) return &args->id;
        if (!dm_donor_pool_free(args->pool, p)) return &args->id;
        args->successes++;
    }
    return NULL;
}

int main(void) {
    // A fully occupied 16 KiB pool proves that separated free extents cannot
    // satisfy one larger allocation until the intervening blocks are returned.
    void *fragment_region = NULL;
    assert(posix_memalign(&fragment_region, 4096, 16u * 1024u) == 0);
    dm_donor_pool *fragment_pool = dm_donor_pool_create(fragment_region, 16u * 1024u, 16);
    assert(fragment_pool);
    assert(!dm_donor_pool_create(NULL, 4096, 16));
    assert(!dm_donor_pool_create(fragment_region, 4096, 3));
    assert(!dm_donor_pool_alloc(fragment_pool, 0, 16));
    assert(!dm_donor_pool_alloc(fragment_pool, 64, 3));
    assert(!dm_donor_pool_alloc(fragment_pool, SIZE_MAX, 16));
    assert(!dm_donor_pool_free(fragment_pool, (uint8_t *)fragment_region + 1));
    assert(!dm_donor_pool_free(fragment_pool, (uint8_t *)fragment_region + 16u * 1024u));

    void *parts[4];
    for (unsigned i = 0; i < 4; i++) {
        parts[i] = dm_donor_pool_alloc(fragment_pool, 4096, 4096);
        assert(parts[i]);
    }
    assert(!dm_donor_pool_alloc(fragment_pool, 1, 16));
    assert(dm_donor_pool_free(fragment_pool, parts[0]));
    assert(dm_donor_pool_free(fragment_pool, parts[2]));
    assert(!dm_donor_pool_alloc(fragment_pool, 6144, 4096));
    assert(dm_donor_pool_free(fragment_pool, parts[1]));
    assert(dm_donor_pool_free(fragment_pool, parts[3]));
    dm_donor_pool_stats stats;
    assert(dm_donor_pool_get_stats(fragment_pool, &stats));
    assert(stats.allocated_bytes == 0 && stats.free_bytes == stats.region_bytes);
    assert(stats.largest_free_block == stats.region_bytes);
    assert(!dm_donor_pool_free(fragment_pool, parts[0]));
    assert(dm_donor_pool_destroy(fragment_pool));
    free(fragment_region);

    void *region = NULL;
    assert(posix_memalign(&region, 4096, 4u * 1024u * 1024u) == 0);
    memset(region, 0xA5, 4u * 1024u * 1024u);
    dm_donor_pool *pool = dm_donor_pool_create(region, 4u * 1024u * 1024u, 16);
    assert(pool);
    void *aligned = dm_donor_pool_alloc(pool, 777, 256);
    assert(aligned && !((uintptr_t)aligned & 255));
    assert(dm_donor_pool_owns(pool, aligned, 777));
    assert(dm_donor_pool_allocation_size(pool, aligned) == 777);
    assert(dm_donor_pool_allocation_size(pool, (uint8_t *)aligned + 1) == 0);
    assert(!dm_donor_pool_owns(pool, aligned, 778));
    assert(!dm_donor_pool_owns(pool, (uint8_t *)aligned + 1, 1)); // only exact allocation starts are owned
    assert(!dm_donor_pool_destroy(pool)); // outstanding allocations keep the pool alive
    assert(dm_donor_pool_free(pool, aligned));
    assert(dm_donor_pool_allocation_size(pool, aligned) == 0);

    enum { THREADS = 8 };
    pthread_t threads[THREADS];
    worker_args args[THREADS];
    for (unsigned i = 0; i < THREADS; i++) {
        args[i] = (worker_args){.pool = pool, .id = i, .successes = 0};
        assert(pthread_create(&threads[i], NULL, worker, &args[i]) == 0);
    }
    for (unsigned i = 0; i < THREADS; i++) {
        void *result = NULL;
        assert(pthread_join(threads[i], &result) == 0);
        assert(result == NULL);
        assert(args[i].successes > 0);
    }
    assert(dm_donor_pool_get_stats(pool, &stats));
    assert(stats.allocated_bytes == 0 && stats.allocation_count == 0);
    assert(stats.free_bytes == stats.region_bytes);
    assert(stats.high_water_bytes > 0 && stats.high_water_bytes <= stats.region_bytes);
    assert(dm_donor_pool_destroy(pool));
    // The region remains caller-owned and writable after pool destruction;
    // allocator writes are expected and must not be mistaken for an unmap.
    ((uint8_t *)region)[0] = 0x5A;
    assert(((uint8_t *)region)[0] == 0x5A);
    free(region);
    puts("Donor pool: alignment, bounds, fragmentation, coalescing, ownership, and concurrency passed");
    return 0;
}
