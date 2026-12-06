# The Legend of Zelda: Link's Awakening (01006BB00C6F0000): the rewriter's patches of this game's own builds. dm/tools/patch_nso.py loads every profile's patches.py and applies those of a module's NSO build ID;
# CUTS, OBS and FRAME_STEP as described there ("Registered patches"). Patches of Nintendo SDK module builds are in dm/tools/sdk_patches.py
from nso_asm import ADRP, B
CUTS = {
  # The Legend of Zelda: Link's Awakening 1.1.0 (v131072) main: the physics step (main+0x15730, main thread) rebuilds each world's PhysX completion task in place
  # (a PxLightCpuTask at world+0xc8) and passes it to simulate. A worker runs it (main+0x10ccf80: fetchResults, world+0x1d8 done = 1, notify, unlock) and then calls its
  # release (main+0x10cd070), which calls the task's own destructor: vtable back to the PxLightCpuTask base, mTm = 0 (main+0x10cced0). At 30 fps the game steps twice
  # per frame (step, wait, step, wait); the unlock hands the world's mutex to the woken main thread, and when the worker is descheduled there the main thread's
  # next step rebuilds the task before the late destructor runs, which then wipes the new task. The next simulation's NpSceneCompletion::release reads its mTm = 0:
  # crash at main+0x10ccf28 (lr main+0x13c236c; seen on the iPhone and in 2 of 5 Mac runs, in every Mac run under CPU load). The workers can run on other cores:
  # unlock does not protect their later destructor writes. Actual-instruction replay confirms the guest lifetime race. The release becomes a plain ret: the destructor only resets the vtable and mTm (no resources), the step rebuilds every field, and this
  # release is used by this one vtable (main+0x1c51308 slot 7) only
  '909e904af78ac1b8deefe97ab2ccdb51': [
    (0x10cd070, '080040f9', 'c0035fd6', 'physics completion task release (calls its own destructor): ldr x8,[x0] → ret (no longer destroyed; the step function rebuilds it in place every step)'),
  ],
}

_la_110 = '909e904af78ac1b8deefe97ab2ccdb51'


def _bcond(cond, frm, to):   # b.<cond> to
    off = to - frm; assert -(1 << 20) <= off < (1 << 20) and off % 4 == 0
    return 0x54000000 | (((off >> 2) & 0x7FFFF) << 5) | cond


# Render scale of Link's Awakening 1.1.0 (v131072) main. The screen size function main+0x1023720 (called at startup from main+0xaa40 and on an operation mode change from
# main+0x10235f0) picks the size from the mode: handheld 1280x720 (csel w1 / w2 at main+0x1023764), docked 1920x1080 (main+0x10237d8, then b main+0x102376c). Both paths
# meet at main+0x102376c (adrp x8, the renderer global) with w1 = width and w2 = height, which main+0x10238c0 then stores (this+0x6e28 / +0x6e2c), passes to
# nn::vi::SetLayerCrop and gives to the scene renderers (main+0x1026ee0, main+0x1027310). The stub scales w1 / w2 by the host's render scale (state +0x10), rounded to
# even, when it is above 0 and below 1.0; 1.0 (the default) keeps the game's size. x8 is set by the replayed adrp and x9 is loaded right after it; v16 / v17 are not
# used by the function. The scale holds for the run: the game reads it at startup and on a docked / handheld change
def render_scale(ctx):
    here, emit = ctx.here, ctx.emit
    site = 0x102376c
    ctx.site(site, '286500b0')   # adrp x8, #0x1cc8000
    start = here()
    emit(ADRP(8, here(), ctx.state))
    emit(0xbd401110)   # ldr s16,[x8,#0x10]      render scale
    emit(0x1e2e1011)   # fmov s17,#1.0
    emit(0x1e312200)   # fcmp s16,s17
    orig = start + 0x3c   # the replayed adrp after the 15 words of the scale
    emit(_bcond(0xa, here(), orig))   # b.ge orig      1.0 or above: the game's size
    emit(0x1e202208)   # fcmp s16,#0.0
    emit(_bcond(0xd, here(), orig))   # b.le orig      none written
    for w in (0x1e220031,   # scvtf s17,w1
              0x1e300a31,   # fmul s17,s17,s16
              0x1e200221,   # fcvtns w1,s17          width
              0x121f7821,   # and w1,w1,#~1
              0x1e220051,   # scvtf s17,w2
              0x1e300a31,   # fmul s17,s17,s16
              0x1e200222,   # fcvtns w2,s17          height
              0x121f7842):  # and w2,w2,#~1
        emit(w)
    assert here() == orig
    emit(ADRP(8, here(), 0x1cc8000))   # the replaced adrp x8, #0x1cc8000
    emit(B(here(), site + 4))
    ctx.put(site, [B(site, start)], "render scale: the screen size (1280x720 handheld, 1920x1080 docked) times the host's render scale (state +0x10; 1.0 = the game's size)")
    ctx.render_scale = 1   # it only lowers the game's size


FRAME_STEP = {_la_110: render_scale}

# How general each patch is and could be (dm/tools/docs_patches.py "Binding", listed in docs/agents/game-patches.md): what, its binding now, the loosest it could have (goal),
# purpose, why; blocked or kept: why the gap stays open (cannot close yet, or left open on purpose); checked: what was checked on game files (else a judgement)
BINDING = [
    {'what': 'PhysX completion task release', 'now': 'build', 'goal': 'game', 'purpose': 'race',
     'why': "a lifetime race in the game's own completion task (its release slot serves this one vtable)"},
    {'what': "render scale: the screen size times the host's render scale", 'now': 'build', 'goal': 'game', 'purpose': 'rendering',
     'why': "the size is chosen in the game's own screen size function (handheld / docked immediates); a fingerprint rule could carry it to other builds",
     'checked': '1.1.0 main: both mode paths join at main+0x102376c with w1 / w2 = width / height, then main+0x10238c0 sets the layer crop and resizes the renderers (2026-12-06)'},
]
