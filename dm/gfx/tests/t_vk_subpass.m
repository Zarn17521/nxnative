// A render pass of two subpasses, the shape of Godot's mobile renderer when it tonemaps in the same pass (Until Then, chapter 3): subpass 0 draws the scene into
// attachment 0, subpass 1 reads attachment 0 as an input attachment and draws the picture that is presented into attachment 1. Each subpass is a Metal render pass of
// its own (hle_vk.m begin_sub / next_sub): subpass 1's draws must land in attachment 1, attachment 0 must keep subpass 0's drawing (stored, not cleared again), and
// attachment 1 must be cleared at its first use, subpass 1. The old layer kept only subpass 0: the second draw went into attachment 0 and attachment 1 was never written.
// A pipeline is built for the subpass it names: subpass 1's colour format (RGBA8) is not subpass 0's (RGBA16F)
#include "../vk/hle_vk.m"
int dm_guest_as_contains(uintptr_t address) { (void)address; return 0; }
void *front_metal_layer(void) { return NULL; }
module_t *module_of(const void *p) { (void)p; return NULL; }
module_t *g_mod; int g_nmod;
void svc_thread_dump(void) {}
uint64_t now_ns(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
void dm_vi_layer_crop(int c[4]) { c[0] = c[1] = c[2] = c[3] = 0; }
int dm_opmode(void) { return 1; }
static int checks, fails;
#define CHECK(c, msg) do { checks++; if (!(c)) { fails++; fprintf(stderr, "FAIL: %s\n", msg); } } while (0)

// A full-screen triangle drawing one colour into a colour attachment of the given format (built here, not through the shader table)
static VkPipeline solid(id<MTLLibrary> lib, NSString *fs, MTLPixelFormat pf) {
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; NSError *err = nil;
    pd.vertexFunction = [lib newFunctionWithName:@"vs_tri"]; pd.fragmentFunction = [lib newFunctionWithName:fs]; pd.colorAttachments[0].pixelFormat = pf;
    VkPipeline p = zalloc(sizeof *p); p->pso = [g_dev newRenderPipelineStateWithDescriptor:pd error:&err]; p->prim = MTLPrimitiveTypeTriangle;
    p->nviewport = 1; p->cull = MTLCullModeNone; p->fill = MTLTriangleFillModeFill; p->clip = MTLDepthClipModeClip;
    if (!p->pso) { printf("test pipeline: %s\n", err.localizedDescription.UTF8String); abort(); }
    return p;
}
static VkImage image(VkDevice dev, VkFormat f, uint32_t w, uint32_t h, VkImageView *view) {
    VkImageCreateInfo ici = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = f, .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 1,
                             .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                             .usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_INPUT_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT};
    VkImage im = NULL; h_vkCreateImage(dev, &ici, NULL, &im);
    if (!im) { printf("image not created\n"); abort(); }
    VkImageViewCreateInfo vci = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = im, .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = f,
                                 .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    h_vkCreateImageView(dev, &vci, NULL, view);
    return im;
}
// Copies an image's texels (bpp bytes each, in its own format) into a shared buffer, in the command buffer after the replay
static id<MTLBuffer> readback(id<MTLCommandBuffer> cb, VkImage im, NSUInteger bpp) {
    NSUInteger w = im->tex.width, h = im->tex.height;
    id<MTLBuffer> out = [g_dev newBufferWithLength:w * h * bpp options:MTLResourceStorageModeShared];
    if (!out) { printf("no readback buffer\n"); abort(); }
    id<MTLBlitCommandEncoder> be = [cb blitCommandEncoder];
    [be copyFromTexture:im->tex sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(w, h, 1) toBuffer:out destinationOffset:0
        destinationBytesPerRow:w * bpp destinationBytesPerImage:w * h * bpp];
    [be endEncoding];
    return out;
}

