#import "zn_donor_transport.h"
#import <Foundation/Foundation.h>
#import <dlfcn.h>
#import <fcntl.h>
#import <sys/mman.h>
#import <sys/stat.h>
#import <unistd.h>
#import <errno.h>
#import <stdint.h>
#import <string.h>

static const NSUInteger DMZNDonorProtocolVersion = 1;
static const uint64_t DMZNDonorSmokeBytes = 16ull * 1024ull * 1024ull;

@protocol DMZNDonorGuestBridgeV1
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

typedef CFDictionaryRef (*DMZNDonorBootstrapFunction)(void);

static BOOL DMZNDonorWait(dispatch_semaphore_t semaphore) {
    return dispatch_semaphore_wait(semaphore,
        dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC)) == 0;
}

static NSDictionary *DMZNCopyBootstrap(void) {
    DMZNDonorBootstrapFunction copyBootstrap =
        (DMZNDonorBootstrapFunction)dlsym(RTLD_DEFAULT, "ZNLiveProcessCopyDonorBootstrap");
    if (!copyBootstrap) {
        fprintf(stderr, "[ZN Donor] LiveProcess bootstrap C ABI is not exported; Donor remains unavailable.\n");
        return nil;
    }
    CFDictionaryRef copied = copyBootstrap();
    return copied ? CFBridgingRelease(copied) : nil;
}

static BOOL DMZNDonorCallOpen(NSXPCConnection *connection, NSString *guest,
                              NSString **sessionOut, NSString **errorOut) {
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL accepted = NO;
    __block NSString *session = nil, *message = nil;
    id<DMZNDonorGuestBridgeV1> proxy =
        (id<DMZNDonorGuestBridgeV1>)[connection remoteObjectProxyWithErrorHandler:^(NSError *error) {
            message = error.localizedDescription;
            dispatch_semaphore_signal(done);
        }];
    [proxy openDonorSessionForGuestBundleID:guest
                            protocolVersion:DMZNDonorProtocolVersion
                         requestedFeatures:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]
                                     reply:^(BOOL ok, NSString *token, NSUInteger version,
                                             uint64_t maximumBytes, NSArray<NSString *> *features, NSString *why) {
        NSSet *required = [NSSet setWithArray:@[@"shared-region-v1", @"explicit-map-ack", @"explicit-release-ack"]];
        accepted = ok && token.length && version == DMZNDonorProtocolVersion &&
                   maximumBytes >= DMZNDonorSmokeBytes &&
                   [required isSubsetOfSet:[NSSet setWithArray:features ?: @[]]];
        session = [token copy];
        message = [why copy];
        dispatch_semaphore_signal(done);
    }];
    if (!DMZNDonorWait(done) || !accepted) {
        if (errorOut) *errorOut = message ?: @"Host rejected the versioned Donor session.";
        return NO;
    }
    if (sessionOut) *sessionOut = session;
    return YES;
}

