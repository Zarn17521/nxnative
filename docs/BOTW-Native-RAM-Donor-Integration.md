# BOTW Native RAM Donor Integration

Status: source audit in progress; no BOTW allocation path is routed to Donor yet.

Target: `01007EF00011E000` (Breath of the Wild, Switch).

## Confirmed source facts

- The `no-bc` branch's BOTW profile declares a 4 GiB guest reservation, a 256 MiB alias region, a 256 MiB stack region, and an app pool of `0xCD500000`. These are existing guest memory-layout parameters and must not be replaced with a Donor mapping.
- The BOTW profile identifies the Nintendo EPD engine (sead / agl / gsys / ksys, NintendoWare, Havok, NVN), not Unreal Engine.
- The existing `dm/host/hle_uemalloc.c` adapter is specifically for Unreal Engine's `FMallocBinned3`. It relies on UE-specific vtable layouts, allocator callbacks, and free/TLS-cache behavior. It is not a BOTW allocator adapter.
- The existing `dm/host/hle_stack_alloc.c` intercepts Nintendo SDK `AddressSpaceAllocator::AllocateSpace` only to identify stack-region allocations and place guest stacks. Non-stack allocators deliberately pass through to the SDK.
- The current `no-bc` branch does not contain the donor bridge sources (`zn_donor_bridge.m/.h`) or donor pool implementation used on the separate donor telemetry branch.
- The iOS project compiles generated host sources from `dm/host/Makefile` into `dm/ios/Gen/src`; adding an adapter requires both host build inclusion and iOS source/link integration.

## Safety constraints

1. Do not redirect `SetHeapSize`, the guest heap, alias region, app pool, GPU resources, or stack allocations to Donor.
2. Do not infer BOTW allocation/free callbacks from the UE adapter.
3. Do not publish a Donor allocation unless the adapter can prove the exact allocation family, alignment, lifetime, matching free/realloc behavior, and safe fallback.
4. Preserve the original BOTW allocator as the fallback for every unsupported or failed request.
5. Keep this work on a dedicated branch; do not change the `no-bc` baseline.

## Required evidence before enabling BOTW allocations

- Identify a BOTW-specific native allocator entry point from the exact BOTW executable/module version.
- Verify its allocation, zeroing, realloc/move, free, and shutdown semantics, including thread and pool ownership.
- Add a BOTW-only adapter with explicit allocation classification and ownership checks.
- Add host tests for size/alignment boundaries, realloc, free, double-free, disconnect, pressure fallback, and session shutdown.
- Build the iOS target and verify the donor bridge is actually linked into the produced app executable.
- On-device, show nonzero BOTW Donor allocation counters while the game is running; a connected XPC session or a nonzero mapped pool alone is not proof.

## Current decision

The existing source does not yet establish a safe BOTW heap allocation/free contract. Therefore this branch intentionally contains no production allocator redirection. The next source-audit step is to trace the BOTW SDK memory APIs and the guest heap implementation before implementing an adapter. This is a fail-closed checkpoint, not a completed Donor integration.

## Additional audit: guest memory is a fixed-address contract

The existing `dm/host/hle_svc.c` implementation confirms why a generic heap redirect is unsafe:

- `SetHeapSize` returns the single reserved `g_heap` base to the guest and changes only the accessible span with `mprotect`; shrinking calls `guest_release`, and regrowth may call `guest_zero`.
- The heap is part of one contiguous guest address-space reservation. Guest heap bounds checks, direct guest reads/writes, and the application-pool accounting all depend on that address range.
- `guest_release` has different semantics when `DM_GUEST_FILE` is enabled: it protects the range and punches sparse-file blocks; it does not transfer the storage to another allocator.
- The alias region is mapped/unmapped as a separate high-churn region (the source comments report Zelda workloads around 0.5 GB/s). It has its own page bitmap, zeroing, device-shared tracking, and release behavior.
- GPU-shared ranges are tracked separately because a Metal buffer may continue to own the old pages after guest unmap; reclaiming them prematurely can split CPU and GPU views.

Therefore, a Donor pointer cannot simply be substituted for a BOTW guest-heap pointer or be returned by `SetHeapSize`. Any future adapter must intercept a verified BOTW engine-owned allocation API above this guest address-space layer, and must prove that the corresponding consumer accepts non-guest addresses and that all realloc/free/device-sharing paths preserve ownership. Until that evidence exists, the only safe behavior is the existing guest allocator with Donor disabled for BOTW.

## Native allocator investigation (2026-12-07)

The BOTW profile and existing host hooks were inspected directly on `no-bc`.

### What the source does establish

