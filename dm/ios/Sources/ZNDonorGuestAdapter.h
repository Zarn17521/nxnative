#import <Foundation/Foundation.h>

// Starts the opt-in ZN Donor Guest Bridge handshake when NxNative is hosted
// inside Strata's LiveProcess. Standalone NxNative builds safely do nothing.
void ZNNxDonorGuestAdapterPrepare(void);
void ZNNxDonorGuestAdapterStart(void);
// Called by the guest heap on its first SetHeapSize, before heap pages are opened.
int ZNNxDonorGuestAdapterRequestBacking(size_t requestedHeapBytes);
