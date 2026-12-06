#import <Foundation/Foundation.h>
#import <dispatch/dispatch.h>
#import <objc/message.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <errno.h>
#include <stdint.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include "hle_donor_pool.h"
#include "zn_donor_bridge.h"

@protocol DMZNRAMDonorGuestBridgeV1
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

static BOOL DMDonorWait(dispatch_semaphore_t semaphore) {
    return dispatch_semaphore_wait(semaphore, dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC)) == 0;
}

static pthread_mutex_t gZNDonorRuntimeLock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t gZNDonorAllocHits, gZNDonorAllocMisses, gZNDonorFallbacks;
static int gZNDonorPressureLevel;
static _Atomic uint64_t gZNPresentedIntervals;
static uint64_t gZNLastFPSCount;
static double gZNLastFPSSampleAt;
static double gZNPresentedFPS;
static BOOL gZNDonorStarting;

@interface DMZNRAMDonorSmoke : NSObject
@property(nonatomic, strong) NSXPCConnection *connection;
@property(nonatomic, copy) NSString *sessionToken;
@property(nonatomic, copy) NSString *regionID;
@property(nonatomic, copy) NSString *groupID;
@property(nonatomic, copy) NSString *guestBundleID;
@property(nonatomic) dispatch_source_t telemetryTimer;
@property(nonatomic) int regionFD;
@property(nonatomic) void *mapping;
@property(nonatomic) size_t mappingSize;
@property(nonatomic) BOOL regionReleased;
@property(nonatomic) BOOL sessionClosed;
@property(nonatomic) BOOL connectionHealthy;
@property(nonatomic) BOOL shutdownRequested;
@property(nonatomic) int pressureLevel;
@property(nonatomic, copy) NSString *executionMode;
@property(nonatomic) dm_donor_pool *pool;
- (BOOL)runWithBootstrap:(NSDictionary *)bootstrap;
- (id<DMZNRAMDonorGuestBridgeV1>)proxyWithWait:(dispatch_semaphore_t)done;
- (void)cleanup;
- (void)cleanupDisconnectedIfEmpty;
- (void)startTelemetry;
- (void)publishTelemetry;
@end

@implementation DMZNRAMDonorSmoke
- (void)startTelemetry {
    if (self.telemetryTimer || !self.groupID.length) return;
    self.telemetryTimer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
                                                  dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
    dispatch_source_set_timer(self.telemetryTimer,
                              dispatch_time(DISPATCH_TIME_NOW, 0),
                              NSEC_PER_SEC, NSEC_PER_MSEC * 100);
    __weak DMZNRAMDonorSmoke *weakSelf = self;
    dispatch_source_set_event_handler(self.telemetryTimer, ^{
        DMZNRAMDonorSmoke *strongSelf = weakSelf;
        if (strongSelf) [strongSelf publishTelemetry];
    });
    dispatch_resume(self.telemetryTimer);
}
- (void)publishTelemetry {
    NSURL *root = [NSFileManager.defaultManager containerURLForSecurityApplicationGroupIdentifier:self.groupID];
    if (!root) return;
    dm_zn_donor_stats stats = {0};
    dm_zn_donor_copy_stats(&stats);
    double sampleTime = NSDate.date.timeIntervalSince1970;
    uint64_t intervalCount = atomic_load(&gZNPresentedIntervals);
    if (gZNLastFPSSampleAt > 0 && sampleTime > gZNLastFPSSampleAt) {
        gZNPresentedFPS = (double)(intervalCount - gZNLastFPSCount) / (sampleTime - gZNLastFPSSampleAt);
    }
    gZNLastFPSCount = intervalCount;
    gZNLastFPSSampleAt = sampleTime;
    NSDictionary *record = @{
        @"schema": @1,
        @"sampledAt": @(sampleTime),
        @"presentedFPS": @(gZNPresentedFPS),
        @"guestBundleID": self.guestBundleID ?: @"",
        @"connected": @(stats.connected),
        @"ready": @(stats.ready),
        @"regionBytes": @(stats.region_bytes),
        @"allocatedBytes": @(stats.allocated_bytes),
        @"freeBytes": @(stats.free_bytes),
        @"highWaterBytes": @(stats.high_water_bytes),
        @"activeAllocations": @(stats.active_allocations),
        @"allocHits": @(stats.alloc_hits),
        @"allocMisses": @(stats.alloc_misses),
        @"fallbackCount": @(stats.fallback_count),
        @"pressureLevel": @(stats.pressure_level),
        @"executionMode": @(stats.execution_mode)
    };
    NSURL *directory = [root URLByAppendingPathComponent:@"Library/StrataDonor" isDirectory:YES];
    if (![NSFileManager.defaultManager createDirectoryAtURL:directory
                                withIntermediateDirectories:YES attributes:nil error:nil]) return;
    NSURL *file = [directory URLByAppendingPathComponent:@"telemetry.json"];
    NSData *data = [NSJSONSerialization dataWithJSONObject:record options:0 error:nil];
    if (data) [data writeToURL:file options:NSDataWritingAtomic error:nil];
}
- (instancetype)init {
    self = [super init];
    if (self) { _regionFD = -1; _mapping = MAP_FAILED; }
    return self;
}

