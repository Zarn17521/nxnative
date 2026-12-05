#include "../dm.h"

// Test-only: this executable has no SDK modules to enumerate.
int dm_sdk_modules(module_t **out, int max) {
    (void)out;
    (void)max;
    return 0;
}
