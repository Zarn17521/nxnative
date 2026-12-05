# ZN Donor: guest allocator boundary

## Breath of the Wild (01007EF00011E000)

BOTW uses Nintendo EPD's sead/agl/gsys/ksys stack and Horizon's guest-memory
services, not Unreal Engine's FMalloc interface. Its profile declares a
4 GiB guest address-space reservation, a 256 MiB alias region, and a
256 MiB stack region. The host reserves and partitions that address space in
`hle_svc.c`; the game then opens the heap with `SetHeapSize` and maps
physical memory through the alias services.

Those guest pointers are real host virtual addresses inside NxNative's
reserved guest range. Guest SVC validation, heap bounds, alias page tracking,
and direct game loads/stores all depend on those addresses remaining valid.
A Donor region obtained through the Host App Group is a separate mapping and
cannot be returned as a guest heap pointer without changing that address-space
contract.

## Safe boundary

- Keep `g_heap`, `g_alias`, their reservations, and their SVC mapping logic
  unchanged.
- Keep `DM_ZN_DONOR_ALLOC_GUEST_HEAP` rejected by the Donor policy, even when
  size/alignment/lifetime otherwise look eligible.
- The existing Unreal allocator adapter may use Donor only for its explicitly
  classified UE general-heap allocations with matching explicit-free lifetime.
  This does not make BOTW eligible: BOTW does not use that UE allocator hook.
- For BOTW, Donor can be used only by a separately identified host-side
  allocation whose pointer is not exposed to guest code and whose ownership,
  lifetime, and cleanup are explicit. No such BOTW allocation is enabled by
  this document.

## Verification required before enabling another allocation class

1. Prove the allocation's caller and all pointer consumers are host-side.
2. Prove its free/realloc path and shutdown behavior.
3. Prove the pointer never enters guest registers, guest memory, SVC ranges,
   GPU resource descriptors, or guest-visible structures.
4. Add a typed policy class and tests; unknown classes must continue to fall
   back to the standard allocator.
5. Measure donor bytes and process footprint on device before claiming a
   memory benefit.

This is an intentional safety boundary, not a claim that BOTW currently
receives Donor allocations.
