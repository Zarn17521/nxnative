// BC3 sparse textures without BC take the 1:1 path (nvn_mtl.m sp_bc_astc_1to1, nobc_bc_to_astc): a placement sparse texture in ASTC 4x4 at 64 KB, whose tile is NVN's, each tile converted with nvn_bc2astc on
// upload. Small on purpose (a Mac's GPU driver has panicked on a sparse test that made multi-GB textures whole): BC is forced off and the whole-texture budget is 32 MB, so a texture that did NOT take the sparse
// path would be refused (a placeholder), never made whole; the texture is 8192x8192 BC3 (64 MB of address space, the least a placement sparse texture is made at), the pool 256 MB, and only a few 64 KB tiles
// are mapped. Not a t_ test: not in `make run`. Run by hand:  make -C dm/gfx/tests GAME=<id> sparse_bc_astc && dm/gfx/tests/sparse_bc_astc
// Checks: the texture is placement sparse in ASTC 4x4 with next to no memory and nothing refused; tiles mapped at the corners and the tail hold the ASTC conversion of the guest's blocks (and not the raw
// blocks); an unmapped tile reads 0; unmapping gives the heap tile back; finalizing the texture gives back the rest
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
enum { MB = 1 << 20, TILE = 0x10000, W = 8192, LEVELS = 14, FMT = 0x44 };   // BC3 unorm
static void finish_quiet(void) { (void)mtl_wait(mtl_sub_commit(), 5000000000ull); }
static id<MTLTexture> resolve(const NVNtexture *x) { mtl_sub_begin(); id<MTLTexture> m = tex_mtl((const tex_t *)x); finish_quiet(); return m; }
static pool_t g_phys, g_sparse;
static void map_at(uint64_t voff, uint64_t size, uint64_t poff, int mapped) {
    map_req r = {.phys = mapped ? (NVNmemoryPool *)&g_phys : NULL, .poff = (int64_t)poff, .voff = (int64_t)voff, .size = size};
    CHECK("mapping request", h_nvnMemoryPoolMapVirtual((NVNmemoryPool *)&g_sparse, 1, (const NVNmappingRequest *)&r));
}
// The [x, y, w, h] texels (multiples of 4) of a level read back as ASTC blocks
static uint8_t *read_blocks(id<MTLTexture> m, unsigned level, unsigned x, unsigned y, unsigned w, unsigned h, size_t *n) {
    size_t row = (size_t)(w / 4) * 16, img = row * (h / 4); *n = img;
    id<MTLBuffer> rb = [g_dev newBufferWithLength:img options:MTLResourceStorageModeShared]; if (!rb) return NULL;
    id<MTLCommandBuffer> cb = q_cb(); id<MTLBlitCommandEncoder> ce = [cb blitCommandEncoder];
    [ce copyFromTexture:m sourceSlice:0 sourceLevel:level sourceOrigin:MTLOriginMake(x, y, 0) sourceSize:MTLSizeMake(w, h, 1) toBuffer:rb destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:img];
    [ce endEncoding]; [cb commit]; [cb waitUntilCompleted];
    uint8_t *out = malloc(img); if (out) memcpy(out, rb.contents, img); return out;
}
// Those texels equal nvn_bc2astc of the guest's blocks `lin` (a level lw texels wide, in rows of blocks)
static int equals_conversion(id<MTLTexture> m, unsigned level, unsigned x, unsigned y, unsigned w, unsigned h, const uint8_t *lin, unsigned lw, int *raw) {
    size_t n, blocks_row = (lw + 3) / 4; uint8_t *got = read_blocks(m, level, x, y, w, h, &n), *want = malloc(n);
    if (!got || !want) { free(got); free(want); return 0; }
    const uint8_t *src = lin + ((size_t)(y / 4) * blocks_row + x / 4) * 16;
    int st = nvn_bc2astc(FMT, src, blocks_row * 16, w, h, want, (size_t)(w / 4) * 16);
    int same = st == 0 && !memcmp(got, want, n);
    if (raw) *raw = !memcmp(got, src, 16);   // the first block as the guest wrote it
    free(got); free(want); return same;
}
static int reads_zero(id<MTLTexture> m, unsigned level, unsigned x, unsigned y, unsigned w, unsigned h) {
    size_t n; uint8_t *got = read_blocks(m, level, x, y, w, h, &n); if (!got) return 0;
    int z = 1; for (size_t i = 0; i < n; i++) if (got[i]) { z = 0; break; }
    free(got); return z;
}
static NvPkg *pkg_of(const NVNtexture *tx) { id h = tex_get(((const tex_t *)tx)->serial); return [h isKindOfClass:[NvPkg class]] ? h : nil; }
int main(void) { @autoreleasepool {
    setenv("DM_TEST_NO_BC", "1", 1); setenv("DM_NVN_SPARSE_WHOLE_MB", "32", 1); setenv("DM_NVN_SPARSE_HEAP_MB", "16", 1);   // before mtl_init: all are read once (16 MB heaps: the few mapped tiles need no more)
    mtl_init();
    CHECK("BC is off", no_bc());
    CHECK("the whole-texture budget is 32 MB", whole_cap() == 32u * MB);
    size_t plen = 4u * MB; uint8_t *phys = mmap(NULL, plen, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0); if (phys == MAP_FAILED) abort();
    pool_builder_t pb = {.mem = phys, .size = plen, .flags = 0x24};
    CHECK("physical pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_phys, (const NVNmemoryPoolBuilder *)&pb));
    pb = (pool_builder_t){.size = 256u * MB, .flags = NVN_MEMORY_POOL_FLAGS_VIRTUAL};   // no virtual size over 256 MB
    CHECK("sparse pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_sparse, (const NVNmemoryPoolBuilder *)&pb));
    NVNtextureBuilder tb; NVNtexture tx; h_nvnTextureBuilderSetDefaults(&tb); h_nvnTextureBuilderSetTarget(&tb, NVN_TEXTURE_TARGET_2D);
    h_nvnTextureBuilderSetWidth(&tb, W); h_nvnTextureBuilderSetHeight(&tb, W); h_nvnTextureBuilderSetLevels(&tb, LEVELS); h_nvnTextureBuilderSetFormat(&tb, FMT);
    h_nvnTextureBuilderSetFlags(&tb, NVN_TEXTURE_FLAGS_SPARSE); h_nvnTextureBuilderSetStorage(&tb, (NVNmemoryPool *)&g_sparse, 0);
    CHECK("sparse BC3 texture", h_nvnTextureInitialize(&tx, &tb));
    const tex_t *T = (const tex_t *)&tx;
    CHECK("its storage fits the 256 MB pool", T->L.size <= 256u * MB);
    CHECK("made whole it would be over the 32 MB budget", whole_size(T, 1) > 32u * MB);
    uint32_t tw, th, td; int nt = nvn_tex_sparse_tiles(&T->d, &tw, &th, &td);
    CHECK("NVN's tile is 256x256, six tiled levels", nt == 6 && tw == 256 && th == 256);
    // The guest's content: random BC3 blocks (any 16 bytes are a block), level 0 and the tail's levels 6..11, swizzled into the texture's storage
    uint8_t *store = calloc(1, T->L.size), *lin[LEVELS] = {0}; uint32_t seed = 0x9E3779B9u;
    CHECK("storage", store != NULL);
    for (unsigned l = 0; store && l < LEVELS; l++) {
        unsigned w = MAX((unsigned)W >> l, 1u); if (l != 0 && (l < (unsigned)nt || l > 11)) continue;
        size_t pitch = (size_t)((w + 3) / 4) * 16, n = pitch * ((w + 3) / 4); lin[l] = malloc(n); if (!lin[l]) { CHECK("level data", 0); break; }
        for (size_t i = 0; i < n / 4; i++) { seed = seed * 1664525u + 1013904223u; ((uint32_t *)lin[l])[i] = seed; }
        CHECK("swizzle", !nvn_swizzle(&T->d, l, 0, lin[l], pitch, store));
    }
    // 1. Before any mapping: placement sparse in ASTC 4x4, next to no memory, nothing refused or made whole
    id<MTLTexture> m = resolve(&tx); NvPkg *pk = pkg_of(&tx); NvSparse *ps = pk ? (NvSparse *)pk->ps : nil;
    CHECK("the texture was made", m != nil);
    if (!m || !pk) { printf("sparse_bc_astc: %d checks, %d failed (no texture)\n", checks, failed + 1); return 1; }
    CHECK("it is a placement sparse texture", m.isSparse && ps && !pk->refused);
    CHECK("in ASTC 4x4", m.pixelFormat == MTLPixelFormatASTC_4x4_LDR);
    CHECK("on the 1:1 path (tiles converted)", ps && ps->bcastc);
    CHECK("with next to no memory", m.allocatedSize < 16u * MB);
    CHECK("nothing was made whole or refused", atomic_load(&g_whole_bytes) == 0 && atomic_load(&g_whole_refused) == 0);
    // 2. Three tiles of level 0 (corners and one inside) and the tail, mapped: each holds the ASTC conversion of what the guest wrote
    uint64_t live0 = g_sp_live; const unsigned TX = W / 256;   // 32 tiles across level 0
    const struct { unsigned tx, ty; } at[3] = {{0, 0}, {3, 2}, {TX - 1, TX - 1}};
    for (unsigned k = 0; k < 3; k++) {
        uint64_t idx = (uint64_t)at[k].ty * TX + at[k].tx;
        dm_guest_write_prepare(phys + k * TILE, TILE); memcpy(phys + k * TILE, store + idx * TILE, TILE); map_at(idx * TILE, TILE, k * TILE, 1);
    }
    uint64_t tail = nvn_tex_level_offset(&T->d, (unsigned)nt), tail_n = T->L.layer_size - tail;
    CHECK("the tail is one tile", tail_n <= TILE);
    dm_guest_write_prepare(phys + 3 * TILE, tail_n); memcpy(phys + 3 * TILE, store + tail, tail_n); map_at(tail, tail_n, 3 * TILE, 1);
    CHECK("the same texture", resolve(&tx) == m);
    CHECK("three tiles and the tail are mapped", g_sp_live == live0 + 4);
    for (unsigned k = 0; k < 3; k++) {
        int raw = 0, same = equals_conversion(m, 0, at[k].tx * 256, at[k].ty * 256, 256, 256, lin[0], W, &raw);
        fprintf(stderr, "tile (%u, %u): equals the ASTC conversion %s, equals the raw BC block %s\n", at[k].tx, at[k].ty, same ? "yes" : "NO", raw ? "YES (not converted)" : "no");
        CHECK("a mapped tile holds the ASTC conversion of its blocks", same); CHECK("and not the raw blocks", !raw);
    }
    CHECK("an unmapped neighbour reads 0", reads_zero(m, 0, 256, 0, 256, 256));
    for (unsigned l = (unsigned)nt; l <= 11; l++) { unsigned w = W >> l; CHECK("a tail level holds the ASTC conversion", equals_conversion(m, l, 0, 0, w, w, lin[l], w, NULL)); }
    // 3. Unmapping a tile gives its heap tile back
    uint64_t idx1 = (uint64_t)at[1].ty * TX + at[1].tx;
    CHECK("the tile has a heap tile", ps->slot[idx1] != 0);
    map_at(idx1 * TILE, TILE, 0, 0); (void)resolve(&tx);
    CHECK("an unmapped tile gives its heap tile back", ps->slot[idx1] == 0 && g_sp_live == live0 + 3);
    CHECK("and reads 0", reads_zero(m, 0, at[1].tx * 256, at[1].ty * 256, 256, 256));
    // 4. Finalizing the texture gives back the rest (the release waits for the GPU: drain, at most about 3 s; no CHECK in the loop, so the count does not depend on timing)
    h_nvnTextureFinalize(&tx); m = nil; pk = nil; ps = nil;
    uint64_t t0 = now_ns(); int drains = 0;
    for (; drains < 300 && g_sp_live != live0; drains++) { usleep(10000); mtl_sub_begin(); finish_quiet(); defer_drain(); }
    fprintf(stderr, "heap tiles back after %d drains, %.1f ms\n", drains, (double)(now_ns() - t0) / 1e6);
    CHECK("finalizing gives every heap tile back", g_sp_live == live0);
    CHECK("and nothing was ever made whole", atomic_load(&g_whole_bytes) == 0 && atomic_load(&g_whole_refused) == 0);
    printf("sparse_bc_astc: %d checks, %d failed\n", checks, failed); return failed != 0;
} }
