#ifndef DM_HLE_DONOR_POLICY_H
#define DM_HLE_DONOR_POLICY_H

#include <stddef.h>
#include <stdint.h>

typedef enum {
    DM_ZN_DONOR_ALLOC_UNCLASSIFIED = 0,
    DM_ZN_DONOR_ALLOC_UE_GENERAL = 1,
    DM_ZN_DONOR_ALLOC_GPU_RESOURCE = 2,
    DM_ZN_DONOR_ALLOC_GUEST_HEAP = 3
} dm_zn_donor_allocation_type;

typedef enum {
    DM_ZN_DONOR_LIFETIME_UNKNOWN = 0,
    DM_ZN_DONOR_LIFETIME_EXPLICIT_FREE = 1,
    DM_ZN_DONOR_LIFETIME_FRAME_SCOPED = 2
} dm_zn_donor_lifetime;

enum {
    DM_ZN_DONOR_MIN_ALIGNMENT = 16,
    DM_ZN_DONOR_MAX_ALIGNMENT = 64 * 1024
};

#define DM_ZN_DONOR_MIN_ALLOCATION (64u * 1024u)
#define DM_ZN_DONOR_MAX_ALLOCATION (1024u * 1024u)

static inline int dm_zn_donor_is_power_of_two(size_t value) {
    return value && !(value & (value - 1));
}

/*
 * Only the Unreal general-heap path has an explicit matching Free callback
 * and a known allocation lifetime in the current adapter. Small transient
 * blocks, GPU resources, guest heap/alias memory, unknown types and unknown
 * lifetimes stay on the standard allocator.
 */
static inline int dm_zn_donor_policy_allows(
    size_t size,
    size_t alignment,
    dm_zn_donor_allocation_type type,
    dm_zn_donor_lifetime lifetime
) {
    return type == DM_ZN_DONOR_ALLOC_UE_GENERAL &&
           lifetime == DM_ZN_DONOR_LIFETIME_EXPLICIT_FREE &&
           size >= DM_ZN_DONOR_MIN_ALLOCATION &&
           size <= DM_ZN_DONOR_MAX_ALLOCATION &&
           dm_zn_donor_is_power_of_two(alignment) &&
           alignment >= DM_ZN_DONOR_MIN_ALIGNMENT &&
           alignment <= DM_ZN_DONOR_MAX_ALIGNMENT;
}

static inline int dm_zn_donor_policy_allows_at_pressure(
    size_t size,
    size_t alignment,
    dm_zn_donor_allocation_type type,
    dm_zn_donor_lifetime lifetime,
    int pressure_level
) {
    return pressure_level == 0 &&
           dm_zn_donor_policy_allows(size, alignment, type, lifetime);
}

#endif
