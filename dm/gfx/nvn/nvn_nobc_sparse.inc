// The no-BC sparse fallbacks of the no-bc branch, in one file so an upstream merge of nvn_mtl.m has only the hooks to look at (each marked "// no-bc:" there; docs/no-bc-fallbacks.md lists them and the
// test of each). Included by nvn_mtl.m before sparse_make: it uses that file's statics (no_bc, bc_astc, tex_desc, res_add, tex_meta_set, RED_ONCE, ...) and defines
//   sp_bc_astc_1to1, nobc_sparse_guard, nobc_sparse_made   the guard and the 1:1 path (2D BC2 / BC3 as ASTC 4x4 at 64 KB, tiles converted on upload by nobc_bc_to_astc)
//   whole_* , sparse_placeholder, nobc_refuse              the budget on sparse textures made whole, and the placeholder of a refused one
//   nobc_bc_to_astc                                        the tile / tail conversion (called from sp_tile)
// No other code of the branch is here: the DM_PROBE_SPARSE hook (nvn_sparse_probe.h) and the NvPkg::refused / NvSparse::bcastc fields stay in nvn_mtl.m.

// BC2 / BC3 without BC, a 2D texture the game writes: stored as ASTC 4x4, whose Metal tile at 64 KB (256x256 texels of 16-byte blocks, probe_sparse_tiles: M1 Pro and A16) is NVN's, a block for a block
// (16 bytes, 4x4 texels): so it can be a placement sparse texture with each tile converted on upload (nobc_bc_to_astc). The other BC formats and shapes stay whole (below)
static int sp_bc_astc_1to1(const tex_t *t, int gpu) {
    uint32_t pf; int kind;
    return !gpu && t->d.target == NVN_TEXTURE_TARGET_2D && bc_astc(t, &pf) && nvn_bc_astc_fmt((uint32_t)t->d.format, &pf, &kind) && (kind == 2 || kind == 3);
}
// 1: sparse_make leaves t to the whole path: a BC format that is not the 1:1 case, without BC (the log line, once per format)
static int nobc_sparse_guard(const tex_t *t, int gpu) {
    if (!(no_bc() && nvn_fmt_bc(t->d.format) && !sp_bc_astc_1to1(t, gpu))) return 0;
        static _Atomic unsigned seen; unsigned bit = t->d.format >= 0x41 && t->d.format <= 0x50 ? 1u << (t->d.format - 0x41) : 0x10000u;
        if (!(atomic_fetch_or(&seen, bit) & bit)) MLOG("[RED] no-BC: BC sparse texture made whole until its tiles are converted (format %#x target %d, first case ser=%llu %ux%ux%u)", t->d.format, t->d.target, (unsigned long long)t->serial, t->d.width, t->d.height, t->d.depth ? t->d.depth : 1);
    return 1;
}
// A texture sparse_make made a placement sparse texture: on a GPU without BC, a BC2 / BC3 one is on the 1:1 path (its tiles are converted on upload), logged once for each
static void nobc_sparse_made(NvSparse *s, const tex_t *t) {
    s->bcastc = (uint8_t)(no_bc() && nvn_fmt_bc(t->d.format));
    if (s->bcastc) { static _Atomic unsigned seen; unsigned bit = t->d.format == 0x43 || t->d.format == 0x47 ? 1u : 2u;   // BC2 / BC3
        if (!(atomic_fetch_or(&seen, bit) & bit)) MLOG("no-BC: a BC%d sparse texture takes the 1:1 path: ASTC 4x4 at 64 KB, each tile converted with nvn_bc2astc (format %#x, first case ser=%llu %ux%u, %u levels)", bit == 1 ? 2 : 3, t->d.format, (unsigned long long)t->serial, t->d.width, t->d.height, s->levels); }
}
// Sparse textures made whole without BC, under a budget. A sparse texture that cannot be a placement sparse texture with tiles (sparse_make: the stand-in format's tile is not NVN's, the tail
// does not match) is made whole, in the stand-in format: 4 GB for a 1664x448x1344 BC1 volume (3D stays RGBA8), 8 GB for the BC6H one as RGBA16F (Metroid Prime 4's six volumes), tens of GB for Mario
// Kart World's terrain arrays. Without BC a BC sparse texture takes this way (sparse_make returns nil for it) unless it is a 2D BC2 / BC3 one stored as ASTC 4x4, whose tile equals NVN's and whose tiles
// are converted on upload (sp_bc_astc_1to1): the tile shapes of other stand-ins equal NVN's too (probe_sparse_tiles; 3D BC3 as RGBA8, which the cap test found made a placement sparse texture), but sparse_sync
// would upload the guest's BC blocks into them unconverted, so their content would be wrong until their tiles are converted (the next steps: BC1 / BC4 / BC5 at 1:2, BC7 and BC6H at 256 KB). On a phone iOS ends the process for memory long before Metal reports an error (the log of such a run just stops), and on a Mac with BC forced off (DM_TEST_NO_BC) the GPU driver has
// panicked the kernel. So the textures made whole are counted, as a running total in the stand-in format's bytes, and one that would pass the budget (DM_NVN_SPARSE_WHOLE_MB; a quarter of the working set
// by default; 0 = no cap) or half of what this process may still allocate (os_proc_available_memory, read at each texture; iOS only) is refused: an UNMAPPED placement sparse texture of the same size,
// levels and layers stands in (sparse_placeholder). It reads 0, takes the page table and no tiles, and every view, copy and clear of the guest's still finds the levels and layers it names; the
// game's mappings, unmaps and writes to its storage go on as before (they are the pool's, not the texture's) and the texture is never uploaded: each look at it is counted (g_whole_noops).
// Open: the placeholder, and the tiles' shapes the next step needs (b: map the stand-in format's own tiles), were not run on an A16; the budget is a first guess. Textures under WHOLE_MIN are never refused
#define WHOLE_MIN (16ull << 20)
static _Atomic uint64_t g_whole_bytes, g_whole_peak, g_whole_refused, g_whole_refused_bytes, g_whole_noops;
static _Atomic uint64_t g_sparse_heap_bytes, g_heap_refused;   // the placement heaps made (none is released yet), and the heaps refused: with g_whole_bytes the one running total the budget is checked against
@interface NvWholeBytes : NSObject { @public uint64_t bytes; } @end   // held by a texture made whole: its release gives the bytes back to the total
@implementation NvWholeBytes
- (void)dealloc { atomic_fetch_sub(&g_whole_bytes, bytes); }
@end
static char g_whole_key;
static void whole_account(id<MTLTexture> mt, uint64_t bytes) {
    if (!mt || !bytes || objc_getAssociatedObject(mt, &g_whole_key)) return;   // a spare taken again already counts
    NvWholeBytes *w = [NvWholeBytes new]; w->bytes = bytes; objc_setAssociatedObject(mt, &g_whole_key, w, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    uint64_t now = atomic_fetch_add(&g_whole_bytes, bytes) + bytes, pk = atomic_load(&g_whole_peak);
    while (now > pk && !atomic_compare_exchange_weak(&g_whole_peak, &pk, now)) {}
}
static uint64_t whole_cap(void) {
    static uint64_t cap; static dispatch_once_t once;
    dispatch_once(&once, ^{ const char *e = getenv("DM_NVN_SPARSE_WHOLE_MB"); cap = e && *e ? (uint64_t)strtoull(e, NULL, 10) << 20 : (uint64_t)[g_dev recommendedMaxWorkingSetSize] / 4;
        MLOG("sparse textures made whole without BC: budget %llu MB in all%s, and at most half of os_proc_available_memory for one", (unsigned long long)(cap >> 20), e && *e ? " (DM_NVN_SPARSE_WHOLE_MB)" : ""); });
    return cap;
}
// The bytes t would take made whole in the stand-in format (0: no descriptor)
static uint64_t whole_size(const tex_t *t, int packaged) { MTLTextureDescriptor *d = tex_desc(t, packaged); return d ? (uint64_t)[g_dev heapTextureSizeAndAlignWithDescriptor:d].size : 0; }
// 1: make it whole; 0: refuse it (placeholder). bytes: whole_size
static int whole_admit(const tex_t *t, uint64_t bytes) {
    if (bytes < WHOLE_MIN) return 1;
    uint64_t cap = whole_cap(), have = atomic_load(&g_whole_bytes) + atomic_load(&g_sparse_heap_bytes), avail = 0; int avail_known = 0;
#if TARGET_OS_IPHONE
    avail_known = 1; avail = (uint64_t)os_proc_available_memory();   // read again at each texture: what the process may still allocate changes with everything else (0 on a Mac: only the total counts there)
#endif
    int over_all = cap && have + bytes > cap, over_proc = avail && bytes > avail / 2;
    char left[24] = "n/a"; if (avail_known) snprintf(left, sizeof left, "%llu MB", (unsigned long long)(avail >> 20));   // os_proc_available_memory is iOS only: the half-of-it test is skipped elsewhere (avail 0)
    if (!over_all && !over_proc) return 1;
    uint64_t n = atomic_fetch_add(&g_whole_refused, 1) + 1; atomic_fetch_add(&g_whole_refused_bytes, bytes);
    if (n <= 8 || !(n & (n - 1)))
        MLOG("[RED] sparse texture ser=%llu %ux%ux%u format %#x target %d levels %u not made whole without BC: %llu MB in the stand-in format, %llu MB in use (whole textures and sparse heaps) of %llu MB, %s left to the process%s: "
             "a placeholder with no tiles stands in and reads 0 (%llu refused so far)", (unsigned long long)t->serial, t->d.width, t->d.height, t->d.depth ? t->d.depth : 1, t->d.format, t->d.target, t->d.levels,
             (unsigned long long)(bytes >> 20), (unsigned long long)(have >> 20), (unsigned long long)(cap >> 20), left, over_proc ? " (over half)" : "", (unsigned long long)n);
    return 0;
}
// An unmapped placement sparse texture of t's size, levels and layers, in the stand-in format: no tiles, reads 0. gpu: the texture of tex_mtl_'s GPU path
static id<MTLTexture> sparse_placeholder(const tex_t *t, int gpu) {
    MTLTextureDescriptor *d = tex_desc(t, !gpu); if (!d) return nil;
    d.placementSparsePageSize = t->d.target == NVN_TEXTURE_TARGET_3D ? MTLSparsePageSize16 : MTLSparsePageSize64; d.allowGPUOptimizedContents = NO;
    d.usage |= MTLTextureUsagePixelFormatView | (fmt_compressed(t->d.format) ? 0 : MTLTextureUsageRenderTarget);   // as sparse_make: no later upgrade has to remake it
    id<MTLTexture> mt = [g_dev newTextureWithDescriptor:d];
    if (!mt) { MLOG("[RED] cannot make a placeholder placement sparse texture %ux%ux%u format %#x ser=%llu: the texture is left out", t->d.width, t->d.height, t->d.depth, t->d.format, (unsigned long long)t->serial); return nil; }
    tex_tag_format(mt, t->d.format); res_add(mt); tex_meta_set(mt, t, gpu ? TEX_META_GPU_ONLY : TEX_META_PACKAGED, 0);
    return mt;
}
static void whole_noop(void) { uint64_t n = atomic_fetch_add(&g_whole_noops, 1) + 1; if (n == 1 || !(n & (n - 1))) MLOG("sparse placeholders: %llu looks at a refused texture skipped (no upload, no mapping)", (unsigned long long)n); }
// What the placement of a texture needs under the budget, for tex_mtl_'s two places that make a sparse-pool texture whole: 1 = refuse (*placeholder is the stand-in, nil if it could not be made), 0 = make it
// whole and count *wb bytes (whole_account; 0 when no budget applies)
static int nobc_refuse(const tex_t *t, int packaged, uint64_t *wb, __strong id<MTLTexture> *placeholder) {
    *wb = 0;
    if (!(t->pool && nvn_sparse_pool(t->pool) && no_bc())) return 0;
    uint64_t bytes = whole_size(t, packaged);
    if (bytes && !whole_admit(t, bytes)) { *placeholder = sparse_placeholder(t, !packaged); return 1; }
    *wb = bytes; return 0;
}
// A re-uploaded texture takes the count of the one it replaces
static void nobc_whole_carry(id<MTLTexture> old, id<MTLTexture> nt) { NvWholeBytes *oh = objc_getAssociatedObject(old, &g_whole_key); if (oh) whole_account(nt, oh->bytes); }
// A BC2 / BC3 tile or tail level, deswizzled to its linear blocks at `blocks` (pitch bytes a block row), becomes ASTC 4x4 blocks in the same place: a block for a block, the same 16 bytes, so the blit that follows is
// unchanged. `scratch` (a tile's worth: the look's tile buffer, free once the tile is deswizzled) holds the result on its way back
static void nobc_bc_to_astc(const tex_t *t, uint8_t *scratch, uint8_t *blocks, size_t pitch, uint32_t w, uint32_t h) {
    size_t n = pitch * ((h + 3) / 4);
    if (n > SP_TILE || nvn_bc2astc((uint32_t)t->d.format, blocks, pitch, w, h, scratch, pitch)) { RED_ONCE(183, "sparse tile of format %#x not converted to ASTC (%ux%u texels, %zu bytes): left as it is", t->d.format, w, h, n); return; }
    memcpy(blocks, scratch, n);
}
// A placement heap of `bytes` for sparse tiles, made when no free tile is left: 1 = do not make it (sp_slot / sp16_slot then give no tile, the log line RED_ONCE(144), and the tile stays unmapped and reads 0). Without BC
// the heaps count in the same running total as the textures made whole (budget: DM_NVN_SPARSE_WHOLE_MB), so a heap that would pass it is refused; on iOS also one the process has no room for: it must leave more than
// twice the heap and 256 MB of what os_proc_available_memory says (read at each heap), as a heap is reserved whole and iOS ends the process, with no log line, before Metal says no
static int nobc_heap_refuse(uint64_t bytes, int is3d) {
    if (!no_bc()) return 0;
    uint64_t cap = whole_cap(), have = atomic_load(&g_whole_bytes) + atomic_load(&g_sparse_heap_bytes), avail = 0; int avail_known = 0;
#if TARGET_OS_IPHONE
    avail_known = 1; avail = (uint64_t)os_proc_available_memory();
#endif
    int over_all = cap && have + bytes > cap, over_proc = avail_known && avail <= 2 * bytes + (256ull << 20);
    if (!over_all && !over_proc) return 0;
    uint64_t n = atomic_fetch_add(&g_heap_refused, 1) + 1;
    char left[24] = "n/a"; if (avail_known) snprintf(left, sizeof left, "%llu MB", (unsigned long long)(avail >> 20));
    if (n <= 8 || !(n & (n - 1)))
        MLOG("[RED] no-BC: a %llu MB%s placement heap for sparse tiles not made: %llu MB in use (whole textures and sparse heaps) of %llu MB, %s left to the process%s; the tile stays unmapped and reads 0 (%llu refused so far)",
             (unsigned long long)(bytes >> 20), is3d ? " (3D)" : "", (unsigned long long)(have >> 20), (unsigned long long)(cap >> 20), left, over_proc ? " (not over twice the heap and 256 MB)" : "", (unsigned long long)n);
    return 1;
}
static void nobc_heap_made(uint64_t bytes) { if (no_bc()) atomic_fetch_add(&g_sparse_heap_bytes, bytes); }
