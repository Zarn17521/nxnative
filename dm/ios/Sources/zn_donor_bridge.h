#ifndef DM_ZN_DONOR_BRIDGE_H
#define DM_ZN_DONOR_BRIDGE_H

#include <stddef.h>
#include <stdint.h>
#include "../../host/hle_donor_policy.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint64_t region_bytes;
    uint64_t allocated_bytes;
    uint64_t free_bytes;
    uint64_t high_water_bytes;
    uint64_t active_allocations;
    uint64_t alloc_hits;
    uint64_t alloc_misses;
    uint64_t fallback_count;
    int ready;
    int connected;
    int pressure_level;     // 0 normal, 1 warning, 2 critical
    int execution_mode;     // 0 unknown, 1 inProcess, 2 guestExtension
} dm_zn_donor_stats;

// Runs only when the LiveProcess host explicitly arms the diagnostic smoke test.
void dm_zn_donor_startup_smoke_test(void);

// Called before dm_main initializes guest runtime. Failure is non-fatal and
// leaves all allocations on the standard allocator.
void dm_zn_donor_runtime_startup(void);
void dm_zn_donor_runtime_shutdown(void);

// Typed allocation entry point. The policy rejects unknown allocation types,
// unknown lifetimes, unsupported sizes and alignments before touching the pool.
void *dm_zn_donor_alloc_typed(size_t size, size_t alignment,
                              dm_zn_donor_allocation_type type,
                              dm_zn_donor_lifetime lifetime);

// Compatibility entry point for older experimental callers.
void *dm_zn_donor_alloc(size_t size, size_t alignment);
void dm_zn_donor_free(void *address);
int dm_zn_donor_owns(const void *address);
size_t dm_zn_donor_allocation_size(const void *address);
void dm_zn_donor_copy_stats(dm_zn_donor_stats *stats);
void dm_zn_donor_set_pressure(int level);
// Called only with a positive interval from the actual Metal presented-time callback.
void dm_zn_fps_note_presented_interval(double interval_ms);
double dm_zn_fps_current_value(void);

#ifdef __cplusplus
}
#endif
#endif