- `dm/games/01007EF00011E000/game.tsv` identifies BOTW main build ID `cd57b23fa4bbad65803d9788c01821ee`, with SDK 20.5.22 and the EPD / sead / agl / gsys / ksys engine stack.
- The BOTW `patches.py` has build-specific hooks for VFR timing, render scale, screen aspect and UI layout. The only `allocate` match in its early VFR contract is a VFR clock initializer, not a memory allocator.
- The generic host allocator replacement `hle_uemalloc.c` installs only after the rewriter identifies an Unreal `FMallocBinned3` vtable and constructor. Its allocation functions use a host malloc zone and its ownership check explicitly excludes addresses inside the guest address-space block. This mechanism cannot identify or replace BOTW's Nintendo EPD allocator.
- `hle_stack_alloc.c` intercepts Nintendo SDK `AddressSpaceAllocator::AllocateSpace` only when the allocator instance is proven to own the guest stack region. All other instances call the original SDK implementation. It is not a general game-object allocator hook.
- The iOS project links generated host C sources from the Makefile compile graph; adding an isolated source file without proving its HLE registration and build inclusion would not create a functioning BOTW integration.

### Why no allocator patch is being guessed

The available source identifies the BOTW main build ID and contains other verified patches, but it does not yet provide a verified EPD allocator vtable, allocator instance, or matching allocate/free/reallocate entry points. A generic search term or a function named `allocate` is insufficient to establish ownership semantics. The exact BOTW main NSO / executable image must be examined against this build ID and its relocations, then every candidate call path must be traced to its free and move/realloc behavior.

### Next implementation gate

Before writing a production adapter, the audit must produce all of the following from the exact BOTW main image:

1. A uniquely identified allocator interface and its construction / installation path.
2. Exact allocation and deallocation call sites, with sizes, alignments, zeroing rules and error behavior.
3. Reallocation / move behavior and any thread-local caches or deferred frees.
4. Proof that the returned memory is used only by CPU-side EPD objects and is not passed to NVN / Metal as device-shared backing.
5. A fallback-preserving interception point that can be disabled at runtime and cannot return a Donor pointer after a session disconnect.

Until those facts are proven, the BOTW donor adapter remains disabled. This branch currently records an audit only; it does not yet change the executable, allocator, HUD, or IPA.


## Matching ExeFS recovered from GitHub Actions (2026-12-07)

The required executable was found in the repository's existing Actions artifacts; no new game-data upload was needed for this audit step.

- Artifact: `BOTW-ExeFS-main-v1114112`
- Artifact ID: `15932477843`
- Downloaded archive: `BOTW-ExeFS-main-v1114112.zip`
- Archive contents: one file named `main` (18,782,505 bytes); the archive does not contain ROMFS or the complete ExeFS directory.
- NSO magic: `NSO0`
- Embedded build ID at NSO header offset `0x40`: `cd57b23fa4bbad65803d9788c01821ee`
- Result: **exact match** for the BOTW 1.9.0 profile build ID.
- SHA-256 of extracted `main`: `f6f0b20bb1f2b67d164c24871cd473147eef1d285f12e7bd492e3126c6022e27`
- SHA-256 of downloaded ZIP: `8e68e421a630b7f2152a2a848652d79b5a8ce37c1c1b95823d5cd2a70cd92055`

This confirms the correct main executable is now available for static analysis. It does **not** yet identify a safe allocator hook: allocation, free, realloc/move, thread-cache and CPU/GPU ownership paths still need to be traced from this image. The archive is an audit input only and must not be added to the requested slim IPA.


## Matching main NSO: preliminary static inventory (2026-12-07)

The recovered `main` NSO was decompressed for read-only inspection. Its NSO magic and embedded build ID match the profile. The decompressed segment sizes are:

- Text: 22,682,724 bytes, virtual address `0x0`
- Read-only data: 6,124,336 bytes, virtual address `0x15A2000`
- Data: 2,327,000 bytes, virtual address `0x1B7A000`

The executable's retained symbol/string inventory includes these Nintendo SDK allocator interfaces:

- `nn::mem::StandardAllocator::Initialize` (two overloads)
- `nn::mem::StandardAllocator::Allocate(size, alignment)`
- `nn::mem::StandardAllocator::Allocate(size)`
- `nn::mem::StandardAllocator::Free(pointer)`
- `nn::mem::StandardAllocator::Reallocate(pointer, size)`
- `nn::mem::StandardAllocator::Finalize`
- `nn::lmem::CreateFrameHeap`, `AllocateFromFrameHeap`, and `DestroyFrameHeap`

Other allocator families are also present in the image's symbol/string inventory:

- `nv::SetGraphicsAllocator` and `nv::SetGraphicsDevtoolsAllocator`
- `movie::SetAllocator`
- Havok heap/free-list allocator types, including `hkContainerHeapAllocator` and `hkFreeListMemorySystem`

### Interpretation and next checks

