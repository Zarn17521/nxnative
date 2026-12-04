// A separately owned allocator for a mapped Donor region.
// The caller owns the mapping and must keep it mapped until the pool is destroyed.
// This module never maps, unmaps, clears, or reallocates the supplied region.
#include "hle_donor_pool.h"
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>

typedef struct dm_donor_block {
    size_t offset;
    size_t size;
    struct dm_donor_block *next;
} dm_donor_block;

struct dm_donor_pool {
    uint8_t *base;
    size_t size;
    size_t minimum_alignment;
    size_t allocated_bytes;
    size_t high_water_bytes;
    size_t allocation_count;
    dm_donor_block *free_blocks;
    dm_donor_block *allocations;
    pthread_mutex_t mutex;
};

static int donor_power_of_two(size_t value) {
    return value && !(value & (value - 1));
}

dm_donor_pool *dm_donor_pool_create(void *region, size_t region_size, size_t minimum_alignment) {
    uintptr_t base = (uintptr_t)region;
    if (!region || !region_size || !donor_power_of_two(minimum_alignment) ||
        minimum_alignment < sizeof(void *) || (base & (minimum_alignment - 1)) ||
        region_size > UINTPTR_MAX - base)
        return NULL;

    dm_donor_pool *pool = calloc(1, sizeof *pool);
    dm_donor_block *initial = calloc(1, sizeof *initial);
    if (!pool || !initial) {
        free(pool);
        free(initial);
        return NULL;
    }
    if (pthread_mutex_init(&pool->mutex, NULL)) {
        free(initial);
        free(pool);
        return NULL;
    }
    pool->base = region;
    pool->size = region_size;
    pool->minimum_alignment = minimum_alignment;
    initial->size = region_size;
    pool->free_blocks = initial;
    return pool;
}

void *dm_donor_pool_alloc(dm_donor_pool *pool, size_t size, size_t alignment) {
    if (!pool || !size) return NULL;
    if (!alignment) alignment = pool->minimum_alignment;
    if (!donor_power_of_two(alignment) || alignment < pool->minimum_alignment) return NULL;

    pthread_mutex_lock(&pool->mutex);
    dm_donor_block **link = &pool->free_blocks;
    while (*link) {
        dm_donor_block *block = *link;
        uintptr_t address = (uintptr_t)pool->base + block->offset;
        if (address > UINTPTR_MAX - (alignment - 1)) {
            link = &block->next;
            continue;
        }
        uintptr_t aligned = (address + alignment - 1) & ~(uintptr_t)(alignment - 1);
        size_t offset = (size_t)(aligned - (uintptr_t)pool->base);
        if (offset < block->offset || offset > pool->size || size > pool->size - offset) {
            link = &block->next;
            continue;
        }
        size_t prefix = offset - block->offset;
        size_t end = offset + size;
        size_t block_end = block->offset + block->size;
        if (end > block_end) {
            link = &block->next;
            continue;
        }
        size_t suffix = block_end - end;
        dm_donor_block *allocation = malloc(sizeof *allocation);
        dm_donor_block *tail = prefix && suffix ? malloc(sizeof *tail) : NULL;
        if (!allocation || (prefix && suffix && !tail)) {
            free(allocation);
            free(tail);
            pthread_mutex_unlock(&pool->mutex);
            return NULL;
        }
        allocation->offset = offset;
        allocation->size = size;
        allocation->next = pool->allocations;
        pool->allocations = allocation;

        if (prefix && suffix) {
            tail->offset = end;
            tail->size = suffix;
            tail->next = block->next;
            block->size = prefix;
            block->next = tail;
        } else if (prefix) {
            block->size = prefix;
        } else if (suffix) {
            block->offset = end;
            block->size = suffix;
        } else {
            *link = block->next;
            free(block);
        }
        pool->allocated_bytes += size;
        if (pool->allocated_bytes > pool->high_water_bytes)
            pool->high_water_bytes = pool->allocated_bytes;
        pool->allocation_count++;
        void *result = pool->base + offset;
        pthread_mutex_unlock(&pool->mutex);
        return result;
    }
    pthread_mutex_unlock(&pool->mutex);
    return NULL;
}

