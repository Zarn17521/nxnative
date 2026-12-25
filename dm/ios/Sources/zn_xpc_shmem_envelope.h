#import <Foundation/Foundation.h>
#include <xpc/xpc.h>
#include <sys/types.h>

NS_ASSUME_NONNULL_BEGIN

/// A narrowly scoped NSSecureCoding envelope for an XPC shared-memory object.
///
/// This is an isolated transport prototype. It is not wired into the production
/// Donor bridge until a two-process NSXPC round-trip test passes on-device.
@interface DMZNXPCShmemEnvelope : NSObject <NSSecureCoding>

@property(nonatomic, readonly) uint64_t declaredLength;

/// Boxes an existing MAP_SHARED mapping. The caller retains ownership of mapping.
- (nullable instancetype)initWithSharedMapping:(void *)mapping
                                        length:(size_t)length;

/// Maps the received XPC shmem object and verifies its exact declared length.
/// On success, caller owns the returned mapping and must munmap it.
- (BOOL)mapVerifiedRegion:(void * _Nullable * _Nonnull)outMapping
                   length:(size_t * _Nonnull)outLength
                    error:(NSError * _Nullable * _Nullable)error;

@end

NS_ASSUME_NONNULL_END
