// The cap on sparse textures made whole without BC (nvn_mtl.m whole_admit / sparse_placeholder), at a size that cannot hurt a Mac: the budget is 64 MB (DM_NVN_SPARSE_WHOLE_MB), BC is forced off
// (DM_TEST_NO_BC), and each texture is about 24 MB in the stand-in format (BC3 as ASTC 4x4, one byte a texel), none over 32 MB, 128 MB at most in all. Both variables are set here, before the host starts.
// Not a t_ test: not in `make run`. Run by hand:  make -C dm/gfx/tests GAME=<id> cap_sparse_whole && dm/gfx/tests/cap_sparse_whole
// Checks: the first two textures are made whole and counted; the third is refused (a [RED] line, a placeholder placement sparse texture that reads 0); so are a 2D array and a 3D one, which also
// reports whether a placeholder can be made for each target; the game's map, write and unmap on a refused texture succeed and nothing is uploaded; finalizing a texture gives its bytes back, so the next
// one is admitted; and the total is 0 at the end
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
enum { MB = 1 << 20, TILE = 0x10000 };
static void finish_quiet(void) { (void)mtl_wait(mtl_sub_commit(), 5000000000ull); }
static id<MTLTexture> resolve(const NVNtexture *x) { mtl_sub_begin(); id<MTLTexture> m = tex_mtl((const tex_t *)x); finish_quiet(); return m; }
static pool_t g_phys, g_sparse;
static void map_at(uint64_t voff, uint64_t size, uint64_t poff, int mapped) {
    map_req r = {.phys = mapped ? (NVNmemoryPool *)&g_phys : NULL, .poff = (int64_t)poff, .voff = (int64_t)voff, .size = size};
    CHECK("mapping request", h_nvnMemoryPoolMapVirtual((NVNmemoryPool *)&g_sparse, 1, (const NVNmappingRequest *)&r));
}
// A sparse BC3 texture of the target, w x h x d, one level, in the sparse pool at vo; NULL when it would take over 32 MB made whole (a hard limit of this test)
static int make_tex(NVNtexture *tx, int target, unsigned w, unsigned h, unsigned d, uint64_t vo) {
    NVNtextureBuilder tb; h_nvnTextureBuilderSetDefaults(&tb); h_nvnTextureBuilderSetTarget(&tb, target);
    h_nvnTextureBuilderSetWidth(&tb, w); h_nvnTextureBuilderSetHeight(&tb, h); if (d > 1) h_nvnTextureBuilderSetDepth(&tb, d);
    h_nvnTextureBuilderSetLevels(&tb, 1); h_nvnTextureBuilderSetFormat(&tb, 0x44);   // BC3 unorm
    h_nvnTextureBuilderSetFlags(&tb, NVN_TEXTURE_FLAGS_SPARSE); h_nvnTextureBuilderSetStorage(&tb, (NVNmemoryPool *)&g_sparse, vo);
    if (!h_nvnTextureInitialize(tx, &tb)) return 0;
    uint64_t sz = whole_size((const tex_t *)tx, 1);
    if (sz > 32u * MB) { fprintf(stderr, "SKIP: a texture of %llu MB made whole is over this test's 32 MB limit\n", (unsigned long long)(sz >> 20)); return 0; }
    return 1;
}
static NvPkg *pkg_of(const NVNtexture *tx) { id h = tex_get(((const tex_t *)tx)->serial); return [h isKindOfClass:[NvPkg class]] ? h : nil; }
// The first 128 x 128 texels of slice 0 of an ASTC 4x4 texture read back as all-zero bytes
static int reads_zero(id<MTLTexture> m) {
    NSUInteger row = (128 / 4) * 16, img = row * (128 / 4);
    id<MTLBuffer> rb = [g_dev newBufferWithLength:img options:MTLResourceStorageModeShared]; if (!rb) return 0;
    memset(rb.contents, 0xAB, img);
    id<MTLCommandBuffer> cb = q_cb(); id<MTLBlitCommandEncoder> ce = [cb blitCommandEncoder];
    [ce copyFromTexture:m sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(128, 128, 1) toBuffer:rb destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:img];
    [ce endEncoding]; [cb commit]; [cb waitUntilCompleted];
    const uint8_t *p = rb.contents; for (NSUInteger i = 0; i < img; i++) if (p[i]) return 0;
    return 1;
}
// Drains the deferred releases until the total of the textures made whole is `want` (a release is deferred behind the GPU's fence and a completion handler may hold the lock): at most about 3 s
static int wait_total(uint64_t want, const char *what) {
    uint64_t t0 = now_ns(); int n = 0;
    for (; n < 300 && atomic_load(&g_whole_bytes) != want; n++) { usleep(10000); mtl_sub_begin(); finish_quiet(); defer_drain(); }
    fprintf(stderr, "%s: total %llu KB after %d drains, %.1f ms\n", what, (unsigned long long)(atomic_load(&g_whole_bytes) >> 10), n, (double)(now_ns() - t0) / 1e6);
    return atomic_load(&g_whole_bytes) == want;
}
// Placeholder of a target: refused, placement sparse, of the target's Metal type, and reads 0; reports what Metal did
static void refused_ok(const char *name, NVNtexture *tx, MTLTextureType want) {
    uint64_t r0 = atomic_load(&g_whole_refused), tot = atomic_load(&g_whole_bytes);
    id<MTLTexture> m = resolve(tx); NvPkg *pk = pkg_of(tx);
    int made = m != nil, sparse = made && m.isSparse, type = made && m.textureType == want, zero = made && reads_zero(m);
    fprintf(stderr, "placeholder %-9s %s: made %d, placement sparse %d, type %d, allocated %llu KB, reads 0 %d\n", name, made && pk && pk->refused ? "refused" : "NOT refused", made, sparse, type,
            made ? (unsigned long long)(m.allocatedSize >> 10) : 0ull, zero);
    CHECK("a placeholder was made", made); CHECK("it is a placement sparse texture", sparse); CHECK("of the target's type", type); CHECK("it reads 0", zero);
    CHECK("it is marked refused", pk && pk->refused);
    CHECK("the refusal was counted", atomic_load(&g_whole_refused) == r0 + 1);
    CHECK("it adds nothing to the total", atomic_load(&g_whole_bytes) == tot);
    CHECK("and takes little memory", made && m.allocatedSize < 16u * MB);
}
int main(void) { @autoreleasepool {
    setenv("DM_TEST_NO_BC", "1", 1); setenv("DM_NVN_SPARSE_WHOLE_MB", "64", 1);   // before mtl_init: both are read once
    mtl_init();
    CHECK("BC is off", no_bc());
    CHECK("the budget is 64 MB", whole_cap() == 64u * MB);
    size_t plen = 4u << 20; uint8_t *phys = mmap(NULL, plen, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0); if (phys == MAP_FAILED) abort();
    pool_builder_t pb = {.mem = phys, .size = plen, .flags = 0x24};
    CHECK("physical pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_phys, (const NVNmemoryPoolBuilder *)&pb));
    pb = (pool_builder_t){.size = 16ull << 30, .flags = NVN_MEMORY_POOL_FLAGS_VIRTUAL};
    CHECK("sparse pool", h_nvnMemoryPoolInitialize((NVNmemoryPool *)&g_sparse, (const NVNmemoryPoolBuilder *)&pb));
    const uint64_t G = 1ull << 30; NVNtexture a, b, c, d, e, g, sm;
    // 1. Two textures of about 24 MB: made whole and counted
    if (!make_tex(&a, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 1 * G) || !make_tex(&b, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 2 * G)) { printf("cap_sparse_whole: textures not made\n"); return 1; }
    uint64_t one = whole_size((const tex_t *)&a, 1);
    CHECK("a texture is 16 to 32 MB made whole", one >= 16u * MB && one <= 32u * MB);
    id<MTLTexture> ma = resolve(&a); NvPkg *pa = pkg_of(&a);
    CHECK("the first is made whole", ma && !ma.isSparse && pa && !pa->refused && ma.pixelFormat == MTLPixelFormatASTC_4x4_LDR);
    CHECK("and counted", atomic_load(&g_whole_bytes) == one);
    id<MTLTexture> mb = resolve(&b); NvPkg *pb2 = pkg_of(&b);
    CHECK("the second is made whole", mb && !mb.isSparse && pb2 && !pb2->refused);
    CHECK("and counted", atomic_load(&g_whole_bytes) == 2 * one);
    // A small one (under the 16 MB nobody is refused at) counts toward the total all the same
    CHECK("a small texture: made", make_tex(&sm, NVN_TEXTURE_TARGET_2D, 1024, 1024, 1, 7 * G));
    uint64_t small = whole_size((const tex_t *)&sm, 1); id<MTLTexture> msm = resolve(&sm);
    CHECK("under 16 MB", small > 0 && small < 16u * MB);
    CHECK("it is made whole", msm && !msm.isSparse);
    CHECK("and it is counted", atomic_load(&g_whole_bytes) == 2 * one + small);
    const uint64_t base = 2 * one + small;
    // 2. The third is refused, as are a 2D array and a 3D one (each: placeholder, placement sparse, reads 0)
    CHECK("the third: texture", make_tex(&c, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 3 * G));
    refused_ok("2D", &c, MTLTextureType2D);
    CHECK("a 2D array: texture", make_tex(&d, NVN_TEXTURE_TARGET_2D_ARRAY, 2048, 2048, 6, 4 * G));
    refused_ok("2D array", &d, MTLTextureType2DArray);
    CHECK("a 3D one: texture", make_tex(&e, NVN_TEXTURE_TARGET_3D, 512, 512, 96, 5 * G));
    refused_ok("3D", &e, MTLTextureType3D);
    CHECK("three refusals", atomic_load(&g_whole_refused) == 3);
    // 3. The game's calls on a refused texture are no-ops: it maps pages, writes them, looks at the texture, unmaps; nothing is uploaded, and the placeholder still reads 0
    {   id<MTLTexture> mc = resolve(&c); uint64_t up0 = g_bp_up_bytes, n0 = atomic_load(&g_whole_noops);
        map_at(3 * G, TILE, 0, 1); memset(phys, 0x5A, TILE); dm_guest_write_prepare(phys, TILE); memset(phys, 0x5B, TILE);
        id<MTLTexture> again = resolve(&c); (void)resolve(&c);
        CHECK("the same placeholder after a map and a write", again == mc);
        CHECK("looks at it were skipped", atomic_load(&g_whole_noops) >= n0 + 2);
        CHECK("nothing was uploaded", g_bp_up_bytes == up0);
        CHECK("it still reads 0", reads_zero(mc));
        map_at(3 * G, TILE, 0, 0); (void)resolve(&c);
        CHECK("an unmap is fine", pkg_of(&c) && pkg_of(&c)->refused);
        CHECK("and the total is unchanged", atomic_load(&g_whole_bytes) == base);
    }
    // 4. Finalizing one gives its bytes back: the next one is admitted
    h_nvnTextureFinalize(&a); ma = nil; pa = nil;
    CHECK("finalizing one frees its budget", wait_total(one + small, "after finalizing the first"));
    CHECK("a new texture: texture", make_tex(&g, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 6 * G));
    id<MTLTexture> mg = resolve(&g); NvPkg *pg = pkg_of(&g);
    CHECK("is admitted", mg && !mg.isSparse && pg && !pg->refused);
    CHECK("and counted", atomic_load(&g_whole_bytes) == base);
    CHECK("three refusals still", atomic_load(&g_whole_refused) == 3);
    CHECK("the total never passed 64 MB (nor 128 MB)", atomic_load(&g_whole_peak) <= 64u * MB && atomic_load(&g_whole_peak) < 128u * MB);
    // 5. Everything finalized: the total returns to 0
    h_nvnTextureFinalize(&b); h_nvnTextureFinalize(&g); h_nvnTextureFinalize(&sm); h_nvnTextureFinalize(&c); h_nvnTextureFinalize(&d); h_nvnTextureFinalize(&e);
    mb = nil; mg = nil; msm = nil; pb2 = nil; pg = nil;
    CHECK("the total returns to 0", wait_total(0, "after finalizing all"));
    fprintf(stderr, "peak %llu KB, refused %llu (%llu MB), looks skipped %llu\n", (unsigned long long)(atomic_load(&g_whole_peak) >> 10), (unsigned long long)atomic_load(&g_whole_refused),
            (unsigned long long)(atomic_load(&g_whole_refused_bytes) >> 20), (unsigned long long)atomic_load(&g_whole_noops));
    printf("cap_sparse_whole: %d checks, %d failed\n", checks, failed); return failed != 0;
} }