This is a useful lead: the matching BOTW main image contains named Nintendo allocator APIs, including a StandardAllocator interface with explicit size/alignment, free and realloc operations. It is **not yet proof** that BOTW's long-lived EPD object heap uses this allocator, nor that its returned pointers can safely live outside the guest address-space mapping.

Next, trace each candidate's code and call sites to establish:

1. Which allocator instances are constructed and initialized, and which heaps/backing regions they own.
2. Whether the StandardAllocator API is used by EPD gameplay objects, temporary/frame heaps, resource loading, audio, or graphics only.
3. Whether every candidate allocation has matching Free/Reallocate behavior and how realloc failure preserves the old allocation.
4. Whether pointers escape to guest-address-space APIs, NVN/graphics, audio pools, file/resource handles, or other systems.
5. Whether allocator callbacks can be wrapped without changing pointer identity, alignment, thread-local caches, or shutdown order.

Do not hook the graphics allocator, movie allocator, frame heaps, or StandardAllocator globally based only on these names. No production hook is enabled by this inventory.


## Ordered delivery plan and current gates

The requested deliverable is a Donor-enabled **slim IPA shell only**. Do not package ROMFS, NSP, ExeFS, or other game data into that IPA. The previously edited IPA+ROMFS workflow is not the build path for this deliverable.

| Order | Work item | State | Exit condition |
|---|---|---|---|
| 1 | Audit BOTW guest heap, alias, stack and GPU memory ownership | Done (source audit) | Keep SetHeapSize / g_heap / alias mapping unchanged |
| 2 | Obtain and identify the exact BOTW main executable | Done: matching NSO recovered from Actions artifact | NSO magic and build ID verified against profile |
| 3 | Identify EPD allocator and trace allocate / free / realloc / move / alignment / zeroing / thread-cache semantics | In progress; exact main image available | Documented call graph and tests for all ownership paths |
| 4 | Implement BOTW-only adapter with native fallback and runtime opt-in | Not started; depends on 3 | No donor pointer escapes after disconnect; all unknown/unsupported requests use original allocator |
| 5 | Add host tests and BOTW binary-signature validation | Not started; depends on 4 | Positive fixture plus negative/wrong-build fixtures; CI green |
| 6 | Integrate adapter with the existing ZN Donor bootstrap/session contract | Not started; depends on 4 | XPC handshake, map/release, disconnect and telemetry tests pass |
| 7 | Add truthful in-game HUD telemetry | Not started for this branch | Connected status separate from bytes actually allocated; no fake Donated RAM |
| 8 | Build a separate slim-IPA-only workflow | Blocked: exact IPA bytes and signing inputs required | Replaces only the compatible NxNative executable; preserves app metadata/resources and signs successfully |
| 9 | Install and test on iPhone 15 A16 | Not started | App launches, BOTW loads, donor allocations are nonzero, fallback/disconnect and memory-pressure tests pass |

### Input status for steps 2–3

The matching BOTW 1.9.0 `main` executable has now been recovered from the repository's Actions artifact and its build ID verified (see the section above). Allocator reverse engineering can proceed from this exact image. The slim IPA shell remains a separate packaging input; the Drive service account must be tested for access when packaging begins, or the user will need to upload that IPA. Do not substitute the slim IPA or ROMFS for the executable during allocator analysis.

### Packaging safety

The final IPA workflow must verify the input IPA's bundle identifier, executable name, architecture, minimum iOS version, entitlements and embedded provisioning profile before replacing anything. Replacing a signed executable invalidates the original code signature; the resulting app must be re-signed with compatible signing assets. If the required signing assets or matching bundle identity are unavailable, publish an unsigned build artifact only when explicitly requested, and do not label it installable.

### Current honest status

Steps 1 and the repository-side audit notes are complete. The adapter, donor-backed BOTW allocations, BOTW HUD telemetry, slim IPA artifact and device validation are **not complete**. No production allocator hook has been guessed or enabled. This is intentional: without the matching executable, writing offsets or selecting a C++ vtable would be unsafe.


## Follow-up static audit: exact StandardAllocator symbol strings (2026-12-07)

The recovered NSO was downloaded again from Actions artifact `15932477843`, decompressed read-only, and its three segment sizes reproduced (text 22,682,724 bytes; RO 6,124,336 bytes; data 2,327,000 bytes). The RO segment contains the following exact Itanium C++ mangled symbol strings:

- `_ZN2nn3mem17StandardAllocatorC1Ev` — constructor
- `_ZN2nn3mem17StandardAllocator10InitializeEPvmb` — Initialize with backing pointer, size and boolean
- `_ZN2nn3mem17StandardAllocator8AllocateEmm` — Allocate(size, alignment)
- `_ZN2nn3mem17StandardAllocator8AllocateEm` — Allocate(size)
- `_ZN2nn3mem17StandardAllocator4FreeEPv` — Free(pointer)
- `_ZN2nn3mem17StandardAllocator10ReallocateEPvm` — Reallocate(pointer, size)
- `_ZN2nn3mem17StandardAllocatorC1EPvm` — constructor with pointer and size
- `_ZN2nn3mem17StandardAllocator10InitializeEPvm` — Initialize(pointer, size)
- `_ZN2nn3mem17StandardAllocator8FinalizeEv` — Finalize