void dm_zn_donor_transport_smoke_test(void) {
    @autoreleasepool {
        NSDictionary *bootstrap = DMZNCopyBootstrap();
        if (!bootstrap) {
            fprintf(stderr, "[ZN Donor] no bootstrap; native allocator remains unchanged.\n");
            return;
        }
        if (![bootstrap[@"enabled"] boolValue]) {
            fprintf(stderr, "[ZN Donor] opt-in disabled; transport smoke test skipped.\n");
            return;
        }
        NSXPCListenerEndpoint *endpoint = bootstrap[@"endpoint"];
        NSString *group = bootstrap[@"group"];
        NSString *guest = bootstrap[@"guest"];
        if (![endpoint isKindOfClass:NSXPCListenerEndpoint.class] ||
            !group.length || !guest.length) {
            fprintf(stderr, "[ZN Donor] bootstrap fields invalid; native allocator remains unchanged.\n");
            return;
        }

        NSXPCConnection *connection = [[NSXPCConnection alloc] initWithListenerEndpoint:endpoint];
        connection.remoteObjectInterface =
            [NSXPCInterface interfaceWithProtocol:@protocol(DMZNDonorGuestBridgeV1)];
        [connection resume];

        __block NSString *session = nil, *regionID = nil, *relativePath = nil;
        NSString *error = nil;
        int regionFD = -1;
        void *mapping = MAP_FAILED;
        size_t mappingSize = 0;
        BOOL regionReleased = NO, sessionClosed = NO;

        BOOL ok = DMZNDonorCallOpen(connection, guest, &session, &error);
        if (ok) {
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block BOOL accepted = NO;
            __block uint64_t bytes = 0;
            __block NSString *why = nil;
            id<DMZNDonorGuestBridgeV1> proxy =
                (id<DMZNDonorGuestBridgeV1>)[connection remoteObjectProxyWithErrorHandler:^(NSError *e) {
                    why = e.localizedDescription; dispatch_semaphore_signal(done);
                }];
            [proxy requestDonorRegionForSession:session minimumBytes:DMZNDonorSmokeBytes
                                 preferredBytes:DMZNDonorSmokeBytes alignment:4096
                                        purpose:@"nxnative-transport-smoke"
                                          reply:^(BOOL granted, NSString *rid, NSString *path,
                                                  uint64_t size, NSString *message) {
                accepted = granted && rid.length && path.length && size == DMZNDonorSmokeBytes;
                regionID = [rid copy]; relativePath = [path copy]; bytes = size; why = [message copy];
                dispatch_semaphore_signal(done);
            }];
            ok = DMZNDonorWait(done) && accepted;
            if (!ok) error = why ?: @"Host did not grant the bounded smoke-test region.";
            mappingSize = (size_t)bytes;
        }

        if (ok) {
            NSArray<NSString *> *parts = [relativePath componentsSeparatedByString:@"/"];
            BOOL safePath = parts.count == 4 && [parts[0] isEqualToString:@"Library"] &&
                [parts[1] isEqualToString:@"StrataDonor"] && [parts[2] isEqualToString:@"Regions"] &&
                [parts[3].pathExtension isEqualToString:@"region"] &&
                [[NSUUID alloc] initWithUUIDString:parts[3].stringByDeletingPathExtension] != nil;
            NSURL *root = [NSFileManager.defaultManager containerURLForSecurityApplicationGroupIdentifier:group];
            if (!safePath || !root) {
                ok = NO; error = @"Host returned an unsafe path or App Group is unavailable.";
            } else {
                int rootFD = open(root.fileSystemRepresentation, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
                int libraryFD = rootFD >= 0 ? openat(rootFD, "Library", O_RDONLY | O_DIRECTORY | O_NOFOLLOW) : -1;
                int donorFD = libraryFD >= 0 ? openat(libraryFD, "StrataDonor", O_RDONLY | O_DIRECTORY | O_NOFOLLOW) : -1;
                int regionsFD = donorFD >= 0 ? openat(donorFD, "Regions", O_RDONLY | O_DIRECTORY | O_NOFOLLOW) : -1;
                if (rootFD >= 0) close(rootFD);
                if (libraryFD >= 0) close(libraryFD);
                if (donorFD >= 0) close(donorFD);
                regionFD = regionsFD >= 0 ? openat(regionsFD, parts[3].fileSystemRepresentation, O_RDWR | O_NOFOLLOW) : -1;
                if (regionsFD >= 0) close(regionsFD);
                struct stat st;
                if (regionFD < 0 || fstat(regionFD, &st) != 0 || !S_ISREG(st.st_mode) ||
                    st.st_size < 0 || (uint64_t)st.st_size != DMZNDonorSmokeBytes) {
                    ok = NO; error = [NSString stringWithFormat:@"Donor backing file validation failed (%d).", errno];
                } else {
                    mapping = mmap(NULL, mappingSize, PROT_READ | PROT_WRITE, MAP_SHARED, regionFD, 0);
                    if (mapping == MAP_FAILED) {
                        ok = NO; error = [NSString stringWithFormat:@"Donor mmap failed (%d).", errno];
                    }
                }
            }
        }

        if (ok) {
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block BOOL mappedConfirmed = NO;
            __block NSString *why = nil;
            id<DMZNDonorGuestBridgeV1> proxy =
                (id<DMZNDonorGuestBridgeV1>)[connection remoteObjectProxyWithErrorHandler:^(NSError *e) {
                    why = e.localizedDescription; dispatch_semaphore_signal(done);
                }];
            [proxy confirmDonorRegionMappedForSession:session regionID:regionID
                                      guestMappedBytes:(uint64_t)mappingSize
                                                 reply:^(BOOL accepted, NSString *message) {
                mappedConfirmed = accepted;
                why = [message copy];
                dispatch_semaphore_signal(done);
            }];
            ok = DMZNDonorWait(done) && mappedConfirmed;
            if (!ok) error = why ?: @"Host did not acknowledge the guest mapping.";
        }

        if (ok) {
            uint8_t *bytes = mapping;
            static const uint8_t marker[] = {'Z','N','N','X','D','O','N','O','R'};
            memcpy(bytes, marker, sizeof(marker));
            for (size_t i = 0; i < sizeof(marker); i++) {
                if (bytes[i] != marker[i]) { ok = NO; error = @"Shared mapping read/write verification failed."; break; }
            }
        }

        BOOL guestUnmapped = mapping == MAP_FAILED;
        if (mapping != MAP_FAILED) {
            if (munmap(mapping, mappingSize) == 0) {
                mapping = MAP_FAILED;
                guestUnmapped = YES;
            } else {
                ok = NO;
                guestUnmapped = NO;
                error = [NSString stringWithFormat:@"Guest munmap failed (%d); refusing release acknowledgement.", errno];
            }
        }
        if (regionFD >= 0) { close(regionFD); regionFD = -1; }

        if (regionID.length && session.length && guestUnmapped) {
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block BOOL released = NO;
            __block NSString *why = nil;
            id<DMZNDonorGuestBridgeV1> proxy =
                (id<DMZNDonorGuestBridgeV1>)[connection remoteObjectProxyWithErrorHandler:^(NSError *e) {
                    why = e.localizedDescription; dispatch_semaphore_signal(done);
                }];
            [proxy releaseDonorRegionForSession:session regionID:regionID guestUnmapConfirmed:YES
                                          reply:^(BOOL success, NSString *message) {
                released = success; why = [message copy]; dispatch_semaphore_signal(done);
            }];
            regionReleased = DMZNDonorWait(done) && released;
            if (!regionReleased) { ok = NO; error = why ?: @"Host did not acknowledge region release."; }
        }

        if (session.length && (!regionID.length || regionReleased)) {
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block BOOL closed = NO;
            __block NSString *why = nil;
            id<DMZNDonorGuestBridgeV1> proxy =
                (id<DMZNDonorGuestBridgeV1>)[connection remoteObjectProxyWithErrorHandler:^(NSError *e) {
                    why = e.localizedDescription; dispatch_semaphore_signal(done);
                }];
            [proxy closeDonorSession:session reply:^(BOOL success, NSString *message) {
                closed = success; why = [message copy]; dispatch_semaphore_signal(done);
            }];
            sessionClosed = DMZNDonorWait(done) && closed;
            if (!sessionClosed) { ok = NO; if (!error) error = why ?: @"Host did not acknowledge session close."; }
        }

        [connection invalidate];
        if (ok) {
            fprintf(stderr, "[ZN Donor] transport smoke PASS: authenticated session, 16 MiB shared mmap, write/read, release and close. No game allocator was redirected.\n");
        } else {
            fprintf(stderr, "[ZN Donor] transport smoke unavailable/failed: %s. Native allocator remains unchanged.\n",
                    error.UTF8String ?: "unknown");
        }
    }
}