- (id<DMZNRAMDonorGuestBridgeV1>)proxyWithWait:(dispatch_semaphore_t)done {
    return (id<DMZNRAMDonorGuestBridgeV1>)[self.connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
        fprintf(stderr, "[ZN Donor] XPC error; standard allocator fallback: %s\n", error.localizedDescription.UTF8String ?: "unknown");
        if (done) dispatch_semaphore_signal(done);
    }];
}
- (BOOL)openSessionForGuest:(NSString *)guest error:(NSString **)error {
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL accepted = NO;
    __block NSString *token = nil, *message = nil;
    [[self proxyWithWait:done] openDonorSessionForGuestBundleID:guest protocolVersion:1
        requestedFeatures:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]
        reply:^(BOOL ok, NSString *session, NSUInteger version, uint64_t maximumBytes, NSArray<NSString *> *features, NSString *why) {
            accepted = ok && session.length && version == 1 && maximumBytes >= (16ull << 20) &&
                       [features containsObject:@"shared-region-v1"] &&
                       [features containsObject:@"explicit-map-ack"] &&
                       [features containsObject:@"explicit-release-ack"];
            token = [session copy]; message = [why copy];
            dispatch_semaphore_signal(done);
        }];
    if (!DMDonorWait(done) || !accepted) {
        if (error) *error = message ?: @"Host did not accept the Donor session.";
        return NO;
    }
    self.sessionToken = token;
    return YES;
}

