#import "ZNDonorGuestAdapter.h"
#import <CoreFoundation/CoreFoundation.h>
#import <dlfcn.h>
#import <sys/stat.h>
#import <fcntl.h>
#import <unistd.h>
#import <errno.h>
#import <stdlib.h>

extern void *dm_guest_donor_attach(int fd, size_t size);
extern int dm_guest_donor_detach(void);

@protocol ZNNxDonorGuestBridge
- (void)openDonorSessionForGuestBundleID:(NSString *)guestBundleID
                         protocolVersion:(NSUInteger)protocolVersion
                      requestedFeatures:(NSArray<NSString *> *)requestedFeatures
                                  reply:(void (^)(BOOL, NSString *, NSUInteger, uint64_t, NSArray<NSString *> *, NSString *))reply;
- (void)requestDonorRegionForSession:(NSString *)sessionToken
                        minimumBytes:(uint64_t)minimumBytes
                       preferredBytes:(uint64_t)preferredBytes
                           alignment:(uint64_t)alignment
                              purpose:(NSString *)purpose
                                reply:(void (^)(BOOL, NSString *, NSString *, uint64_t, NSString *))reply;
- (void)confirmDonorRegionMappedForSession:(NSString *)sessionToken
                                  regionID:(NSString *)regionID
                           guestMappedBytes:(uint64_t)guestMappedBytes
                                      reply:(void (^)(BOOL, NSString *))reply;
- (void)releaseDonorRegionForSession:(NSString *)sessionToken
                            regionID:(NSString *)regionID
                   guestUnmapConfirmed:(BOOL)guestUnmapConfirmed
                                 reply:(void (^)(BOOL, NSString *))reply;
- (void)closeDonorSession:(NSString *)sessionToken
                    reply:(void (^)(BOOL, NSString *))reply;
@end

static NSXPCConnection *gZNDonorConnection;
static void *gZNDonorMapping;
static size_t gZNDonorMappingSize;
static NSString *gZNDonorSessionToken;
static NSString *gZNDonorRegionID;

static BOOL ZNWait(dispatch_semaphore_t semaphore, NSTimeInterval seconds) {
    return dispatch_semaphore_wait(semaphore,
        dispatch_time(DISPATCH_TIME_NOW, (int64_t)(seconds * NSEC_PER_SEC))) == 0;
}

void ZNNxDonorGuestAdapterPrepare(void) {
    // The guest memory subsystem may initialize during module preload. If the
    // Donor is enabled, select file-backed guest memory before that can happen.
    typedef CFDictionaryRef (*ZNBootstrapFunction)(void);
    ZNBootstrapFunction bootstrapFunction =
        (ZNBootstrapFunction)dlsym(RTLD_DEFAULT, "ZNLiveProcessCopyDonorBootstrap");
    if (!bootstrapFunction) return;
    CFDictionaryRef bootstrap = bootstrapFunction();
    if (!bootstrap) return;
    NSDictionary *info = CFBridgingRelease(bootstrap);
    NSXPCListenerEndpoint *endpoint = info[@"endpoint"];
    NSString *groupID = info[@"group"];
    NSString *guestBundleID = info[@"guest"];
    BOOL enabled = [info[@"enabled"] boolValue];
    if (!enabled || ![endpoint isKindOfClass:NSXPCListenerEndpoint.class] ||
        !groupID.length || !guestBundleID.length) return;
    const char *fileMode = getenv("DM_GUEST_FILE");
    if (!fileMode || !*fileMode) {
        setenv("DM_GUEST_FILE", "1", 0);
        NSLog(@"[ZN Donor] Enabled DM_GUEST_FILE before host preload so the 512 MiB heap window has safe file-backed release and disk-pressure monitoring.");
    }
}

