#include "../hle_donor_policy.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    const dm_zn_donor_allocation_type ue = DM_ZN_DONOR_ALLOC_UE_GENERAL;
    const dm_zn_donor_lifetime freeTracked = DM_ZN_DONOR_LIFETIME_EXPLICIT_FREE;

    assert(dm_zn_donor_policy_allows(64u * 1024u, 16, ue, freeTracked));
    assert(dm_zn_donor_policy_allows(256u * 1024u, 4096, ue, freeTracked));
    assert(dm_zn_donor_policy_allows(1024u * 1024u, 64u * 1024u, ue, freeTracked));
    assert(dm_zn_donor_policy_allows_at_pressure(128u * 1024u, 4096, ue, freeTracked, 0));
    assert(!dm_zn_donor_policy_allows_at_pressure(128u * 1024u, 4096, ue, freeTracked, 1));
    assert(!dm_zn_donor_policy_allows_at_pressure(128u * 1024u, 4096, ue, freeTracked, 2));

    assert(!dm_zn_donor_policy_allows(64u * 1024u - 1, 16, ue, freeTracked));
    assert(!dm_zn_donor_policy_allows(1024u * 1024u + 1, 16, ue, freeTracked));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 3, ue, freeTracked));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 0, ue, freeTracked));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 128u * 1024u, ue, freeTracked));

    assert(!dm_zn_donor_policy_allows(128u * 1024u, 16,
        DM_ZN_DONOR_ALLOC_UNCLASSIFIED, freeTracked));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 16,
        DM_ZN_DONOR_ALLOC_GPU_RESOURCE, freeTracked));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 16,
        DM_ZN_DONOR_ALLOC_GUEST_HEAP, freeTracked));

    // A Switch guest heap pointer must remain inside NxNative's reserved
    // guest address space. A separately mapped Donor pointer is not a valid
    // replacement, regardless of size, alignment, or memory pressure.
    const size_t guest_sizes[] = {64u * 1024u, 256u * 1024u, 1024u * 1024u};
    const size_t guest_alignments[] = {16, 4096, 64u * 1024u};
    for (size_t i = 0; i < sizeof guest_sizes / sizeof guest_sizes[0]; i++) {
        for (size_t j = 0; j < sizeof guest_alignments / sizeof guest_alignments[0]; j++) {
            assert(!dm_zn_donor_policy_allows(guest_sizes[i], guest_alignments[j],
                DM_ZN_DONOR_ALLOC_GUEST_HEAP, freeTracked));
            assert(!dm_zn_donor_policy_allows_at_pressure(guest_sizes[i], guest_alignments[j],
                DM_ZN_DONOR_ALLOC_GUEST_HEAP, freeTracked, 0));
        }
    }
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 16, ue,
        DM_ZN_DONOR_LIFETIME_UNKNOWN));
    assert(!dm_zn_donor_policy_allows(128u * 1024u, 16, ue,
        DM_ZN_DONOR_LIFETIME_FRAME_SCOPED));

    puts("Donor policy: size, type, alignment and explicit lifetime gates passed");
    return 0;
}