int dm_donor_pool_free(dm_donor_pool *pool, void *address) {
    if (!pool || !address) return 0;
    uintptr_t p = (uintptr_t)address, base = (uintptr_t)pool->base;
    if (p < base || p - base >= pool->size) return 0;
    size_t offset = (size_t)(p - base);

    pthread_mutex_lock(&pool->mutex);
    dm_donor_block **allocation_link = &pool->allocations;
    while (*allocation_link && (*allocation_link)->offset != offset)
        allocation_link = &(*allocation_link)->next;
    if (!*allocation_link) {
        pthread_mutex_unlock(&pool->mutex);
        return 0;
    }
    dm_donor_block *block = *allocation_link;
    *allocation_link = block->next;
    pool->allocated_bytes -= block->size;
    pool->allocation_count--;

    dm_donor_block **free_link = &pool->free_blocks;
    dm_donor_block *previous = NULL;
    while (*free_link && (*free_link)->offset < block->offset) {
        previous = *free_link;
        free_link = &(*free_link)->next;
    }
    dm_donor_block *next = *free_link;
    block->next = next;
    *free_link = block;

    if (previous && previous->offset + previous->size == block->offset) {
        previous->size += block->size;
        previous->next = block->next;
        free(block);
        block = previous;
    }
    next = block->next;
    if (next && block->offset + block->size == next->offset) {
        block->size += next->size;
        block->next = next->next;
        free(next);
    }
    pthread_mutex_unlock(&pool->mutex);
    return 1;
}

int dm_donor_pool_owns(dm_donor_pool *pool, const void *address, size_t size) {
    if (!pool || !address || !size) return 0;
    uintptr_t p = (uintptr_t)address, base = (uintptr_t)pool->base;
    if (p < base || p - base >= pool->size) return 0;
    size_t offset = (size_t)(p - base);
    int owned = 0;
    pthread_mutex_lock(&pool->mutex);
    for (dm_donor_block *block = pool->allocations; block; block = block->next) {
        if (block->offset == offset && size <= block->size) {
            owned = 1;
            break;
        }
    }
    pthread_mutex_unlock(&pool->mutex);
    return owned;
}

size_t dm_donor_pool_allocation_size(dm_donor_pool *pool, const void *address) {
    if (!pool || !address) return 0;
    uintptr_t p = (uintptr_t)address, base = (uintptr_t)pool->base;
    if (p < base || p - base >= pool->size) return 0;
    size_t offset = (size_t)(p - base);
    size_t size = 0;
    pthread_mutex_lock(&pool->mutex);
    for (dm_donor_block *block = pool->allocations; block; block = block->next) {
        if (block->offset == offset) { size = block->size; break; }
    }
    pthread_mutex_unlock(&pool->mutex);
    return size;
}

int dm_donor_pool_get_stats(dm_donor_pool *pool, dm_donor_pool_stats *stats) {
    if (!pool || !stats) return 0;
    pthread_mutex_lock(&pool->mutex);
    size_t largest = 0;
    for (dm_donor_block *b = pool->free_blocks; b; b = b->next)
        if (b->size > largest) largest = b->size;
    *stats = (dm_donor_pool_stats){
        .region_bytes = pool->size,
        .allocated_bytes = pool->allocated_bytes,
        .free_bytes = pool->size - pool->allocated_bytes,
        .largest_free_block = largest,
        .high_water_bytes = pool->high_water_bytes,
        .allocation_count = pool->allocation_count
    };
    pthread_mutex_unlock(&pool->mutex);
    return 1;
}

int dm_donor_pool_destroy(dm_donor_pool *pool) {
    if (!pool) return 1;
    pthread_mutex_lock(&pool->mutex);
    if (pool->allocations) {
        pthread_mutex_unlock(&pool->mutex);
        return 0;
    }
    dm_donor_block *block = pool->free_blocks;
    pool->free_blocks = NULL;
    pthread_mutex_unlock(&pool->mutex);
    while (block) {
        dm_donor_block *next = block->next;
        free(block);
        block = next;
    }
    pthread_mutex_destroy(&pool->mutex);
    free(pool);
    return 1;
}
