#import "zn_xpc_shmem_envelope.h"
#include <sys/mman.h>
#include <stdint.h>

static NSString * const DMZNXPCShmemErrorDomain = @"com.zn.donor.xpc-shmem";

typedef NS_ENUM(NSInteger, DMZNXPCShmemError) {
    DMZNXPCShmemErrorInvalidInput = 1,
    DMZNXPCShmemErrorWrongCoder,
    DMZNXPCShmemErrorWrongObjectType,
    DMZNXPCShmemErrorMapFailed,
    DMZNXPCShmemErrorLengthMismatch,
};

@interface DMZNXPCShmemEnvelope () {
    xpc_object_t _sharedMemory;
}
@property(nonatomic, readwrite) uint64_t declaredLength;
@end

@implementation DMZNXPCShmemEnvelope

+ (BOOL)supportsSecureCoding {
    return YES;
}

- (nullable instancetype)initWithSharedMapping:(void *)mapping length:(size_t)length {
    if (!mapping || mapping == MAP_FAILED || length == 0) return nil;

    self = [super init];
    if (!self) return nil;

    // xpc_shmem_create requires an existing MAP_SHARED mapping. It does not
    // convert malloc/private memory into shareable storage.
    _sharedMemory = xpc_shmem_create(mapping, length);
    if (!_sharedMemory || xpc_get_type(_sharedMemory) != XPC_TYPE_SHMEM) {
        if (_sharedMemory) {
            xpc_release(_sharedMemory);
            _sharedMemory = NULL;
        }
        return nil;
    }
    _declaredLength = (uint64_t)length;
    return self;
}

- (nullable instancetype)initWithCoder:(NSCoder *)coder {
    if (![coder isKindOfClass:NSXPCCoder.class]) return nil;

    NSNumber *lengthNumber = [coder decodeObjectOfClass:NSNumber.class forKey:@"length"];
    if (![lengthNumber isKindOfClass:NSNumber.class]) return nil;
    unsigned long long length = lengthNumber.unsignedLongLongValue;
    if (length == 0 || length > SIZE_MAX) return nil;

    xpc_object_t object = [(NSXPCCoder *)coder decodeXPCObjectOfType:XPC_TYPE_SHMEM
                                                              forKey:@"shared-memory"];
    if (!object || xpc_get_type(object) != XPC_TYPE_SHMEM) return nil;

    self = [super init];
    if (!self) return nil;
    _sharedMemory = xpc_retain(object);
    _declaredLength = (uint64_t)length;
    return self;
}

- (void)encodeWithCoder:(NSCoder *)coder {
    if (![coder isKindOfClass:NSXPCCoder.class] || !_sharedMemory ||
        xpc_get_type(_sharedMemory) != XPC_TYPE_SHMEM) {
        [NSException raise:NSInvalidArgumentException
                    format:@"DMZNXPCShmemEnvelope requires NSXPCCoder and XPC_TYPE_SHMEM."];
    }

    [(NSXPCCoder *)coder encodeXPCObject:_sharedMemory forKey:@"shared-memory"];
    [coder encodeObject:@(self.declaredLength) forKey:@"length"];
}

- (BOOL)mapVerifiedRegion:(void * _Nullable * _Nonnull)outMapping
                   length:(size_t * _Nonnull)outLength
                    error:(NSError * _Nullable * _Nullable)error {
    if (outMapping) *outMapping = NULL;
    if (outLength) *outLength = 0;

    if (!outMapping || !outLength || !_sharedMemory ||
        xpc_get_type(_sharedMemory) != XPC_TYPE_SHMEM) {
        if (error) *error = [NSError errorWithDomain:DMZNXPCShmemErrorDomain
                                                code:DMZNXPCShmemErrorInvalidInput
                                            userInfo:@{NSLocalizedDescriptionKey:
                                                @"Missing output pointers or invalid XPC shared-memory object."}];
        return NO;
    }

    void *mapping = NULL;
    size_t mappedLength = xpc_shmem_map(_sharedMemory, &mapping);
    if (mappedLength == 0 || !mapping || mapping == MAP_FAILED) {
        if (error) *error = [NSError errorWithDomain:DMZNXPCShmemErrorDomain
                                                code:DMZNXPCShmemErrorMapFailed
                                            userInfo:@{NSLocalizedDescriptionKey:
                                                @"xpc_shmem_map could not map the shared region."}];
        return NO;
    }

    if ((uint64_t)mappedLength != self.declaredLength) {
        munmap(mapping, mappedLength);
        if (error) *error = [NSError errorWithDomain:DMZNXPCShmemErrorDomain
                                                code:DMZNXPCShmemErrorLengthMismatch
                                            userInfo:@{NSLocalizedDescriptionKey:
                                                @"Mapped shared-memory length differs from the declared grant."}];
        return NO;
    }

    *outMapping = mapping;
    *outLength = mappedLength;
    return YES;
}

- (void)dealloc {
    if (_sharedMemory) {
        xpc_release(_sharedMemory);
        _sharedMemory = NULL;
    }
}

@end
