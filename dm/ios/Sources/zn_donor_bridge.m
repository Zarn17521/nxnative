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

@interface DMZNRAMDonorSmoke : NSObject
@property(nonatomic, strong) NSXPCConnection *connection;
@property(nonatomic, copy) NSString *sessionToken;
@property(nonatomic) uint64_t providerMaximumBytes;
@property(nonatomic, copy) NSString *regionID;
@property(nonatomic, copy) NSString *groupID;
@property(nonatomic) int regionFD;
@property(nonatomic) void *mapping;
@property(nonatomic) size_t mappingSize;
@property(nonatomic) BOOL regionReleased;
@property(nonatomic) BOOL sessionClosed;
@property(nonatomic) dm_donor_pool *pool;
- (BOOL)runWithBootstrap:(NSDictionary *)bootstrap;
- (id<DMZNRAMDonorGuestBridgeV1>)proxy;
- (void)cleanup;
@end

@implementation DMZNRAMDonorSmoke
- (instancetype)init {
    self = [super init];
    if (self) { _regionFD = -1; _mapping = MAP_FAILED; }
    return self;
}

- (id<DMZNRAMDonorGuestBridgeV1>)proxy {
    return (id<DMZNRAMDonorGuestBridgeV1>)[self.connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
        fprintf(stderr, "[ZN Donor] XPC error: %s\n", error.localizedDescription.UTF8String ?: "unknown");
    }];
}