The same RO string inventory includes `nn::lmem::CreateFrameHeap`, `AllocateFromFrameHeap`, and `DestroyFrameHeap`, plus graphics/movie allocator registration APIs. These are candidate interfaces only.

### What this pass did not establish

- The strings are names in the executable's read-only symbol/string inventory; they do not, by themselves, prove that each implementation is present as callable code in this NSO, identify a code address, or provide a call graph.
- No verified constructor/Initialize call site or allocator instance has yet been tied to BOTW's gameplay object allocations.
- No proof yet that pointers from this allocator are independent of the guest address-space heap or safe for Donor-backed memory.
- No allocate/free/reallocate call-site trace, thread-cache audit, or CPU-versus-GPU escape analysis has been completed.

### Next safe investigation

Do not convert RO string offsets into hook offsets. The next step is to resolve the NSO's dynamic symbol/relocation metadata and map any defined symbols to executable addresses, then trace their callers and matching lifetime operations. If this image does not retain enough metadata for a reliable call graph, use a matching unstripped SDK/library build or an explicitly provided debug symbol package. Production adapter work remains blocked until this evidence exists.


## Follow-up NSO dynamic-symbol and PLT call-site trace (2026-12-07)

The MOD0 dynamic pointer was resolved and the ELF64 dynamic table parsed from the exact matching NSO. This is stronger evidence than the earlier RO string scan.

### Dynamic import facts

- `DT_SYMTAB`: VA `0x15b4f00`; `DT_STRTAB`: VA `0x15b7ed0`; `DT_STRSZ`: `0x5684`; `DT_SYMENT`: `0x18`.
- The StandardAllocator dynamic symbols are undefined imports (`st_shndx = 0`, `st_value = 0`), not local code definitions in `main`.
- The PLT relocation table has `DT_JMPREL = 0x15a8d98`, `DT_PLTRELSZ = 0x2b08`, and `DT_PLTREL = RELA`.
- The imports resolve to these PLT slots:
  - constructor: `0x15a02d0`
  - `Initialize(backing,size,bool)`: `0x15a02e0`
  - `Allocate(size,alignment)`: `0x15a02f0`
  - `Free(pointer)`: `0x15a0300`
  - `Allocate(size)`: `0x15a0310`
  - `Reallocate(pointer,size)`: `0x15a0340`
- The Free import is present in the PLT relocation table, but a direct `BL` to its PLT slot was not found in the disassembled text. It may be used as a callback/function pointer or through another indirection; its use has not been proven yet.

### One concrete allocator setup path

Static call-site tracing found a setup routine at text VA `0x710` which:

1. Calls `nn::os::SetMemoryHeapSize(0xC3000000)` (the immediate is encoded as signed `-0x3d000000`).
2. Calls `nn::os::AllocateMemoryBlock(&block, 0x02000000)` to obtain a 32 MiB block.
3. Passes that block and the 32 MiB size to a helper at `0x750`.
4. The helper constructs a `nn::mem::StandardAllocator` at global object VA `0x1db22e8`, then calls `Initialize(block, 32 MiB, false)`.

This proves that this particular StandardAllocator instance is backed by a separately allocated 32 MiB memory block, rather than being simply the guest `SetHeapSize` base. It does **not** yet prove which subsystem owns the block, whether gameplay object pointers use it, or whether its allocation results can safely be mapped to a separate process's Donor region.

### Wrapper behavior and usage counts in the disassembled image

- A wrapper at `0xeba0` calls `StandardAllocator::Allocate(size)`; on success it clears the returned range with `memset`. It is directly called 76 times in the text image.
- A wrapper at `0xec10` calls `StandardAllocator::Reallocate(pointer,size)`; it is directly called 165 times.
- A wrapper at `0xec60` calls `StandardAllocator::Allocate(size,alignment)`; no direct `BL` callers were found in this pass.
- The imported `Free(pointer)` has not yet been tied to a matching free wrapper/callback and deallocation call graph.
- These counts are static direct-call counts in this exact main image, not runtime counts or proof of which engine subsystem is using the allocator.

### Decision after this pass

The investigation has now identified a real, separately-backed StandardAllocator instance and its initialization size, plus reallocation and zeroing-allocation wrapper call sites. This is a promising candidate, but the missing deallocation ownership path and subsystem/pointer-escape analysis are still hard blockers. Do not redirect this pool to Donor yet. Next trace the Free callback path, identify the 32 MiB block's owner and consumers, and verify whether returned pointers reach guest-address-space or graphics APIs.


