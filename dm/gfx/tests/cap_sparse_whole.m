// The cap on sparse textures made whole without BC (nvn_mtl.m whole_admit / sparse_placeholder), at a size that cannot hurt a Mac: the budget is 64 MB (DM_NVN_SPARSE_WHOLE_MB), BC is forced off
// (DM_TEST_NO_BC), and each texture is about 24 MB in the stand-in format (BC3: 2D as ASTC 4x4, one byte a texel; 3D as RGBA8, 256x256x96), none over 32 MB, 128 MB at most in all. Both variables are set here, before the host starts.
// Not a t_ test: not in `make run`. Run by hand:  make -C dm/gfx/tests GAME=<id> cap_sparse_whole && dm/gfx/tests/cap_sparse_whole
// Checks: the first two textures (a 2D one and a 3D one) are made whole, counted, not placement sparse, and hold the stand-in of the BC block mapped at their start; the third is refused (a [RED] line, a placeholder placement sparse texture that reads 0); so are a 2D array and a 3D one, which also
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
    if (sz > 32u * MB) { fprintf(stderr, "SKIP: a texture of %llu MB made whole is over this test's 32 MB limit: nothing is made\n", (unsigned long long)(sz >> 20)); h_nvnTextureFinalize(tx); return 0; }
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
// A BC3 block of one red colour (alpha 255, colour 0xF800 twice, every index 0), and the first 4x4 texels of level 0 of a stand-in texture read back: ASTC 4x4 is one 16-byte block, RGBA8 is 16 texels
static const uint8_t RED_BC3[16] = {0xFF, 0xFF, 0, 0, 0, 0, 0, 0, 0x00, 0xF8, 0x00, 0xF8, 0, 0, 0, 0};
static int read_first(id<MTLTexture> m, uint8_t *out, size_t img) {
    id<MTLBuffer> rb = [g_dev newBufferWithLength:img options:MTLResourceStorageModeShared]; if (!rb) return 0;
    id<MTLCommandBuffer> cb = q_cb(); id<MTLBlitCommandEncoder> ce = [cb blitCommandEncoder];
    [ce copyFromTexture:m sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(4, 4, 1) toBuffer:rb destinationOffset:0 destinationBytesPerRow:16 destinationBytesPerImage:img];
    [ce endEncoding]; [cb commit]; [cb waitUntilCompleted];
    memcpy(out, rb.contents, img); return 1;
}
// The stand-in of RED_BC3 the host stores: what nvn_bc2astc (2D) or nvn_bc_decode (3D, RGBA8) makes of it, which the texture's first texels must equal, and not the BC block itself
static void first_texels_ok(const char *name, id<MTLTexture> m, int is3d) {
    uint8_t got[64] = {0}, want[64] = {0}; size_t n = is3d ? 64 : 16;
    int read = read_first(m, got, n), conv = is3d ? nvn_bc_decode(0x44, RED_BC3, 16, 4, 4, want, 16) : nvn_bc2astc(0x44, RED_BC3, 16, 4, 4, want, 16);
    int same = read && !memcmp(got, want, n), raw = read && !memcmp(got, RED_BC3, 16);
    // nvn_bc2astc and nvn_bc_decode return 0 on success, -1 for a format they do not take: 0 is good
    fprintf(stderr, "first texels of the %s texture: readback %s, converter status %d (%s), equal to the stand-in of the BC block: %s, equal to the raw BC block: %s\n", name, read ? "ok" : "FAILED", conv,
            conv == 0 ? "ok" : "FAILED", same ? "yes" : "NO", raw ? "YES (not converted)" : "no");
    CHECK("the converter took the format", conv == 0);
    CHECK("the first texels equal the BC block's stand-in", same); CHECK("and are not the raw BC block", !raw);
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
    const uint64_t G = 1ull << 30; NVNtexture a, f3, c, d, e, g, sm;
    // 1. A 2D texture and a 3D one of about 24 MB, each with a red BC3 block mapped at its start: made whole, counted, not placement sparse, and holding the stand-in of that block
    int ok_a = make_tex(&a, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 1 * G), ok_f = make_tex(&f3, NVN_TEXTURE_TARGET_3D, 256, 256, 96, 2 * G);
    CHECK("the 2D texture", ok_a); CHECK("the 3D texture", ok_f);
    if (!ok_a || !ok_f) { printf("cap_sparse_whole: textures not made, %d checks, %d failed\n", checks, failed + 1); return 1; }
    dm_guest_write_prepare(phys, 16); memcpy(phys, RED_BC3, 16); map_at(1 * G, TILE, 0, 1);
    dm_guest_write_prepare(phys + TILE, 16); memcpy(phys + TILE, RED_BC3, 16); map_at(2 * G, TILE, TILE, 1);
    uint64_t one = whole_size((const tex_t *)&a, 1), one3 = whole_size((const tex_t *)&f3, 1);
    CHECK("a texture is 16 to 32 MB made whole", one >= 16u * MB && one <= 32u * MB && one3 >= 16u * MB && one3 <= 32u * MB);
    id<MTLTexture> ma = resolve(&a); NvPkg *pa = pkg_of(&a);
    CHECK("the 2D one is made whole, not placement sparse", ma && !ma.isSparse && pa && !pa->refused && ma.pixelFormat == MTLPixelFormatASTC_4x4_LDR);
    CHECK("and counted", atomic_load(&g_whole_bytes) == one);
    if (ma) first_texels_ok("2D", ma, 0);
    id<MTLTexture> mf = resolve(&f3); NvPkg *pf = pkg_of(&f3);
    CHECK("the 3D one is made whole, not placement sparse", mf && !mf.isSparse && pf && !pf->refused && mf.pixelFormat == MTLPixelFormatRGBA8Unorm);
    CHECK("and counted", atomic_load(&g_whole_bytes) == one + one3);
    if (mf) first_texels_ok("3D", mf, 1);
    // A small one (under the 16 MB nobody is refused at) counts toward the total all the same
    int ok_s = make_tex(&sm, NVN_TEXTURE_TARGET_2D, 1024, 1024, 1, 7 * G); CHECK("a small texture: made", ok_s);
    uint64_t small = ok_s ? whole_size((const tex_t *)&sm, 1) : 0; id<MTLTexture> msm = ok_s ? resolve(&sm) : nil;
    CHECK("under 16 MB", small > 0 && small < 16u * MB);
    CHECK("it is made whole", msm && !msm.isSparse);
    CHECK("and it is counted", atomic_load(&g_whole_bytes) == one + one3 + small);
    const uint64_t base = one + one3 + small;
    // 2. The next three are refused: a 2D one, a 2D array and a 3D one (each: placeholder, placement sparse, reads 0)
    int ok_c = make_tex(&c, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 3 * G); CHECK("the third: texture", ok_c);
    if (ok_c) refused_ok("2D", &c, MTLTextureType2D);
    int ok_d = make_tex(&d, NVN_TEXTURE_TARGET_2D_ARRAY, 2048, 2048, 6, 4 * G); CHECK("a 2D array: texture", ok_d);
    if (ok_d) refused_ok("2D array", &d, MTLTextureType2DArray);
    int ok_e = make_tex(&e, NVN_TEXTURE_TARGET_3D, 256, 256, 96, 5 * G); CHECK("a 3D one: texture", ok_e);
    if (ok_e) refused_ok("3D", &e, MTLTextureType3D);
    CHECK("three refusals", atomic_load(&g_whole_refused) == 3);
    // 3. The game's calls on a refused texture are no-ops: it maps pages, writes them, looks at the texture, unmaps; nothing is uploaded, and the placeholder still reads 0
    if (ok_c) {   id<MTLTexture> mc = resolve(&c); uint64_t up0 = g_bp_up_bytes, n0 = atomic_load(&g_whole_noops);
        map_at(3 * G, TILE, 0, 1);
        // The mapping write-protects the physical pages it maps (nvn_sparse_protect): the app's SIGSEGV handler (crash_install, main.c) unprotects a page a game writes and notes the write (nvn_dirty's fault
        // hook); this binary installs no handler, so the write is announced first, as t_sparse_tiles does (dm_guest_write_prepare runs the same hook)
        dm_guest_write_prepare(phys, TILE); memset(phys, 0x5B, TILE);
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
    CHECK("finalizing one frees its budget", wait_total(one3 + small, "after finalizing the first"));
    int ok_g = make_tex(&g, NVN_TEXTURE_TARGET_2D, 4096, 6144, 1, 6 * G); CHECK("a new texture: texture", ok_g);
    id<MTLTexture> mg = ok_g ? resolve(&g) : nil; NvPkg *pg = ok_g ? pkg_of(&g) : nil;
    CHECK("is admitted", mg && !mg.isSparse && pg && !pg->refused);
    CHECK("and counted", atomic_load(&g_whole_bytes) == base);
    CHECK("three refusals still", atomic_load(&g_whole_refused) == 3);
    CHECK("the total never passed 64 MB (nor 128 MB)", atomic_load(&g_whole_peak) <= 64u * MB && atomic_load(&g_whole_peak) < 128u * MB);
    // 5. Everything finalized: the total returns to 0
    h_nvnTextureFinalize(&f3); if (ok_g) h_nvnTextureFinalize(&g); if (ok_s) h_nvnTextureFinalize(&sm);
    if (ok_c) h_nvnTextureFinalize(&c); if (ok_d) h_nvnTextureFinalize(&d); if (ok_e) h_nvnTextureFinalize(&e);
    mf = nil; mg = nil; msm = nil; pf = nil; pg = nil;
    CHECK("the total returns to 0", wait_total(0, "after finalizing all"));
    fprintf(stderr, "peak %llu KB, refused %llu (%llu MB), looks skipped %llu\n", (unsigned long long)(atomic_load(&g_whole_peak) >> 10), (unsigned long long)atomic_load(&g_whole_refused),
            (unsigned long long)(atomic_load(&g_whole_refused_bytes) >> 20), (unsigned long long)atomic_load(&g_whole_noops));
    printf("cap_sparse_whole: %d checks, %d failed\n", checks, failed); return failed != 0;
} }