- (BOOL)requestRegion:(NSString **)error {
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL accepted = NO;
    __block NSString *region = nil, *relativePath = nil, *message = nil;
    __block uint64_t bytes = 0;
    [[self proxyWithWait:done] requestDonorRegionForSession:self.sessionToken minimumBytes:(16ull << 20)
        preferredBytes:(16ull << 20) alignment:4096 purpose:@"nxnative-pool-smoke-test"
        reply:^(BOOL ok, NSString *regionID, NSString *path, uint64_t size, NSString *why) {
            accepted = ok && regionID.length && path.length && size == (16ull << 20);
            region = [regionID copy]; relativePath = [path copy]; bytes = size; message = [why copy];
            dispatch_semaphore_signal(done);
        }];
    if (!DMDonorWait(done) || !accepted) {
        if (error) *error = message ?: @"Host did not allocate the requested Donor region.";
        return NO;
    }
    self.regionID = region;
    self.mappingSize = (size_t)bytes;

    NSArray<NSString *> *parts = [relativePath componentsSeparatedByString:@"/"];
    if (parts.count != 4 || ![parts[0] isEqualToString:@"Library"] ||
        ![parts[1] isEqualToString:@"StrataDonor"] || ![parts[2] isEqualToString:@"Regions"] ||
        ![parts[3].pathExtension isEqualToString:@"region"] ||
        ![[NSUUID alloc] initWithUUIDString:parts[3].stringByDeletingPathExtension]) {
        if (error) *error = @"Host returned an invalid region path.";
        return NO;
    }

    NSURL *root = [NSFileManager.defaultManager containerURLForSecurityApplicationGroupIdentifier:self.groupID];
    if (!root) { if (error) *error = @"Guest cannot resolve the Host App Group container."; return NO; }
    int rootFD = open(root.fileSystemRepresentation, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    if (rootFD < 0) { if (error) *error = [NSString stringWithFormat:@"Cannot open App Group root (%d).", errno]; return NO; }
    int libraryFD = openat(rootFD, "Library", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    close(rootFD);
    if (libraryFD < 0) { if (error) *error = @"Cannot open App Group Library directory."; return NO; }
    int donorFD = openat(libraryFD, "StrataDonor", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    close(libraryFD);
    if (donorFD < 0) { if (error) *error = @"Cannot open StrataDonor directory."; return NO; }
    int regionsFD = openat(donorFD, "Regions", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    close(donorFD);
    if (regionsFD < 0) { if (error) *error = @"Cannot open Donor Regions directory."; return NO; }
    self.regionFD = openat(regionsFD, parts[3].fileSystemRepresentation, O_RDWR | O_NOFOLLOW);
    close(regionsFD);
    if (self.regionFD < 0) { if (error) *error = [NSString stringWithFormat:@"Cannot open Donor backing file (%d).", errno]; return NO; }

    struct stat st;
    if (fstat(self.regionFD, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 ||
        (uint64_t)st.st_size != bytes) {
        if (error) *error = @"Donor backing file type or size does not match the Host grant.";
        return NO;
    }
    self.mapping = mmap(NULL, self.mappingSize, PROT_READ | PROT_WRITE, MAP_SHARED, self.regionFD, 0);
    if (self.mapping == MAP_FAILED) {
        if (error) *error = [NSString stringWithFormat:@"Guest mmap failed (%d).", errno];
        return NO;
    }
    return YES;
}

- (BOOL)confirmMapping:(NSString **)error {
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL accepted = NO;
    __block NSString *message = nil;
    [[self proxyWithWait:done] confirmDonorRegionMappedForSession:self.sessionToken regionID:self.regionID
        guestMappedBytes:self.mappingSize reply:^(BOOL ok, NSString *why) {
            accepted = ok; message = [why copy]; dispatch_semaphore_signal(done);
        }];
    if (!DMDonorWait(done) || !accepted) {
        if (error) *error = message ?: @"Host rejected the Guest mapping acknowledgement.";
        return NO;
    }
    return YES;
}

- (BOOL)exercisePool:(NSString **)error {
    self.pool = dm_donor_pool_create(self.mapping, self.mappingSize, 16);
    if (!self.pool) { if (error) *error = @"Could not initialize the bounded Donor pool."; return NO; }
    for (size_t i = 0; i < 64; i++) {
        size_t bytes = 4096 + i * 257;
        size_t alignment = (size_t)1 << (4 + (i % 9));
        uint8_t *p = dm_donor_pool_alloc(self.pool, bytes, alignment);
        if (!p || ((uintptr_t)p & (alignment - 1))) {
            if (p) dm_donor_pool_free(self.pool, p);
            if (error) *error = @"Donor pool allocation or alignment check failed.";
            return NO;
        }
        memset(p, (int)(i + 1), bytes);
        for (size_t j = 0; j < bytes; j++) {
            if (p[j] != (uint8_t)(i + 1)) {
                dm_donor_pool_free(self.pool, p);
                if (error) *error = @"Donor pool write/read verification failed.";
                return NO;
            }
        }
        BOOL exactOwned = dm_donor_pool_owns(self.pool, p, bytes);
        BOOL oversizedOwned = dm_donor_pool_owns(self.pool, p, bytes + 1);
        BOOL freed = dm_donor_pool_free(self.pool, p);
        if (!exactOwned || oversizedOwned || !freed) {
            if (error) *error = @"Donor pool ownership or free check failed.";
            return NO;
        }
    }
    dm_donor_pool_stats stats;
    if (!dm_donor_pool_get_stats(self.pool, &stats) || stats.allocated_bytes ||
        stats.allocation_count || stats.free_bytes != stats.region_bytes) {
        if (error) *error = @"Donor pool did not return to an empty state.";
        return NO;
    }
    if (!dm_donor_pool_destroy(self.pool)) {
        if (error) *error = @"Donor pool refused to close after all allocations were freed.";
        return NO;
    }
    self.pool = NULL;
    return YES;
}

- (BOOL)releaseRegion:(NSString **)error {
    if (self.pool) {
        if (!dm_donor_pool_destroy(self.pool)) {
            if (error) *error = @"Donor pool still has outstanding allocations.";
            return NO;
        }
        self.pool = NULL;
    }
    if (self.mapping != MAP_FAILED) {
        if (munmap(self.mapping, self.mappingSize) != 0) {
            if (error) *error = [NSString stringWithFormat:@"Guest munmap failed (%d).", errno];
            return NO;
        }
        self.mapping = MAP_FAILED;
    }
    if (self.regionFD >= 0) { close(self.regionFD); self.regionFD = -1; }
    if (!self.regionID.length) return YES;

    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL released = NO;
    __block NSString *message = nil;
    [[self proxyWithWait:done] releaseDonorRegionForSession:self.sessionToken regionID:self.regionID
        guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *why) {
            released = ok; message = [why copy]; dispatch_semaphore_signal(done);
        }];
    if (!DMDonorWait(done) || !released) {
        if (error) *error = message ?: @"Host did not acknowledge Donor region release.";
        return NO;
    }
    self.regionReleased = YES;
    self.regionID = nil;
    return YES;
}

- (BOOL)closeSession:(NSString **)error {
    if (!self.sessionToken.length) return YES;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL closed = NO;
    __block NSString *message = nil;
    [[self proxyWithWait:done] closeDonorSession:self.sessionToken reply:^(BOOL ok, NSString *why) {
        closed = ok; message = [why copy]; dispatch_semaphore_signal(done);
    }];
    if (!DMDonorWait(done) || !closed) {
        if (error) *error = message ?: @"Host did not acknowledge Donor session close.";
        return NO;
    }
    self.sessionClosed = YES;
    self.sessionToken = nil;
    return YES;
}

- (BOOL)runWithBootstrap:(NSDictionary *)bootstrap {
    NSXPCListenerEndpoint *endpoint = bootstrap[@"endpoint"];
    NSString *guest = bootstrap[@"guest"];
    self.groupID = bootstrap[@"group"];
    if (![endpoint isKindOfClass:NSXPCListenerEndpoint.class] || !guest.length || !self.groupID.length) return NO;
    self.connection = [[NSXPCConnection alloc] initWithListenerEndpoint:endpoint];
    self.connection.remoteObjectInterface = [NSXPCInterface interfaceWithProtocol:@protocol(DMZNRAMDonorGuestBridgeV1)];
    [self.connection resume];

    NSString *error = nil;
    BOOL ok = [self openSessionForGuest:guest error:&error] &&
              [self requestRegion:&error] &&
              [self confirmMapping:&error] &&
              [self exercisePool:&error] &&
              [self releaseRegion:&error] &&
              [self closeSession:&error];
    if (!ok) {
        fprintf(stderr, "[ZN Donor] startup smoke test failed: %s\n", error.UTF8String ?: "unknown");
        [self cleanup];
        return NO;
    }
    fprintf(stderr, "[ZN Donor] cross-process session, shared mmap, map/release acknowledgements, and allocator smoke test passed (%zu bytes).\n", self.mappingSize);
    [self cleanup];
    return YES;
}

- (BOOL)startPersistentWithBootstrap:(NSDictionary *)bootstrap {
    NSXPCListenerEndpoint *endpoint = bootstrap[@"endpoint"];
    NSString *guest = bootstrap[@"guest"];
    self.groupID = bootstrap[@"group"];
    self.guestBundleID = guest;
    if (![endpoint isKindOfClass:NSXPCListenerEndpoint.class] || !guest.length || !self.groupID.length) return NO;
    self.executionMode = [bootstrap[@"executionMode"] isKindOfClass:NSString.class] ? bootstrap[@"executionMode"] :
                         ([bootstrap[@"guestExtension"] boolValue] ? @"guestExtension" : @"unknown");
    self.connection = [[NSXPCConnection alloc] initWithListenerEndpoint:endpoint];
    self.connection.remoteObjectInterface = [NSXPCInterface interfaceWithProtocol:@protocol(DMZNRAMDonorGuestBridgeV1)];
    self.connectionHealthy = YES;
    __weak DMZNRAMDonorSmoke *weakSelf = self;
    self.connection.interruptionHandler = ^{
        DMZNRAMDonorSmoke *strongSelf = weakSelf;
        if (!strongSelf) return;
        pthread_mutex_lock(&gZNDonorRuntimeLock);
        strongSelf.connectionHealthy = NO;
        strongSelf.pressureLevel = 2;
        gZNDonorPressureLevel = 2;
        [strongSelf cleanupDisconnectedIfEmpty];
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
        fprintf(stderr, "[ZN Donor] Host connection interrupted; existing pointers remain owned until freed.\n");
    };
    self.connection.invalidationHandler = ^{
        DMZNRAMDonorSmoke *strongSelf = weakSelf;
        if (!strongSelf) return;
        pthread_mutex_lock(&gZNDonorRuntimeLock);
        strongSelf.connectionHealthy = NO;
        strongSelf.pressureLevel = 2;
        gZNDonorPressureLevel = 2;
        [strongSelf cleanupDisconnectedIfEmpty];
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
        fprintf(stderr, "[ZN Donor] Host connection invalidated; new allocations use standard fallback.\n");
    };
    [self.connection resume];

    NSString *error = nil;
    if (![self openSessionForGuest:guest error:&error] ||
        ![self requestRegion:&error] ||
        ![self confirmMapping:&error]) {
        fprintf(stderr, "[ZN Donor] runtime session startup failed: %s\n", error.UTF8String ?: "unknown");
        [self cleanup];
        return NO;
    }
    self.pool = dm_donor_pool_create(self.mapping, self.mappingSize, 16);
    if (!self.pool) {
        fprintf(stderr, "[ZN Donor] could not initialize the persistent allocator pool.\n");
        [self cleanup];
        return NO;
    }
    if (!self.connectionHealthy) {
        fprintf(stderr, "[ZN Donor] Host disconnected during startup; refusing to publish the pool.\n");
        [self cleanupDisconnectedIfEmpty];
        [self.connection invalidate];
        self.connection = nil;
        return NO;
    }
    fprintf(stderr, "[ZN Donor] persistent allocator pool ready: %zu bytes; typed UE allocations only; policy=%u..%u bytes, alignment<=%u.\n",
            self.mappingSize, DM_ZN_DONOR_MIN_ALLOCATION, DM_ZN_DONOR_MAX_ALLOCATION, (unsigned)DM_ZN_DONOR_MAX_ALIGNMENT);
    return YES;
}

- (BOOL)stopPersistent {
    if (!self.connection) return YES;
    if (!self.connectionHealthy) {
        [self cleanupDisconnectedIfEmpty];
        return self.pool == NULL && self.mapping == MAP_FAILED;
    }
    dm_donor_pool_stats stats = {0};
    BOOL statsAvailable = self.pool && dm_donor_pool_get_stats(self.pool, &stats);
    if (statsAvailable && stats.allocation_count == 0 && dm_donor_pool_destroy(self.pool)) {
        self.pool = NULL;
        NSString *error = nil;
        BOOL regionReleased = [self releaseRegion:&error];
        if (!regionReleased && self.mapping != MAP_FAILED) {
            fprintf(stderr, "[ZN Donor] runtime release incomplete; retaining mapping: %s\n", error.UTF8String ?: "unknown");
            return NO;
        }
        if (self.sessionToken.length && ![self closeSession:&error])
            fprintf(stderr, "[ZN Donor] session close will be completed by Host disconnect cleanup: %s\n", error.UTF8String ?: "unknown");
    } else if (statsAvailable) {
        // Keep the XPC session and mapping alive if thread-local freed rings or
        // game-owned allocations remain. The next run can reuse the same pool;
        // Host invalidation will clean it only when the guest scene actually exits.
        fprintf(stderr, "[ZN Donor] retaining %zu live allocations (%zu bytes) in the persistent pool.\n",
                stats.allocation_count, stats.allocated_bytes);
        return NO;
    } else {
        fprintf(stderr, "[ZN Donor] could not verify allocator pool state; retaining the mapping rather than unmapping live storage.\n");
        return NO;
    }
    [self.connection invalidate];
    self.connection = nil;
    return YES;
}

- (void)cleanupDisconnectedIfEmpty {
    if (self.connectionHealthy || !self.pool) return;
    dm_donor_pool_stats stats = {0};
    if (!dm_donor_pool_get_stats(self.pool, &stats) || stats.allocation_count != 0) return;
    // Do not unmap a region while any caller-owned pointer remains live.
    if (self.mapping != MAP_FAILED) {
        if (munmap(self.mapping, self.mappingSize) != 0) {
            fprintf(stderr, "[ZN Donor] disconnected cleanup munmap failed (%d); retaining mapping.\n", errno);
            return;
        }
        self.mapping = MAP_FAILED;
    }
    if (!dm_donor_pool_destroy(self.pool)) return;
    self.pool = NULL;
    if (self.regionFD >= 0) { close(self.regionFD); self.regionFD = -1; }
    NSXPCConnection *connection = self.connection;
    self.connection = nil;
    if (connection) dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        [connection invalidate];
    });
    fprintf(stderr, "[ZN Donor] disconnected region safely unmapped after its last allocation was freed.\n");
}

- (void)cleanup {
    if (self.pool) {
        // The smoke test owns every allocation it creates; a failed test may leave one,
        // so free-space reclamation is delegated to closing the entire process session.
        dm_donor_pool_destroy(self.pool);
        self.pool = NULL;
    }
    BOOL guestUnmapped = self.mapping == MAP_FAILED;
    if (self.mapping != MAP_FAILED) {
        if (munmap(self.mapping, self.mappingSize) == 0) {
            self.mapping = MAP_FAILED;
            guestUnmapped = YES;
        } else {
            fprintf(stderr, "[ZN Donor] cleanup munmap failed (%d); refusing to acknowledge release.\n", errno);
        }
    }
    if (self.regionFD >= 0) { close(self.regionFD); self.regionFD = -1; }
    if (guestUnmapped && self.regionID.length && self.sessionToken.length && !self.regionReleased) {
        // If Guest mapping is gone, the Host can safely retire this session-owned file.
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        [[self proxyWithWait:done] releaseDonorRegionForSession:self.sessionToken regionID:self.regionID
            guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *why) {
                (void)ok; (void)why; dispatch_semaphore_signal(done);
            }];
        DMDonorWait(done);
    }
    if (self.sessionToken.length && !self.sessionClosed) {
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        [[self proxyWithWait:done] closeDonorSession:self.sessionToken reply:^(BOOL ok, NSString *why) {
            (void)ok; (void)why; dispatch_semaphore_signal(done);
        }];
        DMDonorWait(done);
    }
    [self.connection invalidate];
    self.connection = nil;
}
@end

static DMZNRAMDonorSmoke *gZNDonorRuntime;
static DMZNRAMDonorSmoke *gZNDonorTelemetryRuntime;

static NSDictionary *DMZNCopyDonorBootstrap(void) {
    Class provider = NSClassFromString(@"ZNLiveProcessDonorBootstrap");
    SEL selector = NSSelectorFromString(@"copyBootstrap");
    if (!provider || ![provider respondsToSelector:selector]) return nil;
    NSDictionary *(*sendBootstrap)(id, SEL) = (NSDictionary *(*)(id, SEL))objc_msgSend;
    return sendBootstrap(provider, selector);
}

void dm_zn_donor_startup_smoke_test(void) {
    @autoreleasepool {
        NSDictionary *bootstrap = DMZNCopyDonorBootstrap();
        if (!bootstrap || ![bootstrap[@"test"] boolValue]) return;
        DMZNRAMDonorSmoke *test = [DMZNRAMDonorSmoke new];
        [test runWithBootstrap:bootstrap];
    }
}

void dm_zn_donor_runtime_startup(void) {
    fprintf(stderr, "[ZN Donor] dm_zn_donor_runtime_startup entered.\n");
    @autoreleasepool {
        NSDictionary *bootstrap = DMZNCopyDonorBootstrap();
        if (!bootstrap) {
            fprintf(stderr, "[ZN Donor] no LiveProcess bootstrap; standard allocator fallback remains active.\n");
            return;
        }
        // FPS telemetry is independent of Donor opt-in: start the publisher for
        // every bootstrapped guest so the HUD can show measured on-screen FPS.
        NSString *telemetryGroup = bootstrap[@"group"];
        NSString *telemetryGuest = bootstrap[@"guest"];
        if (telemetryGroup.length && telemetryGuest.length && !gZNDonorTelemetryRuntime) {
            DMZNRAMDonorSmoke *publisher = [DMZNRAMDonorSmoke new];
            publisher.groupID = telemetryGroup;
            publisher.guestBundleID = telemetryGuest;
            gZNDonorTelemetryRuntime = publisher;
            [publisher publishTelemetry];
            [publisher startTelemetry];
        }
        if (![bootstrap[@"enabled"] boolValue]) {
            fprintf(stderr, "[ZN Donor] runtime opt-in is disabled; standard allocator remains active.\n");
            return;
        }
        pthread_mutex_lock(&gZNDonorRuntimeLock);
        if (gZNDonorRuntime && !gZNDonorRuntime.pool &&
            gZNDonorRuntime.mapping == MAP_FAILED && !gZNDonorRuntime.connection)
            gZNDonorRuntime = nil;
        if (gZNDonorRuntime || gZNDonorStarting) {
            fprintf(stderr, "[ZN Donor] runtime already initialized or starting.\n");
            pthread_mutex_unlock(&gZNDonorRuntimeLock);
            return;
        }
        gZNDonorStarting = YES;
        pthread_mutex_unlock(&gZNDonorRuntimeLock);

        // Do not hold the allocator lock across XPC handshakes. If the Host is
        // unavailable, the bridge error handler can wake the startup wait and
        // all concurrent allocations continue to use the standard allocator.
        DMZNRAMDonorSmoke *runtime = [DMZNRAMDonorSmoke new];
        BOOL started = [runtime startPersistentWithBootstrap:bootstrap];

        pthread_mutex_lock(&gZNDonorRuntimeLock);
        gZNDonorStarting = NO;
        if (started && runtime.connectionHealthy && runtime.pool) {
            gZNDonorRuntime = runtime;
        } else {
            runtime.connectionHealthy = NO;
            runtime.pressureLevel = 2;
            if (runtime.pool) [runtime cleanupDisconnectedIfEmpty];
            fprintf(stderr, "[ZN Donor] startup failed safely; standard allocator fallback remains active.\n");
        }
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
        if (started && runtime.connectionHealthy && runtime.pool) {
            [runtime publishTelemetry];
            [runtime startTelemetry];
        }
    }
}
void dm_zn_donor_runtime_shutdown(void) {
    @autoreleasepool {
        pthread_mutex_lock(&gZNDonorRuntimeLock);
        DMZNRAMDonorSmoke *runtime = gZNDonorRuntime;
        if (runtime) {
            if ([runtime stopPersistent]) gZNDonorRuntime = nil;
            else runtime.shutdownRequested = YES;
        }
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
    }
}

void *dm_zn_donor_alloc_typed(size_t size, size_t alignment,
                              dm_zn_donor_allocation_type type,
                              dm_zn_donor_lifetime lifetime) {
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    if (!dm_zn_donor_policy_allows_at_pressure(size, alignment, type, lifetime,
                                                gZNDonorPressureLevel)) {
        gZNDonorFallbacks++;
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
        return NULL;
    }
    if (!gZNDonorRuntime || !gZNDonorRuntime.pool ||
        !gZNDonorRuntime.connectionHealthy || gZNDonorRuntime.pressureLevel > 0) {
        gZNDonorAllocMisses++;
        gZNDonorFallbacks++;
        pthread_mutex_unlock(&gZNDonorRuntimeLock);
        return NULL;
    }
    void *result = dm_donor_pool_alloc(gZNDonorRuntime.pool, size, alignment);
    if (result) gZNDonorAllocHits++;
    else {
        gZNDonorAllocMisses++;
        gZNDonorFallbacks++;
    }
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
    return result;
}

void *dm_zn_donor_alloc(size_t size, size_t alignment) {
    return dm_zn_donor_alloc_typed(size, alignment,
        DM_ZN_DONOR_ALLOC_UE_GENERAL, DM_ZN_DONOR_LIFETIME_EXPLICIT_FREE);
}

void dm_zn_donor_free(void *address) {
    if (!address) return;
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    if (gZNDonorRuntime.pool && dm_donor_pool_free(gZNDonorRuntime.pool, address)) {
        if (!gZNDonorRuntime.connectionHealthy)
            [gZNDonorRuntime cleanupDisconnectedIfEmpty];
        if (gZNDonorRuntime.shutdownRequested) {
            dm_donor_pool_stats stats = {0};
            if (gZNDonorRuntime.pool &&
                dm_donor_pool_get_stats(gZNDonorRuntime.pool, &stats) &&
                stats.allocation_count == 0 &&
                [gZNDonorRuntime stopPersistent])
                gZNDonorRuntime = nil;
        }
        if (gZNDonorRuntime && !gZNDonorRuntime.pool &&
            gZNDonorRuntime.mapping == MAP_FAILED && !gZNDonorRuntime.connection)
            gZNDonorRuntime = nil; // next startup may establish a fresh Host session
    }
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
}

int dm_zn_donor_owns(const void *address) {
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    int result = gZNDonorRuntime.pool ? dm_donor_pool_owns(gZNDonorRuntime.pool, address, 1) : 0;
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
    return result;
}

size_t dm_zn_donor_allocation_size(const void *address) {
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    size_t result = gZNDonorRuntime.pool ? dm_donor_pool_allocation_size(gZNDonorRuntime.pool, address) : 0;
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
    return result;
}


void dm_zn_donor_copy_stats(dm_zn_donor_stats *stats) {
    if (!stats) return;
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    *stats = (dm_zn_donor_stats){
        .alloc_hits = gZNDonorAllocHits,
        .alloc_misses = gZNDonorAllocMisses,
        .fallback_count = gZNDonorFallbacks,
        .pressure_level = gZNDonorPressureLevel
    };
    if (gZNDonorRuntime) {
        stats->connected = gZNDonorRuntime.connectionHealthy;
        stats->execution_mode = [gZNDonorRuntime.executionMode isEqualToString:@"inProcess"] ? 1 :
                                ([gZNDonorRuntime.executionMode isEqualToString:@"guestExtension"] ? 2 : 0);
        stats->ready = gZNDonorRuntime.pool != NULL && gZNDonorRuntime.connectionHealthy;
        if (gZNDonorRuntime.pool) {
            dm_donor_pool_stats pool = {0};
            if (dm_donor_pool_get_stats(gZNDonorRuntime.pool, &pool)) {
                stats->region_bytes = pool.region_bytes;
                stats->allocated_bytes = pool.allocated_bytes;
                stats->free_bytes = pool.free_bytes;
                stats->high_water_bytes = pool.high_water_bytes;
                stats->active_allocations = pool.allocation_count;
            }
        }
    }
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
}

void dm_zn_donor_set_pressure(int level) {
    if (level < 0) level = 0;
    if (level > 2) level = 2;
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    int changed = level != gZNDonorPressureLevel;
    gZNDonorPressureLevel = level;
    if (gZNDonorRuntime) gZNDonorRuntime.pressureLevel = level;
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
    if (changed) fprintf(stderr, "[ZN Donor] memory pressure level=%d; new allocations %s.\n",
                         level, level ? "fall back to standard allocator" : "may use eligible donor blocks");
}

// The caller supplies only intervals obtained from Metal's actual presentedTime
// callbacks (not the configured FPS cap or the number of submitted frames).
void dm_zn_fps_note_presented_interval(double interval_ms) {
    if (interval_ms > 0.0 && interval_ms < 1000.0)
        atomic_fetch_add(&gZNPresentedIntervals, 1);
}