### Free path correction and matching lifetime evidence

A broader control-flow search found that the imported `StandardAllocator::Free(pointer)` is used by a tail-call wrapper, not by a direct `BL` instruction:

- Wrapper at text VA `0x6f0` checks for a null pointer, loads the same global StandardAllocator object at `0x1db22e8`, and tail-branches to the Free PLT slot at `0x15a0300`.
- The wrapper at `0x6f0` has 659 direct `BL` callers in the main text image.
- Another direct tail-branch to the Free PLT slot exists at `0xe942dc`; the other listed branch at `0x13fcf0c` is in the same text image.
- Together with the 165 calls to the Reallocate wrapper at `0xec10` and the 76 calls to the zeroing Allocate wrapper at `0xeba0`, this establishes that the same separately-backed StandardAllocator instance has allocation, reallocation, and deallocation wrapper paths used by multiple call sites.

These are static call-site counts, not proof of runtime execution or the identity of every object family. The exact aligned-allocation wrapper remains without a direct `BL` caller in this pass. The next blocker is no longer simply “find Free”: it is to classify the allocator's consumers, establish whether all 659 free callers correspond to allocations from this pool, and audit pointer escapes into guest-address-space, resource, audio, and graphics APIs.


### Wrapper-level ABI and fallback behavior (reproduced from exact text bytes)

A fresh disassembly of the recovered NSO confirms the wrapper instruction sequences:

- `0x6f0` is a null-safe free wrapper. It loads the allocator object at `0x1db22e8` and tail-branches to the imported Free PLT thunk at `0x15a0300`.
- `0xeba0` accepts two integer arguments, multiplies them to obtain the byte count, checks the initialized flag at `0x1db22e0`, and calls `Allocate(totalBytes)`. On success it calls `memset(result, 0, totalBytes)`; if the allocator is not initialized or allocation fails, it takes the SDK error path and returns null.
- `0xec10` checks the same initialized flag, calls `Reallocate(pointer, size)`, and returns the new pointer when non-null. If unavailable or failed, it takes the SDK error path and returns null. The wrapper itself does not implement a copy/free fallback.
- `0xec60` checks the same initialized flag and calls `Allocate(size, alignment)`; unavailable or failed allocation takes the SDK error path.
- `0x750` constructs the same allocator object, initializes it with the separately allocated 32 MiB backing block, then stores the block pointer and size in adjacent globals.

This makes the wrapper contract clearer, but it also exposes a significant integration risk: the existing Reallocate wrapper does not itself preserve the old allocation on failure or copy data. That behavior is delegated to the imported Nintendo SDK implementation. A Donor adapter must preserve that exact SDK contract and cannot safely replace only Allocate while leaving Reallocate/Free ownership split across pools.

The 32 MiB pool is a separately-backed allocator instance and has a consistent wrapper-level allocate/reallocate/free family. Its owning subsystem and all consumers remain unidentified. No production changes are justified yet.


### Caller-side allocation shape and corrected static counts (2026-12-07)

A fresh full-text disassembly of the exact NSO was regenerated and selected caller contexts inspected.

- The zeroing allocation wrapper at `0xeba0` is called directly 76 times.
- The reallocation wrapper at `0xec10` is called directly 167 times in the regenerated disassembly (the earlier 165 count was an incomplete search and is superseded).
- The aligned allocation wrapper at `0xec60` has two tail-branch forwarding sites (`0xe9428c` and `0x13e7428`); counting only direct `BL` instructions incorrectly reports zero.
- The null-safe Free wrapper at `0x6f0` has 659 direct call sites.
- The allocator setup routine at `0x710` has no direct `BL` caller in the text image; its invocation path may be indirect or established by initialization metadata. Its lifecycle/registration path is therefore still unknown.

Selected caller contexts show this pool is not limited to one simple object shape: for example, call sites around `0x4d11ec` and `0x4d1424` request 48-byte zeroed records and then initialize reference-count/state fields; a call site around `0x4d4548` requests a 16-byte zeroed record. Another path around `0x4ce92c` grows an existing allocation using a computed byte count and only replaces the stored pointer after Reallocate returns non-null. This is consistent with dynamic container/object storage, but the stripped call graph does not identify the owning engine subsystem or prove the full set of pointer consumers.

### Updated integration decision

The pool is a plausible general-purpose object/storage allocator, not yet a proven BOTW gameplay heap suitable for external Donor pointers. The 32 MiB backing block owner, allocator initialization trigger, exact allocation families, and all pointer escape destinations remain unresolved. The adapter must not be implemented by substituting pointers at these wrappers until those are proven. Preserve the native allocator and fallback unchanged.


## Cross-check against the BOTW profile and memory notes (2026-12-07)

The current `no-bc` BOTW profile and game README were re-read as a cross-check against the main-NSO allocator investigation.

