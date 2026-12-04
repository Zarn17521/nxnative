#ifndef DM_ZN_DONOR_BRIDGE_H
#define DM_ZN_DONOR_BRIDGE_H

#ifdef __cplusplus
extern "C" {
#endif

// Runs only when the LiveProcess host explicitly arms the ZN RAM Donor test.
// It validates the XPC session, App Group mapping, map/release acknowledgements,
// and the isolated Donor pool. It does not redirect game or GPU allocations.
void dm_zn_donor_startup_smoke_test(void);

#ifdef __cplusplus
}
#endif
#endif
