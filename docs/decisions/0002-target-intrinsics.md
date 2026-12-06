# Target intrinsics for AVX2

Agreed by Earnest on 6 December 2026, for step J7 of the
[convergence plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-convergence.md):
Eidolon's XOR component, built in scalar and AVX2 variants.

The systems tier expresses AVX2 through typed, target-specific
intrinsics. The first set is exactly what the XOR component needs: an
unaligned 32-byte load, a 256-bit XOR and an unaligned 32-byte store.
This adds no public vector ABI, no inline assembly and no portable vector
types. It follows decisions already made: privileged instructions are
intrinsics (design.md), hardware selection is a build input (design.md),
SIMD vector types are deferred (systems-types.md) and vector argument
passing is outside M1 (abi-x86-64.md).

## Rules

1. **Opaque, local-only vector type.** The intrinsics use one type,
   `x86_64.avx2.v256`. A value of it may be a local variable or an
   intermediate result only. It may not be a parameter, a return value,
   a static, a struct or array element, or the target of a pointer or
   view. No vector value crosses a function boundary, so there is no
   vector calling convention to define.
2. **Target-specific names.** The intrinsics live under the target's
   namespace: `x86_64.avx2.loadu`, `x86_64.avx2.xor` and
   `x86_64.avx2.storeu`. They take no portable names, so a later portable
   vector design is not constrained by them.
3. **No vector value is live across a call.** A program in which one is
   live is rejected at compile time. Every YMM register is caller-saved
   under System V, so the back end never spills a vector and needs no
   32-byte stack slots. It allocates YMM registers only within code that
   contains no calls, and it emits the VEX encodings of `vmovdqu` and
   `vpxor`. It emits `vzeroupper` before every call and return in a
   function that used a YMM register. That is for speed, not correctness.
4. **Loads and stores are bounds-checked.** `loadu(view, i)` reads 32
   bytes starting at index `i` of a `[]const u8` or `[]u8` view, and
   `storeu(view, i, v)` writes 32 bytes to a `[]u8` view. Each traps,
   like any out-of-bounds index, unless all 32 bytes lie within the
   view. No alignment is required. Any form taking a raw pointer is
   allowed only inside `unsafe`, and is not part of this first set.
   Loads complete before the store that follows them, so a destination
   equal to either input (both cases are in the XOR reference vectors)
   gives the right result.
5. **The build's hardware profile gates them at compile time.** The
   intrinsics are accepted only when the build's declared hardware
   profile includes AVX2. Otherwise the program is rejected at compile
   time, naming the intrinsic and the missing feature. A wrong-CPU build
   therefore fails when it is built, not when it traps during a trial.
   The cache key already includes the feature set. In J7 the build job
   compiles the variant for the CPU Eidolon observed, so there is no
   run-time CPUID dispatch and no per-function feature attribute.

## Deferred

- **Per-function feature attributes and run-time dispatch**, for one
  binary that carries both variants and picks one. Add them only when a
  workload needs it.
- **Inline assembly.** It would bring register and clobber rules into the
  language, and the bounds and effect checks could not see inside it.
- **Portable vector operations.** They belong with the arrays work:
  staging fuses array expressions (P3), the hardware profile decides
  whether a fused loop uses AVX2, and the optimizing back end (P9) can
  lower those loops to these same intrinsics.
- **Other intrinsics** (more AVX2 operations, AVX-512, AArch64 NEON).
  Each set is added when a component needs it, under these rules.

## Tests

- The scalar and AVX2 builds of the XOR component pass the plan's
  reference vectors, including the unaligned and aliasing cases and the
  canaries, on Linux and through Eidolon's controller.
- A load or store whose 32 bytes do not all lie within its view traps,
  at every offset from 1 to 31 bytes past the end.
- A program that uses an intrinsic with a profile lacking AVX2, passes or
  returns a `v256`, stores one, or keeps one live across a call is
  rejected at compile time with a named diagnostic.
- An independent disassembler finds `vzeroupper` before every call and
  return in a function that used a YMM register, and finds no AVX
  instruction in a build whose profile lacks AVX2.
