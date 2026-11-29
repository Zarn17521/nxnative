// A probe, not a test: prints Metal's sparse tile shapes of this GPU (nvn_sparse_probe.h). Not in `make run` (no t_ prefix). It makes no texture and runs no GPU work.
//   make GAME=<id> -C dm/gfx/tests probe_sparse_tiles && dm/gfx/tests/probe_sparse_tiles
// On an iPhone: DM_PROBE_SPARSE=1 in the app's environment writes the same table to log.txt at startup (nvn_mtl.m)
#include "../nvn/nvn_sparse_probe.h"
static void to_stdout(const char *l, void *ctx) { (void)ctx; puts(l); }
int main(void) { @autoreleasepool { id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { puts("no Metal device"); return 1; } dm_probe_sparse_tiles(dev, to_stdout, NULL); } return 0; }