- BOTW 1.9.0 is identified as SDK 20.5.22, with modules `main`, `subsdk0` and `sdk`; the profile build IDs are `main=cd57b23fa4bbad65803d9788c01821ee` and `sdk=574284b40c06cf1821a44857939083be`.
- The README explicitly says the NPDM has no system resource and BOTW uses `SetHeapSize`, with the current 4 GiB guest layout: 256 MiB front, 256 MiB alias, 256 MiB stack, and the remaining guest heap. It also documents an SDK-wide 1 GiB-to-62 MiB node-area cut inherited from the same SDK build used by Tears of the Kingdom.
- The README documents a separate model-resource/frame-heap path and GPU command-memory sizing, showing why a generic object pointer may have consumers with resource and GPU lifetimes.

### Important clarification to the earlier 32 MiB finding

The main-image setup routine calls `nn::os::AllocateMemoryBlock` for 32 MiB and passes the returned block to `StandardAllocator::Initialize`. This proves a separately obtained backing block for that allocator instance; it does **not** prove that the block is outside BOTW's guest heap or independent of the guest address-space mapping. Given the profile's `SetHeapSize` layout, the conservative interpretation is that the block may itself be allocated from the guest heap unless the SDK implementation and runtime mapping prove otherwise.

Accordingly, the earlier phrase “rather than being simply the guest SetHeapSize base” must not be interpreted as “outside guest memory” or “safe to replace with cross-process Donor memory.” The pool is only separately allocated within the game's memory model; its address-space provenance remains unresolved.

### Revised decision

Do not implement a Donor substitution at the StandardAllocator wrappers on current evidence. First establish the semantics and backing source of `AllocateMemoryBlock` for SDK 20.5.22, trace the allocator's consumers, and prove that candidate objects can safely use non-guest pointers across all readers, writers, reallocations, frees, resource and GPU APIs. The profile's 4 GiB guest heap and alias region remain untouched.


## Follow-up: existing BOTW build artifacts and compatibility report (2026-12-07)

The Actions artifact inventory was checked again before attempting any IPA packaging.

- Existing slim artifact: `BOTW-NoBC-iPhone15-A16-Slim-IPA`, artifact ID `15934847068`, from run `47524442739` on `no-bc`, size 1,351,268,257 bytes.
- The same run uploaded `BOTW-RAM-Donor-Compatibility-Report`, artifact ID `15934374513`. Its contents state:
  - Status: **NOT CONNECTED**.
  - The supplied source IPA predates the NxNative Donor adapter and repackaging alone cannot add native code.
  - The existing adapter branch targets Unreal Engine's allocator; BOTW does not expose that contract.
  - A BOTW-specific allocator integration and matching ZN's Library Host Donor service build are required before claiming donor-backed allocations.
  - Shared memory does not create additional physical RAM.
- The Actions artifact inventory did not contain a matching BOTW SDK 20.5.22 `sdk` module artifact. The profile records SDK build ID `574284b40c06cf1821a44857939083be`, but the recovered artifact so far contains only the matching `main` NSO.

### Updated next steps

1. Recover the exact SDK 20.5.22 `sdk` module matching build ID `574284b40c06cf1821a44857939083be`, or obtain matching SDK symbols/source. This is the next static-analysis input for `AllocateMemoryBlock`.
2. Trace the 32 MiB block provenance, allocator initialization lifecycle, consumer families and pointer escapes. Do not hook the allocator before that evidence is complete.
3. Only after the native adapter has a proven contract, integrate the BOTW guest bridge with the ZN Donor Host contract and add fail-closed host tests.
4. Build and test the Donor-enabled NxNative executable independently of the slim IPA.
5. Inspect the exact slim IPA shell (bundle ID, executable, architecture, entitlements, provisioning and signing compatibility), then build a separate slim-IPA-only packaging workflow. Do not add ROMFS or game data.
6. Install and test on the iPhone 15 A16; require actual nonzero BOTW donor allocation telemetry, not merely a connected status.

The slim IPA artifact found in Actions is evidence that a shell artifact exists, but it is not proof that it is the exact Drive file supplied by the user or that it can be safely re-signed with the available credentials. No IPA has been modified and no Donor-enabled BOTW build has been produced by this audit.


### Complete Actions artifact inventory check (2026-12-07)

The repository's Actions artifact index was paginated through all available results (184 artifacts across the returned pages). No artifact containing the BOTW SDK module was found; the only matching executable artifact is the previously recorded BOTW-ExeFS-main-v1114112. The SDK build ID remains known from the game profile, but its binary is not yet available in the repository's retained artifacts.

The compatibility report artifact from run 47524442739 was downloaded and inspected. It explicitly reports NOT CONNECTED and confirms that the existing UE-only donor adapter cannot be treated as a BOTW adapter. This independently matches the source audit above.