int main(void) {
    VkDevice dev = &g_device;
    @autoreleasepool {
        dev_init();
        enum { W = 64, H = 64 };
        NSString *src = @"#include <metal_stdlib>\nusing namespace metal;\n"
                        "vertex float4 vs_tri(uint v [[vertex_id]]) { float2 p = float2((v << 1) & 2, v & 2); return float4(p * 2 - 1, 0, 1); }\n"
                        "fragment half4 fs_blue() { return half4(0, 0, 1, 1); }\n"
                        "fragment float4 fs_magenta() { return float4(1, 0, 1, 1); }\n";
        NSError *err = nil; id<MTLLibrary> lib = [g_dev newLibraryWithSource:src options:nil error:&err];
        if (!lib) { printf("test library: %s\n", err.localizedDescription.UTF8String); abort(); }
        VkPipeline scene = solid(lib, @"fs_blue", MTLPixelFormatRGBA16Float), tonemap = solid(lib, @"fs_magenta", MTLPixelFormatRGBA8Unorm);

        VkImageView hdr_v = NULL, out_v = NULL;
        VkImage hdr = image(dev, VK_FORMAT_R16G16B16A16_SFLOAT, W, H, &hdr_v), out = image(dev, VK_FORMAT_R8G8B8A8_UNORM, W, H, &out_v);
        VkAttachmentDescription ad[2] = {
            {0, VK_FORMAT_R16G16B16A16_SFLOAT, VK_SAMPLE_COUNT_1_BIT, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, VK_ATTACHMENT_LOAD_OP_DONT_CARE,
             VK_ATTACHMENT_STORE_OP_DONT_CARE, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL},
            {0, VK_FORMAT_R8G8B8A8_UNORM, VK_SAMPLE_COUNT_1_BIT, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, VK_ATTACHMENT_LOAD_OP_DONT_CARE,
             VK_ATTACHMENT_STORE_OP_DONT_CARE, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL},
        };
        VkAttachmentReference c0 = {0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL}, in0 = {0, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL}, c1 = {1, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
        VkSubpassDescription sd[2] = {
            {.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS, .colorAttachmentCount = 1, .pColorAttachments = &c0},
            {.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS, .inputAttachmentCount = 1, .pInputAttachments = &in0, .colorAttachmentCount = 1, .pColorAttachments = &c1},
        };
        VkRenderPassCreateInfo rci = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO, .attachmentCount = 2, .pAttachments = ad, .subpassCount = 2, .pSubpasses = sd};
        VkRenderPass rp = NULL; h_vkCreateRenderPass(dev, &rci, NULL, &rp);
        CHECK(rp && rp->nsub == 2, "the render pass keeps both subpasses");
        CHECK(rp && rp->sub[1].ncol == 1 && rp->sub[1].col[0] == 1 && rp->sub[1].depth < 0, "subpass 1 draws into attachment 1");
        CHECK(rp && rp->first[0] == 0 && rp->last[0] == 1, "attachment 0 is used from subpass 0 to subpass 1 (its input)");
        CHECK(rp && rp->first[1] == 1 && rp->last[1] == 1, "attachment 1 is first used in subpass 1");

        VkImageView views[2] = {hdr_v, out_v};
        VkFramebufferCreateInfo fci = {.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO, .renderPass = rp, .attachmentCount = 2, .pAttachments = views, .width = W, .height = H,
                                       .layers = 1};
        VkFramebuffer fb; h_vkCreateFramebuffer(dev, &fci, NULL, &fb);
        VkCommandPoolCreateInfo cpi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        VkCommandPool cp; h_vkCreateCommandPool(dev, &cpi, NULL, &cp);
        VkCommandBufferAllocateInfo cai = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = cp, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
        VkCommandBuffer cb; h_vkAllocateCommandBuffers(dev, &cai, &cb);
        VkCommandBufferBeginInfo cbi = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        h_vkBeginCommandBuffer(cb, &cbi);
        VkClearValue clears[2] = {{.color.float32 = {1, 0, 0, 1}}, {.color.float32 = {0, 1, 0, 1}}};   // red, green
        VkRenderPassBeginInfo rbi = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO, .renderPass = rp, .framebuffer = fb, .renderArea = {{0, 0}, {W, H}},
                                     .clearValueCount = 2, .pClearValues = clears};
        h_vkCmdBeginRenderPass(cb, &rbi, VK_SUBPASS_CONTENTS_INLINE);
        h_vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, scene);
        h_vkCmdDraw(cb, 3, 1, 0, 0);
        h_vkCmdNextSubpass(cb, VK_SUBPASS_CONTENTS_INLINE);
        h_vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, tonemap);
        h_vkCmdDraw(cb, 3, 1, 0, 0);
        h_vkCmdEndRenderPass(cb);
        h_vkEndCommandBuffer(cb);

        rs_t rs = {0}; subq_t sq = {0}; rs.cb = [g_q commandBuffer]; rs.sq = &sq; replay(&rs, cb);
        id<MTLBuffer> hb = readback(rs.cb, hdr, 8), ob = readback(rs.cb, out, 4);
        [rs.cb commit]; [rs.cb waitUntilCompleted];
        CHECK(rs.cb.status == MTLCommandBufferStatusCompleted, "the replay completed (each subpass a valid Metal render pass)");
        const __fp16 *hp = hb.contents; const uint8_t *op = ob.contents; int hok = 0, ook = 0;
        for (int i = 0; i < W * H; i++) {
            hok += hp[4 * i] == 0 && hp[4 * i + 1] == 0 && hp[4 * i + 2] == 1 && hp[4 * i + 3] == 1;
            ook += op[4 * i] == 255 && op[4 * i + 1] == 0 && op[4 * i + 2] == 255 && op[4 * i + 3] == 255;
        }
        CHECK(hok == W * H, "attachment 0 keeps subpass 0's drawing (blue), not cleared again or drawn over by subpass 1");
        CHECK(ook == W * H, "subpass 1 draws into attachment 1 (magenta)");
        if (hok != W * H || ook != W * H)
            fprintf(stderr, "  attachment 0: %d, attachment 1: %d of %d texels as expected; first texels %g %g %g %g / %02x %02x %02x %02x\n", hok, ook, W * H,
                    (double)hp[0], (double)hp[1], (double)hp[2], (double)hp[3], op[0], op[1], op[2], op[3]);

        // Attachment 1 cleared at its first use: the same pass with subpass 1 drawing nothing leaves it green, attachment 0 blue
        h_vkResetCommandBuffer(cb, 0); h_vkBeginCommandBuffer(cb, &cbi);
        h_vkCmdBeginRenderPass(cb, &rbi, VK_SUBPASS_CONTENTS_INLINE);
        h_vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, scene);
        h_vkCmdDraw(cb, 3, 1, 0, 0);
        h_vkCmdNextSubpass(cb, VK_SUBPASS_CONTENTS_INLINE);
        h_vkCmdEndRenderPass(cb);
        h_vkEndCommandBuffer(cb);
        rs = (rs_t){0}; sq = (subq_t){0}; rs.cb = [g_q commandBuffer]; rs.sq = &sq; replay(&rs, cb);
        hb = readback(rs.cb, hdr, 8); ob = readback(rs.cb, out, 4);
        [rs.cb commit]; [rs.cb waitUntilCompleted];
        hp = hb.contents; op = ob.contents; hok = ook = 0;
        for (int i = 0; i < W * H; i++) {
            hok += hp[4 * i + 2] == 1 && hp[4 * i] == 0;
            ook += op[4 * i] == 0 && op[4 * i + 1] == 255 && op[4 * i + 2] == 0 && op[4 * i + 3] == 255;
        }
        CHECK(hok == W * H, "attachment 0 keeps subpass 0's drawing when subpass 1 draws nothing");
        CHECK(ook == W * H, "attachment 1 is cleared at the start of subpass 1, its first use");
        if (ook != W * H) fprintf(stderr, "  attachment 1: %d of %d texels green; first texel %02x %02x %02x %02x\n", ook, W * H, op[0], op[1], op[2], op[3]);
        h_vkDestroyFramebuffer(dev, fb, NULL); h_vkDestroyRenderPass(dev, rp, NULL);
        h_vkDestroyImageView(dev, hdr_v, NULL); h_vkDestroyImageView(dev, out_v, NULL); h_vkDestroyImage(dev, hdr, NULL); h_vkDestroyImage(dev, out, NULL);
    }
    printf("Vulkan subpasses: %d checks, %d failed\n", checks, fails);
    return fails != 0;
}
