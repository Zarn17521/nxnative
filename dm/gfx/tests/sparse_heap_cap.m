// The no-BC budget counts the placement heaps behind sparse tiles with the textures made whole (nvn_nobc_sparse.inc nobc_heap_refuse, nobc_heap_made, whole_admit), at a size that cannot hurt a Mac: BC is forced
// off, the budget is 20 MB and the heaps are 16 MB (DM_NVN_SPARSE_HEAP_MB), so the first heap fits and a second is refused; the texture is the 1:1 case of sparse_bc_astc (8192x8192 BC3, 64 MB of address space,
// nothing made whole), 257 of its 64 KB tiles are mapped (256 fit a heap) and everything else is a few MB. Not a t_ test: not in `make run`. Run by hand:
//   make -C dm/gfx/tests GAME=<id> sparse_heap_cap && dm/gfx/tests/sparse_heap_cap
// Checks: the first heap is made and counted; the 257th tile has no heap tile to take and stays unmapped, reading 0, without a crash, and the 256 before it hold content; unmapping a tile and mapping the 257th
// again gives it the freed tile; a texture that would have been made whole is refused because the heap's bytes are in the total (it would have fitted without them); finalizing keeps the heap (none is released yet)
#define nvn_game_fps nvn_game_fps_mtl_default
#include "../nvn/nvn_mtl.m"
#undef nvn_game_fps
#define g_ft g_ft_hle
#include "../nvn/hle_nvn.c"
#undef g_ft
uint64_t g_t0_ns;
void *front_metal_layer(void) { return NULL; }
module_t *module_of(const void *p) { (void)p; return NULL; }
module_t *g_mod; int g_nmod;
void svc_thread_dump(void) {}
uint64_t now_ns(void) { return bp_now(); }
static int checks, failed;
#define CHECK(label, c) do { checks++; if (!(c)) { failed++; fprintf(stderr, "FAIL: %s (line %d)\n", label, __LINE__); } } while (0)
enum { MB = 1 << 20, TILE = 0x10000, W = 8192, LEVELS = 14, FMT = 0x44, TILES = 257 };   // BC3 unorm; 256 tiles fill a 16 MB heap
static void finish_quiet(void) { (void)mtl_wait(mtl_sub_commit(), 5000000000ull); }
static id<MTLTexture> resolve(const NVNtexture *x) { mtl_sub_begin(); id<MTLTexture> m = tex_mtl((const tex_t *)x); finish_quiet(); return m; }
static pool_t g_phys, g_sparse;
static void map_at(uint64_t voff, uint64_t size, uint64_t poff, int mapped) {
    map_req r = {.phys = mapped ? (NVNmemoryPool *)&g_phys : NULL, .poff = (int64_t)poff, .voff = (int64_t)voff, .size = size};
    CHECK("mapping request", h_nvnMemoryPoolMapVirtual((NVNmemoryPool *)&g_sparse, 1, (const NVNmappingRequest *)&r));
}
// The 256x256 texels of tile k of level 0 (32 tiles a row) read back as ASTC blocks are all zero
static int tile_reads_zero(id<MTLTexture> m, unsigned k) {
    size_t row = (256 / 4) * 16, img = row * (256 / 4);
    id<MTLBuffer> rb = [g_dev newBufferWithLength:img options:MTLResourceStorageModeShared]; if (!rb) return 0;
    memset(rb.contents, 0xAB, img);
    id<MTLCommandBuffer> cb = q_cb(); id<MTLBlitCommandEncoder> ce = [cb blitCommandEncoder];
    [ce copyFromTexture:m sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake((k % 32) * 256, (k / 32) * 256, 0) sourceSize:MTLSizeMake(256, 256, 1) toBuffer:rb destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:img];
    [ce endEncoding]; [cb commit]; [cb waitUntilCompleted];
    const uint8_t *p = rb.contents; for (size_t i = 0; i < img; i++) if (p[i]) return 0;
    return 1;
}
static NvPkg *pkg_of(const NVNtexture *tx) { id h = tex_get(((const tex_t *)tx)->serial); return [h isKindOfClass:[NvPkg class]] ? h : nil; }
static int wait_live(uint64_t want) { int n = 0; for (; n < 300 && g_sp_live != want; n++) { usleep(10000); mtl_sub_begin(); finish_quiet(); defer_drain(); } return g_sp_live == want; }
int main(void) { @autoreleasepool {
    setenv("DM_TEST_NO_BC", "1", 1); setenv("DM_NVN_SPARSE_WHOLE_MB", "20", 1); setenv("DM_NVN_SPARSE_HEAP_MB", "16", 1);   // before mtl_init: all are read once
    mtl_init();
    CHECK("BC is off", no_bc());
    CHECK("the budget is 20 MB", whole_cap() == 20u * MB);
    CHECK("a heap is 16 MB (256 tiles)", sp_heap_tiles() == 256);
    size_t plen = (size_t)(TILES + 1) * TILE; uint8_t *phys = mmap(NULL, plen, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0); if (phys == MAP_FAILED) abort();
    pool_builder_t pb = {.mem = phys, .size = plen, .flags = 0x24};
    CHECK("physical pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_phys, (const NVNmemoryPoolBuilder *)&pb));
    pb = (pool_builder_t){.size = 256u * MB, .flags = NVN_MEMORY_POOL_FLAGS_VIRTUAL};
    CHECK("sparse pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_sparse, (const NVNmemoryPoolBuilder *)&pb));
    NVNtextureBuilder tb; NVNtexture tx; h_nvnTextureBuilderSetDefaults(&tb); h_nvnTextureBuilderSetTarget(&tb, NVN_TEXTURE_TARGET_2D);
    h_nvnTextureBuilderSetWidth(&tb, W); h_nvnTextureBuilderSetHeight(&tb, W); h_nvnTextureBuilderSetLevels(&tb, LEVELS); h_nvnTextureBuilderSetFormat(&tb, FMT);
    h_nvnTextureBuilderSetFlags(&tb, NVN_TEXTURE_FLAGS_SPARSE); h_nvnTextureBuilderSetStorage(&tb, (NVNmemoryPool *)&g_sparse, 0);
    CHECK("sparse BC3 texture", h_nvnTextureInitialize(&tx, &tb));
    id<MTLTexture> m = resolve(&tx); NvPkg *pk = pkg_of(&tx); NvSparse *ps = pk ? (NvSparse *)pk->ps : nil;
    CHECK("a placement sparse texture on the 1:1 path", m && m.isSparse && ps && ps->bcastc);
    if (!m || !ps) { printf("sparse_heap_cap: %d checks, %d failed (no texture)\n", checks, failed + 1); return 1; }
    CHECK("no heap yet", atomic_load(&g_sparse_heap_bytes) == 0 && !g_sp_heaps.count);
    // 1. 257 tiles of valid BC3 blocks mapped at once: the first 256 take the 16 MB heap, the 257th finds no heap tile and no budget for a second heap
    uint64_t live0 = g_sp_live;
    dm_guest_write_prepare(phys, (size_t)TILES * TILE); memset(phys, 0x5A, (size_t)TILES * TILE); map_at(0, (uint64_t)TILES * TILE, 0, 1);
    CHECK("the same texture", resolve(&tx) == m);
    CHECK("one heap was made, 16 MB, and counted", g_sp_heaps.count == 1 && atomic_load(&g_sparse_heap_bytes) == 16u * MB);
    CHECK("the second was refused", atomic_load(&g_heap_refused) >= 1);
    CHECK("256 tiles are mapped", g_sp_live == live0 + 256);
    CHECK("the 256th tile has a heap tile", ps->slot[255] != 0);
    CHECK("the 257th has none", ps->slot[256] == 0);
    CHECK("the 256th holds content", !tile_reads_zero(m, 255));
    CHECK("the 257th reads 0", tile_reads_zero(m, 256));
    // 2. A tile unmapped gives its heap tile back (once the GPU is past it); mapping the 257th again then takes it
    map_at(0, TILE, 0, 0); (void)resolve(&tx);
    CHECK("the unmapped tile reads 0", tile_reads_zero(m, 0) && ps->slot[0] == 0);
    map_at(256 * (uint64_t)TILE, TILE, 256 * (uint64_t)TILE, 1); (void)resolve(&tx);
    CHECK("the 257th takes the freed heap tile", ps->slot[256] != 0 && !tile_reads_zero(m, 256));
    CHECK("still one heap", g_sp_heaps.count == 1 && atomic_load(&g_sparse_heap_bytes) == 16u * MB);
    // 3. The heap's bytes are in the total the textures made whole are checked against: 16 MB of heap and a 16 MB texture pass 20 MB, the texture alone would not
    NVNtexture w; h_nvnTextureBuilderSetDefaults(&tb); h_nvnTextureBuilderSetTarget(&tb, NVN_TEXTURE_TARGET_2D); h_nvnTextureBuilderSetWidth(&tb, 4096); h_nvnTextureBuilderSetHeight(&tb, 4096);
    h_nvnTextureBuilderSetLevels(&tb, 1); h_nvnTextureBuilderSetFormat(&tb, FMT); h_nvnTextureBuilderSetFlags(&tb, NVN_TEXTURE_FLAGS_SPARSE); h_nvnTextureBuilderSetStorage(&tb, (NVNmemoryPool *)&g_sparse, 160ull * MB);
    CHECK("a 16 MB texture", h_nvnTextureInitialize(&w, &tb));
    uint64_t r0 = atomic_load(&g_whole_refused); id<MTLTexture> mw = resolve(&w); NvPkg *pw = pkg_of(&w);
    CHECK("it would pass the budget alone", whole_size((const tex_t *)&w, 1) >= 16u * MB && whole_size((const tex_t *)&w, 1) <= 20u * MB);
    CHECK("it is refused: the heap is in the total", pw && pw->refused && atomic_load(&g_whole_refused) == r0 + 1);
    CHECK("its placeholder reads 0 and takes little memory", mw && mw.isSparse && mw.allocatedSize < 4u * MB);
    CHECK("nothing was made whole", atomic_load(&g_whole_bytes) == 0);
    // 4. Finalizing gives the tiles back; the heap stays (none is released yet)
    h_nvnTextureFinalize(&w); h_nvnTextureFinalize(&tx); m = nil; mw = nil; ps = nil; pk = nil; pw = nil;
    CHECK("finalizing gives every heap tile back", wait_live(live0));
    CHECK("the heap is kept and counted", atomic_load(&g_sparse_heap_bytes) == 16u * MB);
    printf("sparse_heap_cap: %d checks, %d failed\n", checks, failed); return failed != 0;
} }
