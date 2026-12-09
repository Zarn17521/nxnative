#import <Foundation/Foundation.h>

// Starts the opt-in ZN Donor Guest Bridge handshake when NxNative is hosted
// inside Strata's LiveProcess. Standalone NxNative builds safely do nothing.
void ZNNxDonorGuestAdapterStart(void);