- (BOOL)openSessionForGuest:(NSString *)guest error:(NSString **)error {
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL accepted = NO;
    __block NSString *token = nil, *message = nil;
    [[self proxy] openDonorSessionForGuestBundleID:guest protocolVersion:1
        requestedFeatures:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]
        reply:^(BOOL ok, NSString *session, NSUInteger version, uint64_t maximumBytes, NSArray<NSString *> *features, NSString *why) {
            accepted = ok && session.length && version == 1 && maximumBytes >= (16ull << 20) &&
                       maximumBytes <= SIZE_MAX &&
                       [features containsObject:@"shared-region-v1"] &&
                       [features containsObject:@"explicit-map-ack"] &&
                       [features containsObject:@"explicit-release-ack"];
            token = [session copy];
            self.providerMaximumBytes = maximumBytes;
            message = [why copy];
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
    uint64_t minimumBytes = (16ull << 20);
    uint64_t preferredBytes = self.providerMaximumBytes;
    if (preferredBytes < minimumBytes || preferredBytes > SIZE_MAX) {
        if (error) *error = @"Provider capacity is below the minimum Donor pool size.";
        return NO;
    }
    [[self proxy] requestDonorRegionForSession:self.sessionToken minimumBytes:minimumBytes
        preferredBytes:preferredBytes alignment:4096 purpose:@"nxnative-ue-allocator"
        reply:^(BOOL ok, NSString *regionID, NSString *path, uint64_t size, NSString *why) {
            accepted = ok && regionID.length && size >= minimumBytes && size <= preferredBytes;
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
    [[self proxy] confirmDonorRegionMappedForSession:self.sessionToken regionID:self.regionID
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
    [[self proxy] releaseDonorRegionForSession:self.sessionToken regionID:self.regionID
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
    [[self proxy] closeDonorSession:self.sessionToken reply:^(BOOL ok, NSString *why) {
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
    if (![endpoint isKindOfClass:NSXPCListenerEndpoint.class] || !guest.length || !self.groupID.length) return NO;
    self.connection = [[NSXPCConnection alloc] initWithListenerEndpoint:endpoint];
    self.connection.remoteObjectInterface = [NSXPCInterface interfaceWithProtocol:@protocol(DMZNRAMDonorGuestBridgeV1)];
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
    fprintf(stderr, "[ZN Donor] persistent allocator pool ready: %zu bytes; Unreal allocations may use it with normal malloc fallback.\n", self.mappingSize);
    return YES;
}

- (BOOL)stopPersistent {
    if (!self.connection) return YES;
    dm_donor_pool_stats stats = {0};
    BOOL statsAvailable = self.pool && dm_donor_pool_get_stats(self.pool, &stats);
    if (statsAvailable && stats.allocation_count == 0 && dm_donor_pool_destroy(self.pool)) {
        self.pool = NULL;
        NSString *error = nil;
        if ([self releaseRegion:&error]) {
            [self closeSession:&error];
        } else {
            fprintf(stderr, "[ZN Donor] runtime release incomplete: %s\n", error.UTF8String ?: "unknown");
        }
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
            fprintf(stderr, "[ZN Donor] cleanup munmap failed (%d); refusing to acknowledge release.\\n", errno);
        }
    }
    if (self.regionFD >= 0) { close(self.regionFD); self.regionFD = -1; }
    if (guestUnmapped && self.regionID.length && self.sessionToken.length && !self.regionReleased) {
        // If Guest mapping is gone, the Host can safely retire this session-owned file.
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        [[self proxy] releaseDonorRegionForSession:self.sessionToken regionID:self.regionID
            guestUnmapConfirmed:YES reply:^(BOOL ok, NSString *why) {
                (void)ok; (void)why; dispatch_semaphore_signal(done);
            }];
        DMDonorWait(done);
    }
    if (self.sessionToken.length && !self.sessionClosed) {
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        [[self proxy] closeDonorSession:self.sessionToken reply:^(BOOL ok, NSString *why) {
            (void)ok; (void)why; dispatch_semaphore_signal(done);
        }];
        DMDonorWait(done);
    }
    [self.connection invalidate];
    self.connection = nil;
}
@end

static pthread_mutex_t gZNDonorRuntimeLock = PTHREAD_MUTEX_INITIALIZER;
static DMZNRAMDonorSmoke *gZNDonorRuntime;

static NSDictionary *DMZNCopyDonorBootstrap(void) {
    Class provider = NSClassFromString(@"ZNLiveProcessDonorBootstrap");
    SEL selector = NSSelectorFromString(@"copyBootstrap");
    if (!provider || ![provider respondsToSelector:selector]) return nil;
    NSDictionary *(*sendBootstrap)(id, SEL) = (NSDictionary *(*)(id, SEL))objc_msgSend;
    return sendBootstrap(provider, selector);
}

void dm_zn_donor_startup_smoke_test(void) {
    NSDictionary *bootstrap = DMZNCopyDonorBootstrap();
    if (!bootstrap || ![bootstrap[@"test"] boolValue]) return;
    @autoreleasepool {
        DMZNRAMDonorSmoke *test = [DMZNRAMDonorSmoke new];
        [test runWithBootstrap:bootstrap];
    }
}

void dm_zn_donor_runtime_startup(void) {
    NSDictionary *bootstrap = DMZNCopyDonorBootstrap();
    if (!bootstrap || ![bootstrap[@"enabled"] boolValue]) return;
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    if (!gZNDonorRuntime) {
        DMZNRAMDonorSmoke *runtime = [DMZNRAMDonorSmoke new];
        if ([runtime startPersistentWithBootstrap:bootstrap]) gZNDonorRuntime = runtime;
    }
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
}

void dm_zn_donor_runtime_shutdown(void) {
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    DMZNRAMDonorSmoke *runtime = gZNDonorRuntime;
    if (runtime && [runtime stopPersistent]) gZNDonorRuntime = nil;
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
}

void *dm_zn_donor_alloc(size_t size, size_t alignment) {
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    void *result = gZNDonorRuntime.pool ? dm_donor_pool_alloc(gZNDonorRuntime.pool, size, alignment) : NULL;
    pthread_mutex_unlock(&gZNDonorRuntimeLock);
    return result;
}

void dm_zn_donor_free(void *address) {
    if (!address) return;
    pthread_mutex_lock(&gZNDonorRuntimeLock);
    if (gZNDonorRuntime.pool) dm_donor_pool_free(gZNDonorRuntime.pool, address);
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