void ZNNxDonorGuestAdapterStart(void) {
    // The exported function exists only when NxNative is embedded in Strata's
    // LiveProcess. A normal standalone IPA must remain fully independent.
    typedef CFDictionaryRef (*ZNBootstrapFunction)(void);
    ZNBootstrapFunction bootstrapFunction =
        (ZNBootstrapFunction)dlsym(RTLD_DEFAULT, "ZNLiveProcessCopyDonorBootstrap");
    if (!bootstrapFunction) return;

    // Complete the heap attachment before UIApplicationMain can start the guest game.
    dispatch_sync(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        @autoreleasepool {
            CFDictionaryRef bootstrap = bootstrapFunction();
            if (!bootstrap) return;
            NSDictionary *info = CFBridgingRelease(bootstrap);
            NSXPCListenerEndpoint *endpoint = info[@"endpoint"];
            NSString *groupID = info[@"group"];
            NSString *guestBundleID = info[@"guest"];
            BOOL enabled = [info[@"enabled"] boolValue];
            if (!enabled || ![endpoint isKindOfClass:NSXPCListenerEndpoint.class] ||
                !groupID.length || !guestBundleID.length) return;

            NSXPCConnection *connection =
                [[NSXPCConnection alloc] initWithListenerEndpoint:endpoint];
            connection.remoteObjectInterface =
                [NSXPCInterface interfaceWithProtocol:@protocol(ZNNxDonorGuestBridge)];
            connection.invalidationHandler = ^{
                // The Host owns authoritative cleanup for this peer. The guest
                // mapping is reclaimed automatically when LiveProcess exits.
            };
            [connection resume];

            dispatch_semaphore_t opened = dispatch_semaphore_create(0);
            __block BOOL sessionAccepted = NO;
            __block NSString *sessionToken = nil;
            __block NSString *sessionError = nil;
            id<ZNNxDonorGuestBridge> proxy =
                [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
                    sessionError = error.localizedDescription ?: @"XPC session request failed.";
                    dispatch_semaphore_signal(opened);
                }];
            [proxy openDonorSessionForGuestBundleID:guestBundleID
                                    protocolVersion:1
                                 requestedFeatures:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]
                                             reply:^(BOOL accepted, NSString *token, NSUInteger version,
                                                     uint64_t maximumBytes, NSArray<NSString *> *features,
                                                     NSString *errorMessage) {
                (void)features;
                sessionAccepted = accepted && version == 1 && token.length > 0 &&
                                 maximumBytes >= 512ull * 1024ull * 1024ull;
                sessionToken = token;
                sessionError = errorMessage;
                dispatch_semaphore_signal(opened);
            }];
            if (!ZNWait(opened, 12.0) || !sessionAccepted) {
                NSLog(@"[ZN Donor] Guest session was not established: %@", sessionError ?: @"timeout or protocol mismatch");
                [connection invalidate];
                return;
            }

            const uint64_t donorBytes = 512ull * 1024ull * 1024ull;
            dispatch_semaphore_t requested = dispatch_semaphore_create(0);
            __block BOOL regionAccepted = NO;
            __block NSString *regionID = nil;
            __block NSString *relativePath = nil;
            __block uint64_t regionBytes = 0;
            __block NSString *regionError = nil;
            proxy = [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
                regionError = error.localizedDescription ?: @"XPC region request failed.";
                dispatch_semaphore_signal(requested);
            }];
            [proxy requestDonorRegionForSession:sessionToken
                                   minimumBytes:donorBytes
                                  preferredBytes:donorBytes
                                      alignment:4096
                                         purpose:@"nxnative-guest-heap-backing-512mb"
                                           reply:^(BOOL accepted, NSString *identifier, NSString *path,
                                                   uint64_t bytes, NSString *errorMessage) {
                regionAccepted = accepted;
                regionID = identifier;
                relativePath = path;
                regionBytes = bytes;
                regionError = errorMessage;
                dispatch_semaphore_signal(requested);
            }];
            if (!ZNWait(requested, 12.0) || !regionAccepted || !regionID.length ||
                !relativePath.length || regionBytes != donorBytes) {
                NSLog(@"[ZN Donor] Guest region request failed: %@", regionError ?: @"invalid region response");
                dispatch_semaphore_t closed = dispatch_semaphore_create(0);
                [proxy closeDonorSession:sessionToken reply:^(BOOL ok, NSString *message) {
                    (void)ok; (void)message; dispatch_semaphore_signal(closed);
                }];
                (void)ZNWait(closed, 3.0);
                [connection invalidate];
                return;
            }

            NSURL *root = [NSFileManager.defaultManager
                containerURLForSecurityApplicationGroupIdentifier:groupID];
            if (!root) {
                regionError = @"The Donor App Group container is unavailable.";
            }
            NSString *base = root
                ? [root URLByAppendingPathComponent:@"Library/StrataDonor/Regions"
                                       isDirectory:YES].standardizedURL.path
                : nil;
            NSString *path = root
                ? [root URLByAppendingPathComponent:relativePath].standardizedURL.path
                : nil;
            NSString *prefix = base.length ? [base stringByAppendingString:@"/"] : nil;
            if (!regionError && (!path.length || !prefix.length ||
                ![path hasPrefix:prefix] || [path.pathComponents containsObject:@".."])) {
                regionError = @"Host returned a region path outside the trusted Donor directory.";
            }

            int fd = regionError ? -1 : open(path.fileSystemRepresentation, O_RDWR | O_NOFOLLOW);
            struct stat st = {0};
            BOOL validFile = fd >= 0 && fstat(fd, &st) == 0 &&
                             S_ISREG(st.st_mode) && (uint64_t)st.st_size == regionBytes;
            void *mapping = validFile
                ? dm_guest_donor_attach(fd, (size_t)regionBytes)
                : NULL;
            if (fd >= 0) close(fd);

            if (!mapping) {
                NSLog(@"[ZN Donor] Could not attach the shared region to the guest heap: %@",
                      regionError ?: @"file validation, file-backed guest memory, or heap-window attachment failed");
                dispatch_semaphore_t released = dispatch_semaphore_create(0);
                [proxy releaseDonorRegionForSession:sessionToken regionID:regionID
                                  guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *message) {
                    (void)ok; (void)message; dispatch_semaphore_signal(released);
                }];
                (void)ZNWait(released, 5.0);
                dispatch_semaphore_t closed = dispatch_semaphore_create(0);
                [proxy closeDonorSession:sessionToken reply:^(BOOL ok, NSString *message) {
                    (void)ok; (void)message; dispatch_semaphore_signal(closed);
                }];
                (void)ZNWait(closed, 3.0);
                [connection invalidate];
                return;
            }

            dispatch_semaphore_t confirmed = dispatch_semaphore_create(0);
            __block BOOL mapAccepted = NO;
            __block NSString *mapError = nil;
            proxy = [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
                mapError = error.localizedDescription ?: @"XPC map acknowledgement failed.";
                dispatch_semaphore_signal(confirmed);
            }];
            [proxy confirmDonorRegionMappedForSession:sessionToken regionID:regionID
                                     guestMappedBytes:regionBytes
                                                reply:^(BOOL accepted, NSString *errorMessage) {
                mapAccepted = accepted;
                mapError = errorMessage;
                dispatch_semaphore_signal(confirmed);
            }];
            if (!ZNWait(confirmed, 12.0) || !mapAccepted) {
                BOOL detached = dm_guest_donor_detach();
                NSLog(@"[ZN Donor] Host rejected Guest heap-map acknowledgement: %@ (heap mapping detached: %@)",
                      mapError ?: @"timeout", detached ? @"YES" : @"NO");
                if (detached) {
                    dispatch_semaphore_t released = dispatch_semaphore_create(0);
                    [proxy releaseDonorRegionForSession:sessionToken regionID:regionID
                                      guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *message) {
                        (void)ok; (void)message; dispatch_semaphore_signal(released);
                    }];
                    (void)ZNWait(released, 5.0);
                    dispatch_semaphore_t closed = dispatch_semaphore_create(0);
                    [proxy closeDonorSession:sessionToken reply:^(BOOL ok, NSString *message) {
                        (void)ok; (void)message; dispatch_semaphore_signal(closed);
                    }];
                    (void)ZNWait(closed, 3.0);
                    [connection invalidate];
                    return;
                }
                // If the heap has already opened, retaining the mapping and XPC
                // peer is safer than releasing a region the game may be using.
            }

            // The Host-created MAP_SHARED file now backs the first 512 MiB of
            // the real guest heap. SetHeapSize commits pages on demand, so the
            // game's ordinary allocator can use this window without pointer
            // rewriting. Keep the XPC peer alive for the LiveProcess lifetime.
            @synchronized ([NSProcessInfo processInfo]) {
                gZNDonorConnection = connection;
                gZNDonorMapping = mapping;
                gZNDonorMappingSize = (size_t)regionBytes;
                gZNDonorSessionToken = sessionToken;
                gZNDonorRegionID = regionID;
            }
            NSLog(@"[ZN Donor] Guest heap uses %@ bytes of Host-owned MAP_SHARED backing at %p.", @(regionBytes), mapping);
        }
    });
}
