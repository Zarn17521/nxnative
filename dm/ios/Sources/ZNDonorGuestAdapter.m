#import "ZNDonorGuestAdapter.h"
#import <CoreFoundation/CoreFoundation.h>
#import <dlfcn.h>
#import <sys/stat.h>
#import <sys/mman.h>
#import <string.h>
#import <stdatomic.h>
#import <fcntl.h>
#import <unistd.h>
#import <errno.h>
#import <stdlib.h>

extern void *dm_guest_donor_attach(int fd, size_t size);
extern int dm_guest_donor_detach(void);
extern int dm_guest_donor_telemetry(uint64_t *mappedBytes, uint64_t *dirtyBytes);
extern void dm_guest_heap_range(uint64_t *baseAddress, size_t *openBytes);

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
static dispatch_source_t gZNDonorTelemetryTimer;
static NSString *gZNDonorGuestBundleID;
static _Atomic int gZNDonorReadWriteProbePassed;

static BOOL ZNDonorHeapReadWriteProbe(void *mapping, size_t size) {
    size_t page = (size_t)getpagesize();
    if (!mapping || page == 0 || size < page) return NO;
    uint8_t *probePage = (uint8_t *)mapping + size - page;
    if (mprotect(probePage, page, PROT_READ | PROT_WRITE) != 0) return NO;
    static const uint8_t pattern[] = {'Z','N','D','O','N','O','R','-','H','E','A','P','-','R','W','1'};
    volatile uint8_t *bytes = probePage;
    BOOL matched = YES;
    for (size_t i = 0; i < sizeof(pattern); i++) bytes[i] = pattern[i];
    for (size_t i = 0; i < sizeof(pattern); i++) if (bytes[i] != pattern[i]) matched = NO;
    for (size_t i = 0; i < sizeof(pattern); i++) bytes[i] = 0;
    BOOL synced = msync(probePage, page, MS_SYNC) == 0;
    BOOL protectedAgain = mprotect(probePage, page, PROT_NONE) == 0;
    return matched && synced && protectedAgain;
}

static void ZNStartDonorTelemetryWriter(NSString *groupID, NSString *guestBundleID) {
    if (!groupID.length) return;
    @synchronized ([NSProcessInfo processInfo]) {
        if (gZNDonorTelemetryTimer) return;
        dispatch_source_t timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
                                                           dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
        gZNDonorTelemetryTimer = timer;
        dispatch_source_set_timer(timer, dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                                  10 * NSEC_PER_SEC, NSEC_PER_SEC);
        dispatch_source_set_event_handler(timer, ^{
            @autoreleasepool {
                uint64_t mappedBytes = 0, dirtyBytes = 0, heapBase = 0, heapOpenBytes = 0;
                int valid = dm_guest_donor_telemetry(&mappedBytes, &dirtyBytes);
                dm_guest_heap_range(&heapBase, &heapOpenBytes);
                BOOL readWriteProbePassed = atomic_load(&gZNDonorReadWriteProbePassed) == 1;
                // Conservatively exclude the one page used by the attach probe from guest dirty-page usage.
                if (readWriteProbePassed && dirtyBytes >= (uint64_t)getpagesize()) dirtyBytes -= (uint64_t)getpagesize();
                NSURL *root = [NSFileManager.defaultManager
                    containerURLForSecurityApplicationGroupIdentifier:groupID];
                if (!root) return;
                NSURL *directory = [root URLByAppendingPathComponent:@"Library/StrataDiagnostics"
                                                         isDirectory:YES];
                if (![NSFileManager.defaultManager createDirectoryAtURL:directory
                                             withIntermediateDirectories:YES attributes:nil error:nil]) return;
                NSDictionary *report = @{
                    @"schemaVersion": @2,
                    @"sampledAt": @(NSDate.date.timeIntervalSince1970),
                    @"guestPID": @(getpid()),
                    @"guestBundleID": guestBundleID ?: @"",
                    @"heapBackingAttached": @(valid == 1 && mappedBytes > 0 && heapOpenBytes > 0),
                    @"readWriteProbePassed": @(readWriteProbePassed),
                    @"telemetryValid": @(valid == 1),
                    @"mappedBytes": @(mappedBytes),
                    @"heapOpenBytes": @(heapOpenBytes),
                    @"dirtyBytes": @(dirtyBytes),
                    @"probePageExcludedFromDirtyBytes": @(readWriteProbePassed),
                    @"allocatorLiveBytesAvailable": @NO,
                    @"measurement": @"heapOpenBytes is the real guest SetHeapSize range; dirtyBytes is mincore modified pages in the Donor window minus the bounded read/write probe page, not allocator live-bytes"
                };
                NSData *data = [NSJSONSerialization dataWithJSONObject:report
                                                               options:NSJSONWritingPrettyPrinted error:nil];
                if (data) [data writeToURL:[directory URLByAppendingPathComponent:@"donor-guest-memory.json"]
                                   options:NSDataWritingAtomic error:nil];
            }
        });
        dispatch_resume(timer);
    }
}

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
        NSLog(@"[ZN Donor] Enabled DM_GUEST_FILE before host preload so on-demand Donor heap backing has safe file-backed release and disk-pressure monitoring.");
    }
}

