// What Metal's sparse tiles look like on this GPU, for the no-BC sparse design (docs/reference/nvn-objects.md "Large sparse textures made whole without BC"): the tile shape of every
// stored format a BC texture takes without BC (ASTC 4x4 LDR / sRGB / HDR, R8, RG8, RGBA8, RGBA16F), beside ASTC 8x8 and the BC formats (where the GPU has them), for 2D, 2D array and 3D
// textures at each sparse page size, and the GPU families. A probe, not a test: it makes no texture, no heap, no command queue and runs no GPU work (only the device's answers to
// sparseTileSizeWithTextureType: and sparseTileSizeInBytes are read), and it is not in `make run` (no t_ prefix).
//   build and run by hand:  make -C dm/gfx/tests probe_sparse_tiles && dm/gfx/tests/probe_sparse_tiles
// A tile of 0 x 0 x 0 means the device does not offer a sparse tile for that type, format and page size. A phone cannot run a command line binary: dm_probe_sparse_tiles() is the whole
// probe, writing through a callback, to be called from the app (compile this file in with DM_PROBE_NO_MAIN defined)
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
typedef void (*probe_out)(const char *line, void *ctx);
static void line(probe_out out, void *ctx, const char *fmt, ...) __attribute__((format(printf, 3, 4)));
static void line(probe_out out, void *ctx, const char *fmt, ...) {
    char b[512]; va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); va_end(ap); out(b, ctx);
}
void dm_probe_sparse_tiles(probe_out out, void *ctx);
void dm_probe_sparse_tiles(probe_out out, void *ctx) { @autoreleasepool {
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    if (!dev) { line(out, ctx, "no Metal device"); return; }
    line(out, ctx, "device: %s", dev.name.UTF8String);
    line(out, ctx, "families: Apple6 %d  Apple7 %d  Apple8 %d  Apple9 %d  Apple10 %d  Metal4 %d", [dev supportsFamily:MTLGPUFamilyApple6], [dev supportsFamily:MTLGPUFamilyApple7],
         [dev supportsFamily:MTLGPUFamilyApple8], [dev supportsFamily:MTLGPUFamilyApple9], [dev supportsFamily:MTLGPUFamilyApple10], [dev supportsFamily:MTLGPUFamilyMetal4]);
    line(out, ctx, "supportsBCTextureCompression %d, recommendedMaxWorkingSetSize %llu MB", dev.supportsBCTextureCompression, (unsigned long long)(dev.recommendedMaxWorkingSetSize >> 20));
    line(out, ctx, "sparseTileSizeInBytes (the device's default page size): %lu", (unsigned long)dev.sparseTileSizeInBytes);
    static const struct { MTLSparsePageSize p; const char *name; } pages[] = {{MTLSparsePageSize16, "16 KB"}, {MTLSparsePageSize64, "64 KB"}, {MTLSparsePageSize256, "256 KB"}};
    for (unsigned i = 0; i < 3; i++) line(out, ctx, "sparseTileSizeInBytesForSparsePageSize %s: %lu", pages[i].name, (unsigned long)[dev sparseTileSizeInBytesForSparsePageSize:pages[i].p]);
    static const struct { MTLPixelFormat f; const char *name; int bc; } fmts[] = {
        {MTLPixelFormatASTC_4x4_LDR, "ASTC 4x4 LDR (BC1-3 stand-in)", 0}, {MTLPixelFormatASTC_4x4_sRGB, "ASTC 4x4 sRGB (BC1-3 sRGB stand-in)", 0}, {MTLPixelFormatASTC_4x4_HDR, "ASTC 4x4 HDR (BC6H, lossy)", 0},
        {MTLPixelFormatR8Unorm, "R8 (BC4)", 0}, {MTLPixelFormatRG8Unorm, "RG8 (BC5)", 0}, {MTLPixelFormatRGBA8Unorm, "RGBA8 (BC7)", 0}, {MTLPixelFormatRGBA16Float, "RGBA16F (BC6H)", 0},
        {MTLPixelFormatASTC_8x8_LDR, "ASTC 8x8 LDR (guest ASTC, for reference)", 0},
        {MTLPixelFormatBC1_RGBA, "BC1", 1}, {MTLPixelFormatBC2_RGBA, "BC2", 1}, {MTLPixelFormatBC3_RGBA, "BC3", 1}, {MTLPixelFormatBC4_RUnorm, "BC4", 1}, {MTLPixelFormatBC5_RGUnorm, "BC5", 1},
        {MTLPixelFormatBC6H_RGBUfloat, "BC6H", 1}, {MTLPixelFormatBC7_RGBAUnorm, "BC7", 1}};
    static const struct { MTLTextureType t; const char *name; } types[] = {{MTLTextureType2D, "2D"}, {MTLTextureType2DArray, "2D array"}, {MTLTextureType3D, "3D"}};
    line(out, ctx, "tile shape in texels (w x h x d) and its bytes, by texture type and sparse page size; 0 = not offered");
    for (unsigned f = 0; f < sizeof fmts / sizeof *fmts; f++) {
        if (fmts[f].bc && !dev.supportsBCTextureCompression) { line(out, ctx, "%-42s not on this GPU", fmts[f].name); continue; }
        for (unsigned t = 0; t < 3; t++) {
            char row[400]; size_t n = 0;
            MTLSize d = [dev sparseTileSizeWithTextureType:types[t].t pixelFormat:fmts[f].f sampleCount:1];
            n += (size_t)snprintf(row + n, sizeof row - n, "%-42s %-9s default %lux%lux%lu", fmts[f].name, types[t].name, (unsigned long)d.width, (unsigned long)d.height, (unsigned long)d.depth);
            for (unsigned i = 0; i < 3 && n < sizeof row; i++) {
                MTLSize s = [dev sparseTileSizeWithTextureType:types[t].t pixelFormat:fmts[f].f sampleCount:1 sparsePageSize:pages[i].p];
                n += (size_t)snprintf(row + n, sizeof row - n, " | %s %lux%lux%lu", pages[i].name, (unsigned long)s.width, (unsigned long)s.height, (unsigned long)s.depth);
            }
            out(row, ctx);
        }
    }
    line(out, ctx, "ASTC HDR: Metal has no query; a nonzero ASTC 4x4 HDR tile above (and Apple6 or later) is the sign that the GPU offers the format");
} }
#ifndef DM_PROBE_NO_MAIN
static void to_stdout(const char *l, void *ctx) { (void)ctx; puts(l); }
int main(void) { dm_probe_sparse_tiles(to_stdout, NULL); return 0; }
#endif
