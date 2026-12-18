//
// Embeddable iOS runtime entry points for a host application.
//
// Build dm/ios/Sources/main.m with DM_IOS_EMBEDDED_RUNTIME=1 when linking
// the runtime into an existing UIKit/SwiftUI app. This suppresses the
// standalone UIApplicationMain/App/SceneDelegate symbols so the host retains
// ownership of the process lifecycle and window scenes.
//
// The host must stage the selected game's resources where the runtime expects
// them (currently relative to NSBundle.mainBundle) and provide the expected
// Documents layout before calling prepare. This API does not launch a guest
// process: the emulator runs on the calling application's PID.
//
#import <UIKit/UIKit.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/// Set explicit resource and writable Documents roots before prepare. Both paths must exist.
/// Returns 1 when accepted; returns 0 if either path is invalid or preparation has begun.
int dm_ios_runtime_set_paths(NSString *resourceRoot, NSString *documentsRoot);

/// Run the existing NxNative boot/environment preparation once.
/// Returns 1 when the selected game's runtime prerequisites are ready.
int dm_ios_runtime_prepare(void);

/// Create the NxNative game/launcher controller for embedding in a host-owned
/// window or presentation hierarchy. Call on the main thread.
UIViewController * _Nullable dm_ios_runtime_create_view_controller(void);

/// Return the current process ID so the host can verify in-process execution.
pid_t dm_ios_runtime_process_id(void);

#ifdef __cplusplus
}
#endif
