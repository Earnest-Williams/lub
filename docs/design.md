# Lub design

**Status: design direction, agreed 4 December 2026. Nothing is implemented
yet.** Lub started as the self-hosting language for
[Eidolon](https://github.com/Earnest-Williams/eidolon). The language and its
toolchain live here; Eidolon's integration contract (build authority, the
sealed-artifact handoff, trial and promotion) stays in Eidolon's own
`docs/lub-design.md`.

## Goal

Lub (Lua, Lub) is a superset of Lua and Luau with a typed systems tier and
compile-time staging, and a compiler small enough to understand. Lua code
works. Luau code works. Lub code can go all the way down: a runtime, a
compiler, eventually an operating system kernel. Lub is meant to be
*sufficient* to build the systems it targets, never the only way to build
them.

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
  collected, memory safe.
- The **systems tier** takes its central idea from Terra. It has static
  types whose annotations change meaning (unlike Luau, where types are
  erased): sized integers, floats, fixed-layout structs, pointers and
  memory views, explicit allocation and no garbage collection. Privileged
  instructions are intrinsics. Systems-tier code is compiled to machine
  code ahead of time.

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

One front end, with outputs added as they are justified:

1. **Systems tier to machine code** for x86-64, emitting ELF (and PE/COFF
   where a platform needs it, such as a UEFI image), with its own assembler and linker. Each
   function's declarations are resolved and its staging expanded before
   it is emitted, which allows forward references, recursive types, layout
   checks and readable errors from generated code. The emitter stays small
   and direct; there is no "one pass" constraint.
2. **Ordinary tier to bytecode** for the VM.
3. **Later and off the critical path:** a JIT, then cached native code. See
   [deferred work](#deferred-work).

The compiler's logic is written in ordinary Luau. At first it runs on the
C++ Luau (upstream Luau). It is closed into a native executable by
compiling it to bytecode and packaging that bytecode with a VM built from
the systems tier. Running the compiler itself as native machine code is a
separate, later goal.

## Determinism

Reproducible builds are required from the first milestone.

- Inputs are pinned and declared: sources, the seed, and any tools used
  for assembly, linking and image construction.
- Output order never depends on memory addresses. Iterating tables keyed
  by tables or functions, whose order follows addresses, must not decide
  what is emitted.
- Compile-time code is deterministic as described under staging.

## Bootstrap

The claim for each stage names what actually runs and which tools and
prebuilt inputs it may use. "No C compiler or prebuilt C objects were used
to produce this executable" can be tested. "No C anywhere" cannot, while
the seed runs on C++ Luau.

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
2. **Eidolon platform:** the same program built for Eidolon's native ABI.
   Running it through Eidolon's `run` is an Eidolon acceptance test.
3. **Bootstrap VM and fixed point:** the smallest VM that runs the
   compiler's own workload, built from the systems tier, carries the
   compiler's bytecode and rebuilds the compiler to identical bytes.
   Diverse double-compiling is checked separately.
4. **Conformance:** Lua 5.1 and Luau suites pass on the Lub VM.

## The systems tier and kernels

The systems tier must not rule out what a kernel needs: fixed layouts,
physical memory access, interrupt entry, page tables, privileged
instructions and per-CPU state. Its first versions only have to serve the
milestones above.

## Risks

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
- **A full replacement for upstream Luau's runtime.** The bootstrap VM only
  has to run the compiler's own workload. Replacing upstream Luau for a
  platform's programs needs the Lub VM to match upstream semantics and that
  platform's embedding (on Eidolon: its package loader, health checks,
  budget hooks, libraries and native ABI).
- **A JIT.** Dynamic code needs guards, interpreter fallback and
  coordination with the garbage collector, beyond reusing the emitter.
  Code is installed read-and-execute by the platform, so no page is ever
  writable and executable at once. On Eidolon that is the kernel, under an
  explicit sandbox relaxation.
- **Cached native code,** once validation, relocation and invalidation are
  defined.

Interpreter-only operation, with no run-time code generation, remains a
supported configuration.
