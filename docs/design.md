# Lub design

**Version 0.2, 23 December 2026.** Design direction agreed on
4 December 2026; the [version history](#version-history) lists every
change since. This document fixes the direction. The exact rules are in
the [specifications](../README.md#design-and-specification), and recorded
choices are in [`decisions/`](decisions/).

**Where it stands.** Milestones 1 and 2 are met: the assembly seed `lub0`
builds the native compiler `lub1`, which rebuilds itself byte for byte and
compiles the M1 systems tier ([bootstrap](../bootstrap/README.md),
[M1 note](j6-m1.md), [P2 back end](p2-native.md)). Milestone 3's gates run
in Eidolon (steps J7 and J8 of the
[convergence plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-convergence.md)).
The VM, staging, the shell and milestone 4 do not exist yet.

Lub started as the self-hosting language for
[Eidolon](https://github.com/Earnest-Williams/eidolon). The language and its
toolchain live here; Eidolon's integration contract (build authority, the
sealed-artifact handoff, trial and promotion) stays in
[Eidolon's integration contract](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-design.md).

## Goal

Lub (Lua, Lub) is a superset of Lua and Luau with a typed systems tier and
compile-time staging, and a compiler small enough to understand. Lub
targets Lua and Luau source compatibility for the supported dialects.
The systems tier can implement the compiler, the VM and eventually an
operating system kernel.

The native bootstrap starts from a small assembly or machine-code seed.
It builds Lub from Lub source, with no C or C++ compiler, runtime or
prebuilt object required by the toolchain. Ultimately Eidolon can use
that toolchain to build, try and recover from a successor image. Lub is
meant to be *sufficient* to build Eidolon. Clang remains a supported build
path.

## Platforms

Lub keeps platform specifics out of the language. A platform supplies the
executable format details, the system-call ABI and the library profile.

1. **Linux x86-64** first, for development and for running the Lua and
   Luau conformance suites on an ordinary host.
2. **Eidolon x86-64** second: the same back end with Eidolon's native ABI
   and executable layout. Eidolon consumes Lub as a pinned revision and
   hash, declared as a build input.

Hardware selection (instruction-set variants such as AVX2) is a build
input, not part of the language.

## The language

Lub (Lua, Lub) is a superset of Lua and of Luau. Lua code works. Luau code
works. Lub adds a typed systems tier and compile-time staging.

**Dialects by chunk.** A chunk's dialect is fixed by its file extension or
a header line: `.lub` is Lub, `.luau` is Luau, and `.lua` is Lua at a
version named by header or build setting. The version is named from the
start, so adding Lua 5.4 later never changes what an existing file means.

**Values across dialects.** Objects (tables, functions, coroutines and
strings) are shared by reference, keeping their identity. Lua 5.4 already
normalises a float key with an integral value to the integer key, so
shared tables behave identically in every dialect for every integer whose
magnitude is at most 2^53: within that range, numeric keys are the same
key in every dialect. That makes key identity shared; it does not make
table operations or iteration order identical across dialects. 2^53 is a
conservative limit on implicit conversion (some larger integers are
exactly representable, but none is converted implicitly). When Luau code
would observe an integer beyond it, as an argument, a return value, a key
from `pairs`, or an arithmetic operand, it raises an error instead of
rounding. Lossy conversion is available only through explicit functions.

**Compatibility is three separate promises.**

- *Source semantics:* promised for the supported dialect versions.
- *Libraries:* a capability-scoped profile. `io` and `os` are backed by
  grants; `debug` is limited; nothing grants ambient authority.
- *Embedding API:* the C `lua_*` API is not an initial goal. Lub programs
  run on a platform layer (below), not inside a C host.

**Lua versions.** Lua 5.1 and Luau come first. Lua 5.4 (integers, bitwise
operators, `goto`, `<const>` and `<close>`) is an eventual target and must
justify itself when scheduled. The parts that are expensive to add later
are designed in from the start: an integer subtype in the value
representation, `goto` and labels in the compiler's block structure, and
to-be-closed variables on every scope exit (`return`, `break`, `goto`,
errors) and on coroutine close.

**Two tiers.**

- The **ordinary tier** is Lua and Luau as written today: dynamic, garbage
  collected and memory safe within the VM. Native calls cross the FFI
  boundary described below.
- The **systems tier** takes its central idea from Terra. It has static
  types whose annotations change meaning (unlike Luau, where types are
  erased): sized integers, floats, fixed-layout structs, pointers and
  memory views, explicit allocation and no garbage collection. Privileged
  instructions are intrinsics. Systems-tier code is compiled to machine
  code ahead of time.

**Native interop.** A LuaJIT-style FFI lets ordinary code call declared
native functions and access native data with declared layouts. Lub
declarations describe the function signature, layout and calling
convention. This can include the platform's C ABI without C source,
headers or a C compiler in the Lub build. The FFI is distinct from the
C `lua_*` embedding API. The platform controls which native calls and
memory regions are available to a program. On Eidolon, those bindings
must respect the sandbox's grants.

**Staging.** Ordinary code runs at compile time and generates or
specialises systems-tier code: quotes, escapes and macros are ordinary
functions, as in Terra. This replaces templates and a preprocessor.
Compile-time code is part of the build toolchain, so it has declared
inputs, no clock, entropy or undeclared file access, and a time and memory
budget.

**Hardware selection is a build input,** not part of the language. A
profile chooses instruction sets and variants; the same source serves
every profile, and a later back end serves the same build and trial
process.

## The compiler

One front end supports two compilation paths.

1. **Systems tier to native code ahead of time.** Take TinyCC as a model
   for a small, fast compiler. For the first milestone, emit x86-64
   machine code directly into a minimal Linux ELF. The compiler can also
   emit assembly for a declared assembler. Both routes go from Lub to
   machine code without generating C or C++. Add object formats, general
   assembly and linking support as targets need them, including PE/COFF
   for a UEFI image. As the compiler grows, resolve declarations and
   expand staging before emitting each function so it can check layouts,
   handle forward references and report errors in generated code.
2. **Ordinary tier to bytecode.** Compile Lua, Luau and ordinary Lub to
   bytecode interpreted by a VM written in systems-tier Lub. A LuaJIT-style
   JIT can later compile hot ordinary-tier code to machine code. See
   [deferred work](#deferred-work).

The first self-hosting compiler is written in a small subset of the
systems tier and runs as native machine code. It can build the VM once
the systems path supports the VM's workload.

## Determinism

Reproducible builds are required from the first milestone.

- Inputs are pinned and declared: sources, the seed, and any tools used
  for assembly, linking and image construction.
- Output order never depends on memory addresses. Iterating tables keyed
  by tables or functions, whose order follows addresses, must not decide
  what is emitted.
- Compile-time code is deterministic as described under staging.

## Bootstrap

1. **Start with a small x86-64 seed.** Supply machine code directly or
   assemble the seed from x86-64 assembly with a declared tool. Record the
   seed's source or byte listing, its digest, how it was produced and the
   host ABI it expects. The seed only needs to compile the systems subset
   used to write the first Lub compiler.
2. **Build the first compiler from Lub source.** Run it to rebuild the
   same source, then use that build to rebuild it again. Compare the last
   two compiler binaries byte for byte. This establishes the fixed point
   before the ordinary-tier VM exists.
3. **Build the remaining toolchain in Lub.** Add the ordinary-tier
   compiler and build its VM using the systems path.

Record every tool and prebuilt input used, including anything needed to
turn the seed source into executable bytes. The native bootstrap and
build path uses no C or C++ tools, runtimes or prebuilt C/C++ objects. The host OS is a declared
prerequisite. An assembler implemented in C can support development on a
separate path. An upstream Luau prototype or reference implementation can also
support development independently of the native bootstrap.

- **Fixed point (repeatability):** the Lub-built toolchain rebuilds itself
  and the result is byte-identical.
- **Diverse double-compiling (correspondence):** a separately produced seed
  rebuilds the same source to the same bytes. Each claim names the two
  compilation stages (the seed compiling the compiler's source, then that
  result compiling the same source again), the exact binary compared, and
  how independent the second seed is. Nothing is claimed before those are
  specified.

Lub building Lub reproducibly is the requirement. What Lub builds does not
have to match what another compiler builds from equivalent sources.

## Milestones

Each is useful on its own.

1. **Systems-tier compiler, Linux:** a small systems-tier program, with a
   fixed-layout struct and a checked result, compiled to a Linux ELF from
   recorded inputs; two builds are byte-identical.
2. **Native compiler fixed point:** build the systems-tier compiler from
   the x86-64 seed and rebuild it to identical bytes. Record the seed,
   host and toolchain inputs for each stage. Diverse double-compiling is
   checked separately.
3. **Eidolon platform:** build the same smoke-test program for Eidolon's
   native ABI and run it through `run`. Then use the toolchain inside
   Eidolon to build a scalar or AVX2 component from declared inputs. The
   controller checks the sealed output independently before promoting it
   and keeps the confirmed component when a trial fails.
4. **Ordinary-tier VM and conformance:** build the VM with the systems
   compiler, run ordinary-tier bytecode, and exercise a declared native
   call through the FFI. Check Lua 5.1 and Luau compatibility with their
   conformance suites under the supported library profile.

## The systems tier and kernels

The systems tier must not rule out what a kernel needs: fixed layouts,
physical memory access, interrupt entry, page tables, privileged
instructions and per-CPU state. Its first versions only have to serve the
milestones above.

## Risks

- **Bootstrap scope.** The seed's subset has to be expressive enough to
  write a compiler. Keep it small enough to review and extend it against
  the compiler's actual needs.
- **Divergence from Luau.** The systems tier has its own semantics and
  type rules. Upstream Luau's type checker (about 100,000 lines of C++) is
  not part of the compiler.
- **Size.** Rough estimates, not commitments: compiler 15–25k lines, front
  end and bytecode compiler 10–15k, VM 20–30k. Luau's own native code
  generator is about 48k lines of C++.

## Deferred work

Each needs its own justification when scheduled, and none is needed for
the acceptance tests above.

- **Full Lua compatibility,** including Lua 5.4.
- **A full replacement for upstream Luau's runtime on Eidolon.** Running
  the language suites is one step. Replacing upstream Luau also requires
  compatibility with Eidolon's package loader, health checks, budget
  hooks, libraries and native ABI.
- **A JIT.** Dynamic code needs guards, interpreter fallback and
  coordination with the garbage collector, beyond reusing the emitter.
  Code is installed read-and-execute by the platform, so no page is ever
  writable and executable at once. On Eidolon that is the kernel, under an
  explicit sandbox relaxation.
- **Cached native code,** once validation, relocation and invalidation are
  defined.

Interpreter-only operation, with no run-time code generation, remains a
supported configuration.

## Version history

The version changes when this document's direction or a decision in it
changes (minor), or when only its status or wording is corrected (patch).
The specifications carry their own status lines.

| Version | Date | Change |
| --- | --- | --- |
| 0.1 | 4 December 2026 | Direction agreed: two tiers, the native bootstrap with no C or C++ tools, the four milestones. |
| 0.1.1 | 7 December 2026 | Status text corrected after the seed and `lub1` existed. |
| 0.2 | 23 December 2026 | Versioned. Status brought up to date: milestones 1 and 2 met, milestone 3 gates in Eidolon. Points to the specification index and the decisions recorded since (0001 values, 0002 target intrinsics, 0003 polls count down, 0004 IR and library profile). No change of direction. |