No source allocator hook or IPA change was made during this pass. The next required input is the exact SDK module from the matching BOTW 1.9.0 ExeFS (build ID 574284b40c06cf1821a44857939083be), or matching SDK symbols/source. The safest way to obtain it is a dedicated extraction workflow on this donor-integration branch that uploads only the SDK module as an audit artifact; it must not alter the protected no-bc branch or add game data to the slim IPA.


## Matching SDK 20.5.22 static audit (2026-12-07)

The SDK module was recovered from the successful dedicated audit workflow and analyzed read-only.

- Artifact: `BOTW-ExeFS-sdk-v1114112`
- Artifact ID: `16052028508` (from run `47793727530`)
- Archive contains one `sdk` NSO (6,204,231 bytes); no ROMFS or game data.
- NSO magic: `NSO0`
- Embedded Build ID: `574284b40c06cf1821a44857939083bee5716820000000000000000000000000`
- Profile Build ID prefix: `574284b40c06cf1821a44857939083be`
- Result: exact 16-byte Build ID match.
- SHA-256 of extracted SDK NSO: `1d187f29784cd0af46e9e123fc2a62c77b3b07c5a39c8633d90d6c80de64e4ad`

### SDK dynamic symbol resolution

The SDK's MOD0/dynamic metadata was resolved and its ELF64 dynamic symbol table parsed from the decompressed segments. Unlike the main executable, the SDK contains defined implementations for the relevant allocator APIs (dynamic symbols have section index 2 and nonzero values).

| SDK symbol | VA | Size |
|---|---:|---:|
| `nn::mem::StandardAllocator::Initialize(void*, size, bool)` | `0x1375e4` | `0xc8` |
| `nn::mem::StandardAllocator::Allocate(size)` | `0x13782c` | `0x8` |
| `nn::mem::StandardAllocator::Allocate(size, alignment)` | `0x137700` | `0x12c` |
| `nn::mem::StandardAllocator::Free(void*)` | `0x137834` | `0x84` |
| `nn::mem::StandardAllocator::Reallocate(void*, size)` | `0x1378b8` | `0x1b4` |
| `nn::mem::StandardAllocator::Finalize()` | `0x1376bc` | `0x44` |
| `nn::os::AllocateMemoryBlock(out, size)` | `0x143f60` | `0x20` |
| `nn::os::FreeMemoryBlock(address, size)` | `0x143f80` | `0x40` |
| `nn::os::SetMemoryHeapSize(size)` | `0x143f20` | `0x14` |

This resolves the prior blocker of not having SDK implementation code. It does not yet prove that a donor mapping can satisfy the SDK's memory-block allocator contract.

### What the SDK disassembly establishes

- `StandardAllocator::Initialize(void*, size, bool)` initializes its internal heap state from the caller-supplied backing pointer and size. The SDK implementation creates its internal heap/management structures over that supplied range; it does not independently request a replacement backing region in this function.
- `StandardAllocator::Allocate(size, alignment)` delegates into the allocator's internal management/heap routines. The one-argument Allocate overload forwards with a 16-byte alignment.
- `StandardAllocator::Free(void*)` and `Reallocate(void*, size)` are implemented in the SDK. Reallocate aligns the requested size to 16 bytes and has distinct paths for null input, zero size, existing allocations and allocation failure; a failed attempt returns null rather than providing a caller-visible guarantee that a new donor region was allocated.
- `AllocateMemoryBlock` and `FreeMemoryBlock` are thin wrappers around the SDK's process-global memory-block manager object. The free wrapper checks that the supplied address/range lies within the manager's currently registered base/size before forwarding to its release routine.
- `SetMemoryHeapSize` is likewise a wrapper through the SDK global memory manager. These functions are not generic C malloc hooks.

### Revised interpretation of BOTW's 32 MiB StandardAllocator

The main NSO's setup path passes a 32 MiB result from `nn::os::AllocateMemoryBlock` into `StandardAllocator::Initialize`. The matching SDK now confirms that StandardAllocator uses that supplied pointer as its allocator arena and that the block manager owns/range-checks memory-block addresses.

This still does **not** prove the 32 MiB region is external to BOTW's guest address-space mapping. The manager is a process-global SDK memory manager, and the exact provenance/physical backing of its returned range depends on the initialized memory resource and Switch memory model. Therefore, it is not safe to replace this block with a Donor pointer merely because the API name says “memory block.”

### Next required investigation

1. Trace the SDK memory-block manager's global object initialization and identify the exact backing resource and allocation policy used by BOTW.
2. Trace all callers of the main-image StandardAllocator wrappers and classify the data structures, including their consumers and pointer escape paths.
3. Prove whether candidate pointers are ever passed to guest-address-space APIs, GPU/NVN/Metal resources, audio, file I/O, or system services.
4. Determine whether an adapter can own a complete allocation family, including allocate/reallocate/free and shutdown, without mixing donor and native pointers.
5. Until these are proven, keep BOTW donor allocation disabled and preserve the original allocator.