static uint64_t gZNDonorMaximumBytes;
static NSString *gZNDonorGroupID;
static BOOL gZNDonorRequestInFlight;

static void ZNDonorRequestFinished(void) {
    @synchronized ([NSProcessInfo processInfo]) {
        gZNDonorRequestInFlight = NO;
    }
}

static void ZNDonorCloseFailedSession(NSXPCConnection *connection, NSString *sessionToken) {
    if (!connection) return;
    if (sessionToken.length) {
        dispatch_semaphore_t closed = dispatch_semaphore_create(0);
        id<ZNNxDonorGuestBridge> proxy = [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
            (void)error;
            dispatch_semaphore_signal(closed);
        }];
        [proxy closeDonorSession:sessionToken reply:^(BOOL ok, NSString *message) {
            (void)ok; (void)message;
            dispatch_semaphore_signal(closed);
        }];
        (void)ZNWait(closed, 3.0);
    }
    [connection invalidate];
}

// Open the authenticated Provider session early, but do not reserve a region yet.
// The first real guest SetHeapSize request below triggers the RAM request.
void ZNNxDonorGuestAdapterStart(void) {
    typedef CFDictionaryRef (*ZNBootstrapFunction)(void);
    ZNBootstrapFunction bootstrapFunction =
        (ZNBootstrapFunction)dlsym(RTLD_DEFAULT, "ZNLiveProcessCopyDonorBootstrap");
    if (!bootstrapFunction) return;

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
                // The Library owns authoritative cleanup for this peer.
            };
            [connection resume];

            dispatch_semaphore_t opened = dispatch_semaphore_create(0);
            __block BOOL sessionAccepted = NO;
            __block NSString *sessionToken = nil;
            __block NSString *sessionError = nil;
            __block uint64_t maximumBytes = 0;
            id<ZNNxDonorGuestBridge> proxy =
                [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
                    sessionError = error.localizedDescription ?: @"XPC session request failed.";
                    dispatch_semaphore_signal(opened);
                }];
            [proxy openDonorSessionForGuestBundleID:guestBundleID
                                    protocolVersion:1
                                 requestedFeatures:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]
                                             reply:^(BOOL accepted, NSString *token, NSUInteger version,
                                                     uint64_t capacityBytes, NSArray<NSString *> *features,
                                                     NSString *errorMessage) {
                (void)features;
                sessionAccepted = accepted && version == 1 && token.length > 0;
                sessionToken = token;
                maximumBytes = capacityBytes;
                sessionError = errorMessage;
                dispatch_semaphore_signal(opened);
            }];
            if (!ZNWait(opened, 12.0) || !sessionAccepted) {
                NSLog(@"[ZN Donor] Provider session was not established: %@",
                      sessionError ?: @"timeout or protocol mismatch");
                [connection invalidate];
                return;
            }

            @synchronized ([NSProcessInfo processInfo]) {
                if (gZNDonorConnection) {
                    [connection invalidate];
                    return;
                }
                gZNDonorConnection = connection;
                gZNDonorSessionToken = sessionToken;
                gZNDonorMaximumBytes = maximumBytes;
                gZNDonorGroupID = [groupID copy];
                gZNDonorGuestBundleID = [guestBundleID copy];
            }
            NSLog(@"[ZN Donor] Provider session ready; capacity %@ bytes. Region request is deferred until the guest first grows its heap.",
                  @(maximumBytes));
        }
    });
}