The SDK artifact is now available for continued static analysis. No production source, allocator hook, IPA, ROMFS, or game data was modified in this pass.


### Follow-up: SDK memory-block manager provenance (2026-12-07)

The SDK dynamic symbol table also exposes the internal memory manager implementation:

- `nn::os::detail::MemoryHeapManager::SetHeapSize(size)`: VA `0x1452b0`, size `0x220`.
- `nn::os::detail::MemoryHeapManager::AllocateFromHeap(out, size)`: VA `0x1454d0`, size `0x138`.
- `nn::os::detail::MemoryHeapManager::ReleaseToHeap(address, size)`: VA `0x145610`, size `0x1b0`.
- `nn::os::detail::MemoryHeapManagerImplByHorizon::SetHeapSize(out, size)`: VA `0x148ff4`, size `0x68`.

The public `nn::os::AllocateMemoryBlock` wrapper at `0x143f60` dispatches through the process-global memory manager object (the object pointer is loaded from the SDK global state, then the method slot at offset `0x3f0` is invoked). The corresponding `FreeMemoryBlock` wrapper checks that the requested range lies within the manager's registered base/size before dispatching the release method.

The internal `MemoryHeapManager::AllocateFromHeap` implementation at `0x1454d0` manipulates the manager's free-memory-node list: it searches a free node large enough for the request, splits the node when needed, updates the free-list links and allocated-size accounting, and returns the selected address. `ReleaseToHeap` performs the corresponding free-list/coalescing work. This is a manager-owned heap allocation path, not evidence of a cross-process shared-memory allocation or a Donor mapping.

The SDK also exposes `MemoryHeapManager::SetHeapSize`, and the main NSO setup path explicitly invokes the public `SetMemoryHeapSize` wrapper before requesting its 32 MiB block. Taken together, the strongest supported interpretation is that BOTW's 32 MiB StandardAllocator backing block is carved from the process's SDK-managed heap range established through `SetMemoryHeapSize`; it is not an independently shareable memory block merely because the API is named `AllocateMemoryBlock`.

### Updated decision

This closes the “where does the 32 MiB block come from?” audit gate at the SDK allocator level: it comes from the process-global MemoryHeapManager free list. It therefore remains inside the game's own managed memory range and is **not a valid target for direct Donor pointer substitution**. Do not redirect this StandardAllocator's arena or its returned pointers to the ZN Donor pool.

The next useful target is not the SDK's global memory-block allocator. It is a separately proven engine-owned allocation family whose consumers accept an external pointer and whose lifetime is fully isolated from the guest heap. Continue classifying main-image callers and pointer escapes; no production hook is enabled.


### Clarification: possible Donor arena adapter versus unsafe pointer redirection

The SDK manager audit rejects treating the 32 MiB `AllocateMemoryBlock` result as already-shared or external memory. It does **not** rule out a different design: the Donor bridge may provide a mapped region inside the BOTW guest process, and that region could potentially be supplied as the backing arena to `StandardAllocator::Initialize`.

That would be an **arena substitution at initialization**, not replacing individual allocation return values and not returning host-process pointers to BOTW. It remains only a candidate until all conditions below are proven:

- The Donor region is mapped into the same LiveProcess address space in which BOTW executes, with stable address and read/write permissions for the entire arena lifetime.
- The StandardAllocator's full consumer set treats returned pointers as ordinary CPU pointers and does not require membership in the SDK MemoryHeapManager range.
- No returned object is passed to NVN/graphics, audio memory-pool attachment, DMA, or other APIs that require SDK-owned or specially aligned memory.
- The allocator's reallocate/free/finalize paths remain entirely inside that arena, and the original 32 MiB memory block is not also released or reused.
- The Donor session cannot disconnect or unmap the arena while any BOTW allocation remains live; shutdown and pressure behavior must fail closed.
- The donor pool can provide the complete required arena size plus management overhead. The current host/guest integration's 16 MiB initial pool is smaller than BOTW's observed 32 MiB arena and cannot satisfy this request as configured.

The main NSO's retained diagnostic strings include heap types `NinStandardAllocatorHeap`, `ExpHeap`, `FrameHeap` and `DualFrameHeap`, and BOTW registers separate graphics allocator callbacks. These names identify additional allocator families but do not by themselves establish their consumers or pointer-safety contracts.

**Current implementation choice:** do not patch any allocator yet. Continue with call-site/consumer classification for the StandardAllocator arena, then assess whether a full-arena Donor mapping can be safely wired at the initialization site. This is a more precise candidate than per-allocation pointer substitution, but it is not yet approved for production.