// Called by hle_svc.c immediately before the first successful SetHeapSize.
// At that point the guest heap is reserved but not yet opened, so the donor
// mapping can safely replace the beginning of the real heap without moving
// or rewriting any game pointers. The provider returns its current Auto quota.
int ZNNxDonorGuestAdapterRequestBacking(size_t requestedHeapBytes) {
    @autoreleasepool {
    if (!requestedHeapBytes) return 0;

    NSXPCConnection *connection = nil;
    NSString *sessionToken = nil;
    uint64_t maximumBytes = 0;
    NSString *groupID = nil;
    NSString *guestBundleID = nil;
    @synchronized ([NSProcessInfo processInfo]) {
        if (gZNDonorMapping) return 1;
        if (gZNDonorRequestInFlight) return 0;
        gZNDonorRequestInFlight = YES;
        connection = gZNDonorConnection;
        sessionToken = gZNDonorSessionToken;
        maximumBytes = gZNDonorMaximumBytes;
        groupID = gZNDonorGroupID;
        guestBundleID = [gZNDonorGuestBundleID copy];
    }

    const uint64_t MiB = 1024ull * 1024ull;
    const uint64_t minimumBytes = 64ull * MiB;
    // Ask for the Provider's current Auto quota at request time, not the
    // possibly stale capacity snapshot returned when the session was opened.
    const uint64_t preferredBytes = UINT64_MAX;
    if (!connection || !sessionToken.length || !groupID.length) {
        NSLog(@"[ZN Donor] On-demand request skipped: Provider capacity %@ bytes; first guest heap request %@ bytes.",
              @(maximumBytes), @(requestedHeapBytes));
        ZNDonorCloseFailedSession(connection, sessionToken);
        @synchronized ([NSProcessInfo processInfo]) {
            if (gZNDonorConnection == connection) {
                gZNDonorConnection = nil;
                gZNDonorSessionToken = nil;
                gZNDonorMaximumBytes = 0;
                gZNDonorGroupID = nil;
            }
        }
        ZNDonorRequestFinished();
        return 0;
    }

    dispatch_semaphore_t requested = dispatch_semaphore_create(0);
    __block BOOL regionAccepted = NO;
    __block NSString *regionID = nil;
    __block NSString *relativePath = nil;
    __block uint64_t regionBytes = 0;
    __block NSString *regionError = nil;
    id<ZNNxDonorGuestBridge> proxy =
        [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
            regionError = error.localizedDescription ?: @"XPC region request failed.";
            dispatch_semaphore_signal(requested);
        }];
    [proxy requestDonorRegionForSession:sessionToken
                           minimumBytes:minimumBytes
                          preferredBytes:preferredBytes
                              alignment:4096
                                 purpose:@"nxnative-guest-heap-backing-auto"
                                   reply:^(BOOL accepted, NSString *identifier, NSString *path,
                                           uint64_t bytes, NSString *errorMessage) {
        regionAccepted = accepted;
        regionID = identifier;
        relativePath = path;
        regionBytes = bytes;
        regionError = errorMessage;
        dispatch_semaphore_signal(requested);
    }];
    if (!ZNWait(requested, 15.0) || !regionAccepted || !regionID.length ||
        !relativePath.length || regionBytes < minimumBytes ||
        regionBytes > preferredBytes || (regionBytes % MiB) != 0) {
        NSLog(@"[ZN Donor] On-demand region request failed: %@",
              regionError ?: @"timeout or invalid region response");
        ZNDonorCloseFailedSession(connection, sessionToken);
        @synchronized ([NSProcessInfo processInfo]) {
            if (gZNDonorConnection == connection) {
                gZNDonorConnection = nil;
                gZNDonorSessionToken = nil;
                gZNDonorMaximumBytes = 0;
                gZNDonorGroupID = nil;
            }
        }
        ZNDonorRequestFinished();
        return 0;
    }

    NSURL *root = [NSFileManager.defaultManager
        containerURLForSecurityApplicationGroupIdentifier:
            groupID];
    NSString *base = root
        ? [root URLByAppendingPathComponent:@"Library/StrataDonor/Regions"
                               isDirectory:YES].standardizedURL.path
        : nil;
    NSString *path = root
        ? [root URLByAppendingPathComponent:relativePath].standardizedURL.path
        : nil;
    NSString *prefix = base.length ? [base stringByAppendingString:@"/"] : nil;
    NSString *pathError = nil;
    if (!path.length || !prefix.length || ![path hasPrefix:prefix] ||
        [path.pathComponents containsObject:@".."]) {
        pathError = @"Provider returned a region path outside the trusted Donor directory.";
    }

    int fd = pathError ? -1 : open(path.fileSystemRepresentation, O_RDWR | O_NOFOLLOW);
    struct stat st = {0};
    BOOL validFile = fd >= 0 && fstat(fd, &st) == 0 &&
                     S_ISREG(st.st_mode) && (uint64_t)st.st_size == regionBytes;
    void *mapping = validFile ? dm_guest_donor_attach(fd, (size_t)regionBytes) : NULL;
    if (fd >= 0) close(fd);
    BOOL readWriteProbePassed = mapping && ZNDonorHeapReadWriteProbe(mapping, (size_t)regionBytes);
    atomic_store(&gZNDonorReadWriteProbePassed, readWriteProbePassed ? 1 : 0);
    if (mapping && !readWriteProbePassed) {
        NSLog(@"[ZN Donor] Heap backing attached, but the bounded read/write probe did not pass.");
    }

    if (!mapping) {
        NSLog(@"[ZN Donor] On-demand heap backing attach failed: %@",
              pathError ?: @"file validation, file-backed guest memory, or unopened-heap attachment failed");
        dispatch_semaphore_t released = dispatch_semaphore_create(0);
        proxy = [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
            (void)error; dispatch_semaphore_signal(released);
        }];
        [proxy releaseDonorRegionForSession:sessionToken regionID:regionID
                         guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *message) {
            (void)ok; (void)message; dispatch_semaphore_signal(released);
        }];
        (void)ZNWait(released, 5.0);
        ZNDonorCloseFailedSession(connection, sessionToken);
        @synchronized ([NSProcessInfo processInfo]) {
            if (gZNDonorConnection == connection) {
                gZNDonorConnection = nil;
                gZNDonorSessionToken = nil;
                gZNDonorMaximumBytes = 0;
                gZNDonorGroupID = nil;
            }
        }
        ZNDonorRequestFinished();
        return 0;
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
        NSLog(@"[ZN Donor] Provider rejected the on-demand heap map: %@ (detached: %@)",
              mapError ?: @"timeout", detached ? @"YES" : @"NO");
        if (detached) {
            dispatch_semaphore_t released = dispatch_semaphore_create(0);
            proxy = [connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
                (void)error; dispatch_semaphore_signal(released);
            }];
            [proxy releaseDonorRegionForSession:sessionToken regionID:regionID
                             guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *message) {
                (void)ok; (void)message; dispatch_semaphore_signal(released);
            }];
            (void)ZNWait(released, 5.0);
            ZNDonorCloseFailedSession(connection, sessionToken);
            @synchronized ([NSProcessInfo processInfo]) {
                if (gZNDonorConnection == connection) {
                    gZNDonorConnection = nil;
                    gZNDonorSessionToken = nil;
                    gZNDonorMaximumBytes = 0;
                    gZNDonorGroupID = nil;
                }
            }
            ZNDonorRequestFinished();
            return 0;
        }
        // If detach unexpectedly fails, retain the live mapping and peer rather
        // than release a file that may already back guest memory.
    }

    @synchronized ([NSProcessInfo processInfo]) {
        gZNDonorMapping = mapping;
        gZNDonorMappingSize = (size_t)regionBytes;
        gZNDonorRegionID = regionID;
    }
    NSLog(@"[ZN Donor] On-demand heap backing attached: %@ MiB for first SetHeapSize request %@ bytes at %p.",
          @(regionBytes / MiB), @(requestedHeapBytes), mapping);
    ZNStartDonorTelemetryWriter(groupID, guestBundleID);
    ZNDonorRequestFinished();
    return 1;
    }
}
