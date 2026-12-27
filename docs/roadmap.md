# Lub technical roadmap

**Status: proposed roadmap, 5 December 2026.** This roadmap extends
[design.md](design.md). Phases name their dependencies and have a testable
exit; phase numbers are not a calendar. A prototype is not a milestone
pass. See the [native bootstrap](#p2-systems-tier-to-machine-code-linux-m1)
and [front-end](#p1-front-end) sections for the separate development paths.

Lub is meant to be able to run in every execution mode: interpreted, as a
REPL, compiled ahead of time, JIT-compiled, tiered, transpiled and
profile-guided. It is also meant to be Eidolon's shell language. None of those
modes is required on its own. Together, though, they constrain the earliest
designs, because a few decisions are cheap to make on day one and very
expensive to change later. [Part 1](#part-1-decisions-to-make-before-code)
lists those decisions, [Part 2](#part-2-phases) is the phased plan, and
[Part 3](#part-3-features-not-yet-planned) collects the features that the
design doc does not yet cover but that these modes and the shell will need.

## Architecture at a glance

```
 .lua / .luau / .lub source
        │  lexer + error-recovering parser  →  lossless syntax tree (spans, trivia)
        ▼
 resolved, checked tree ──(staging: compile-time Lub runs here)──┐
        │                                                        │
        ├── ordinary tier ──► bytecode ──► interpreter (always available)
        │                        │            │ type feedback, counters
        │                        │            ▼
        │                        └──────► Lub IR (+ guards, deopt states)
        │                                     │
        └── systems tier ──────────────► Lub IR (statically typed, no guards)
                                              │
                    ┌─────────────────────────┼─────────────────────────┐
                    ▼                         ▼                         ▼
             fast back end            optimizing back end         IR interpreter
        (debug builds, REPL,       (release AOT, PGO, top-tier    (staging, constant
          baseline JIT)                JIT, cached code)          evaluation, REPL
                    │                         │                    before the JIT)
                    └────────► assembler ─► object writer ─► linker / code installer
                                  (ELF, PE/COFF, Eidolon native; JIT pages via platform)
```

Every execution mode is a path through this one picture:

| Mode | Path |
| --- | --- |
| Interpretation | bytecode → interpreter |
| REPL | incremental front end → bytecode (ordinary tier); IR interpreter, later the fast back end (systems tier) |
| AOT | systems tier → optimizing back end; ordinary tier optionally → guarded native code with interpreter fallback |
| JIT | bytecode + feedback → IR → fast back end (baseline), then optimizing back end (top tier) |
| Tiered / hybrid | interpreter → baseline → optimized, with on-stack replacement and deoptimization; AOT systems code calls into all of them |
| Transpilation | checked tree → Lua/Luau source (ordinary tier, staging expanded) |
| PGO | counters and feedback → a profile file → a declared input to the optimizing back end |

Two pipelines share one IR. The **fast** pipeline is the tinycc-style one:
lower directly, use a linear-scan allocator, do no global optimization, and
aim for compile time that is negligible beside parsing. It serves debug
builds, the REPL and the baseline JIT. The **optimizing** pipeline runs SSA
passes and serves release AOT, PGO and the top JIT tier.

**Testing has two kinds of oracle.** The interpreters are *differential*
oracles: every compiled path is compared with them. They cannot be the only
oracle, because both interpreters and every compiled path share the front
end, so a front-end miscompilation makes them all agree on a wrong answer.
Lub therefore also keeps *independent* expected results:
- upstream dialect suites (Lua 5.1, Luau, and later Lua 5.4) with their own
  expected output;
- hand-checked systems-tier programs whose results are written down, not
  produced by Lub;
- ABI fixtures that call to and from code built by an independent C
  compiler, to check calling conventions, struct layout and unwinding;
- golden encodings for the assembler, checked against an external
  disassembler.

## Part 1: decisions to make before code

Each of these is cheap now and expensive to retrofit. Each should be
recorded as a short decision note in `docs/decisions/` before the phase that
first depends on it.

1. **Value representation for the ordinary tier.** It must hold a true
   64-bit integer subtype (needed for Lua 5.4, and for the shell's exact
   object IDs and offsets) as well as doubles. NaN-boxing cannot hold a full
   int64 without boxing. The candidates are a 16-byte tagged value (as in
   Lua), or pointer tagging with boxed large integers. This choice
   determines the interpreter, the GC, the JIT's guards and the table
   layout. *Recommendation:* a 16-byte tagged value first, because it is
   simple, matches Lua and keeps integers exact, and measure before
   considering anything denser.

   *What the runtime can represent* is kept separate from *what each
   dialect may observe*. The runtime holds exact 64-bit integers. Lub code
   observes them, so the shell can handle a 64-bit file size exactly. Luau
   code keeps Luau's documented numeric behaviour, and design.md's 2^53
   rule governs any value crossing into it. Lua 5.1 code sees doubles.
2. **Lub IR.** It is SSA with block parameters and typed values, and
   effects are explicit. The dynamic tier adds speculative *guards*, and
   records a *deoptimization state* only where it is needed: at speculative
   guards, and at those safepoints where execution may leave compiled code
   (for a debugger break or an invalidation, say). Each deoptimization
   state says:
   - where interpretation resumes (the bytecode position);
   - how to rebuild every live interpreter value, whether from a register,
     a stack slot, a constant, or an object that the optimizer removed and
     must now allocate;
   - whether the side effect at that point has already happened, so
     resuming neither repeats it nor skips it.

   None of this is mandatory. A systems function is plain IR with no
   guards and no deoptimization states, and the native bootstrap compiler
   emits such functions before any VM exists (P2). The format for these
   states is designed in P0, so that adding them later (P9) does not need
   a second IR.
3. **One polling protocol, with rules by context.** GC safepoints,
   cancellation (Ctrl-C, job control), instruction and time budgets,
   debugger breaks and JIT invalidation all need code to check in
   periodically. Use one protocol: a poll on loop back-edges and function
   entry, emitted by every code generator. The poll counts down a
   per-thread (or per-CPU) allowance and asks the platform when it reaches
   zero. It never reads a flag set from outside the thread, so a recorded
   run can be replayed exactly
   ([decision 0003](decisions/0003-polls-count-down.md)). What a poll may
   *do* depends on the context it is compiled for, and the compiler
   enforces it:
   - *Ordinary code:* any action (collect, deoptimize, raise a
     cancellation error, stop at a breakpoint).
   - *Systems code in a process:* only actions the function's attributes
     allow. A function marked `@noalloc` never collects at its polls, for
     example.
   - *Kernel code:* the platform states which actions are legal, such as
     recording a cancellation request for a later check but never
     allocating, unwinding or switching stacks.
   - *Interrupt and exception entry, and code running with interrupts
     masked:* no polls at all. The compiler rejects a call from such code
     into any function that polls.
4. **Stack maps and unwind information from every code generator.** A
   precise GC needs to know which stack slots hold GC references, and
   exceptions, debuggers, profilers and kernel backtraces all need to unwind
   the stack. Define one internal format and emit it from the first back
   end: DWARF call-frame information on Linux, and the same data in
   Eidolon's format.
5. **The boundary between the tiers.** Systems-tier code has no GC, and
   ordinary code is collected. Rules:
   - Systems code holds ordinary values only through *handles*, which are
     roots in a handle table, or by pinning them for a bounded scope.
   - Ordinary code sees systems memory only through *typed views*, which
     know their bounds and their owner and are checked on every access.
   - The GC is allowed to move objects (compaction, generations) as long as
     nothing pinned or handled moves. Deciding this now keeps a moving
     collector possible later.
6. **The error and unwinding model.** Ordinary code keeps Lua's
   `error`/`pcall`. The systems tier gets explicit results plus `defer`,
   with no implicit unwinding. When an ordinary error crosses systems frames
   it must use the unwind information (item 4) and run each systems frame's
   `defer`. Lua 5.4's to-be-closed variables use the same machinery.
   *Recommendation for the concrete form:* error unions as in Zig. A
   function's return type may carry a set of errors; `try` propagates an
   error to the caller; `errdefer` runs cleanup only when the function
   returns an error. The specification is `spec/systems-errors.md`
   ([schedule](#specifications-to-write-before-each-phase)).
7. **Function identity, revision and cache keys are three different
   things.** One hash cannot serve all three purposes.
   - *Identity* names a function across edits: its module path plus its
     qualified name (anonymous functions get their enclosing function's
     name plus an index). Breakpoints, hot reload and the REPL's
     redefinition follow identity.
   - *Revision* is a hash of the function's checked tree together with the
     revisions of everything it depends on. It changes whenever the
     function's meaning can change. PGO profiles record the revision they
     measured, so a stale profile is detected rather than misapplied.
   - A *cache key* for compiled output is the revision plus the target,
     its feature set (AVX2 or not, for example), the compiler's own
     revision, its settings, and the hash of any profile used. Bytecode,
     native-code and incremental-build caches use cache keys.

   If these are missing, each consumer invents its own, and the versions
   disagree.
8. **A lossless syntax tree with error recovery.** Keep spans, comments and
   whitespace. The REPL (incomplete input), the shell's command mode, the
   formatter, the language server and readable staging errors all need it.
   Throwing the tree away at parse time means writing a second parser later.
9. **Bytecode is an artifact, not a trusted input.** Bytecode is versioned
   and bound to the hash of its source, and is produced by Lub's own
   compiler. Eidolon already refuses to load untrusted bytecode as a
   security measure. A bytecode verifier is optional hardening, never the
   boundary.
10. **Execution modes are configurations, not dialects.** `interp`,
    `baseline`, `tiered` and `aot` change speed only, never meaning.
    Anything that would change meaning (for example, unchecked arithmetic)
    belongs in the source, as a systems-tier type or attribute.
11. **Editions.** The per-chunk dialect header (design.md) is generalised to
    an *edition*, `lub 2027` for example, so the Lub dialect can change
    incompatibly while old chunks keep their meaning. This costs almost
    nothing now. It does not oblige anyone to keep compatibility code before
    Earnest asks for it; it just makes compatibility possible.

## Specifications to write before each phase

The decisions above set direction. Each phase below also needs exact rules
that its code implements, written down first so they are not invented
during implementation. Each specification lives in `docs/spec/` and
records the recommendation below unless Earnest decides otherwise.

| Specification | Needed before | Status | Recommendation |
| --- | --- | --- | --- |
| [Systems-tier types](spec/systems-types.md) | P2 (M1) | Draft | Sized integers; overflow traps unless a wrapping operator is used; no type-based aliasing rules; System V layout with explicit `@packed` and `@align`; bounds-checked views; volatile only through MMIO accessors; bitfields later. |
| [Systems-tier errors](spec/systems-errors.md) | P2 (M1) | Draft | Error unions with `try` and `errdefer` (decision 6). |
| [x86-64 ABI](spec/abi-x86-64.md) | P2 (M1) | Draft | System V for every systems function at first, so the ABI fixtures test the only convention there is. A faster internal convention only if measurement asks for it. |
| [Compile-time staging](spec/staging.md) | P3 | Draft | Terra-style quotes and escapes. Compile-time code may use `string`, `table`, `math` and a read API limited to declared inputs. Generated code is type-checked when its function is specialised, before it is emitted. Budgets count instructions executed and bytes allocated, never wall-clock time, so whether a build fails cannot depend on the machine; Lub’s evaluator and allocator enforce them; no upstream VM is required. |
| [Lub IR](spec/ir.md) | P2 (M1 fast back end), P3 (interpreter) | Decided ([0004](decisions/0004-ir-and-library-profile.md)) | SSA with block parameters, typed values, explicit effect tokens, checks and stack-capacity checks; aggregates in memory slots; a verifier and a canonical textual form; guards and deoptimization states reserved for P9 (decision 2). |
| [Ordinary-tier bytecode](spec/bytecode.md) | P5 (M4) | Draft | Register-based, versioned and hash-bound (decision 9). |
| [Bootstrap subset](spec/bootstrap-subset.md) | P2 (M1), tightened before P2a (M2) | Draft | The systems-tier Lub subset the assembly seed accepts, the Linux ELF and ABI contract it emits, and the rules checking that the compiler’s sources fit that subset. No VM, ordinary-tier staging, or upstream Luau is required. |
| [Arrays and tables](spec/arrays.md) | P3 (systems half), P7 (ordinary half) | See specification | APL-style array and table operations, including delimited APL expressions. The array specification records the semantic decisions and what is still open. Scalar systems kernels on one-dimensional views exist ahead of staging (`systems/array.lub`). |
| [Library profile](spec/library-profile.md) | P2 (minimal systems library), P6 (M4) | Decided ([0004](decisions/0004-ir-and-library-profile.md)) | Lub defines the capability *mechanism*: handles, attenuation, and how a program receives grants. Each platform defines its *vocabulary*; Eidolon's grants are Eidolon's. A minimal systems library (memory, views, formatting) is needed earlier, by P2. |

The virtual machine and its garbage collector are inherently unsafe code,
just as upstream Luau's C++ VM is. That is contained, not avoided: a small
core inside audited `unsafe` blocks, tested by the upstream suites,
differential fuzzing and the independent oracles.

## Part 2: phases

Each phase names its dependencies, its deliverables and its exit test.
The design doc's milestones are marked **[M1]** to **[M4]**.

### P0: infrastructure

*Depends on:* nothing.

- Repository layout: `front/`, `ir/`, `back/x64/`, `obj/`, `vm/`, `rt/`,
  `platform/{linux,eidolon}/`, `tests/`, `tools/`, `docs/decisions/`.
- Pin the original x86-64 seed, its auditable source, and the inputs
  needed to obtain its executable bytes. Record the Linux host and
  expected digests. The native bootstrap must work without C/C++ tools,
  runtimes, prebuilt C/C++ objects or upstream Luau.
- Pin development and oracle tools separately: upstream Lua 5.1 and Luau
  for compatibility, an independent C compiler for ABI fixtures, and
  binutils for disassembly or assembling the development seed. They are
  not dependencies of the native bootstrap or of a Lub-only image.
- A test runner with golden tests, expected-failure markers and a
  determinism check: build twice in different directories, in different
  environments and with different `ASLR` layouts, then compare the bytes.
- CI on Linux x86-64.
- The independent-oracle harness: upstream dialect suites with their own
  expected output, a directory of hand-checked systems programs with
  written-down results, and ABI fixtures built by an independent C
  compiler.
- Decision notes for Part 1, items 1–11, including the format of
  deoptimization states (decision 2) even though nothing emits them yet.

*Exit:* CI runs a trivial golden test and the determinism check passes.

### P1: front end

*Depends on:* P0, decisions 7, 8 and 11.

- A lexer and an error-recovering parser for Lua 5.1, Luau and Lub, selected
  by chunk. The output is a lossless syntax tree.
- Name resolution, constant folding and scope analysis (including what
  later supports `goto`, labels and to-be-closed variables).
  - The P1 lexical resolver identifies locals, upvalues and globals.
    In resolved mode it reports `type_function_outer_local` for a
    type function referencing a runtime local outside its own boundary,
    including through a nested ordinary function. An inner local that
    shadows the name, and an unbound global, remain legal.
- Luau type annotations are parsed and then erased in the ordinary tier.
  Systems-tier types are checked: sized integers, floats, structs, pointers,
  views, function types, layout and alignment rules.
- Diagnostics: stable error codes, spans, notes and fix suggestions.
- Function and module identities and revision hashes (decision 7).

A separately hosted prototype under `front/` can explore spans, trivia and
lexing in Luau. Use it for development and differential checks, not as the
bootstrap compiler or a build dependency. P2 needs only the independent
systems-tier subset front end; it does not wait for broad Lua/Luau parsing.
The production front end is written in Lub. Its eventual shared front end
and IR do not require the minimal assembly seed to implement that whole
architecture.

*Exit:* the front end parses the Lua 5.1 and Luau test suites without
errors, re-prints them byte-for-byte, and recovers from at least one
error in every statement form of a fuzzed corpus.

### P2: systems tier to machine code, Linux [M1]

*Depends on:* P0, decisions 2–4, and the bootstrap-subset, systems-types,
systems-errors and x86-64 ABI specifications. Full P1 is not a prerequisite.

- The original assembly seed accepts the
  [bootstrap subset](spec/bootstrap-subset.md) and emits executable x86-64
  ELF directly. It grows in levels, all implemented: S1 (one `i32`
  function), S2 (functions, calls, `i64`, `bool`, the integer operators)
  and S3 (static storage, bytes, views, strings and raw I/O), enough to
  write `lub1` in. The seed never implements structs,
  pointers, error unions or DWARF; `lub1` does, so the M1 struct and ABI
  gate is passed by `lub1`, not the seed. `lub1` emits the executable
  layout Eidolon admits from its first output, on Linux as well; the seed
  does not, and stays as it is. The layout, the shared tests and the
  steps both projects take are in the joint
  [convergence plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-convergence.md).
  A GNU assembler/linker
  development build is not proof of the C/C++-free path.
- The production systems compiler is written in systems-tier Lub. It
  lowers to machine code or assembly, never C. The bootstrap slice does
  not rely on ordinary Lua/Luau or an upstream runtime.
- Lub IR, the verifier and a textual form for tests.
- Lowering from the systems tier to IR.
- The fast back end for x86-64: instruction selection, linear-scan
  register allocation, the System V calling convention and Lub's internal
  calling convention.
- An assembler that encodes x86-64 itself (no external `as`), checked
  against binutils' disassembly as a test oracle only.
- An ELF writer and a static linker: sections, symbols, relocations,
  DWARF line tables and call-frame information.
- Plain systems functions only: no VM, no GC, no guards and no
  deoptimization states are needed to build anything in this phase.
- The Linux platform layer: raw system calls, process entry and exit, no
  libc.
- The minimal systems library: memory copy, fill and compare; views;
  integer and string formatting; allocation from a fixed arena; writing to
  standard output and standard error.

*Exit:* **M1.** A systems-tier program with a fixed-layout struct and a
checked result builds from recorded inputs to a Linux ELF, runs, and two
builds are byte-identical. `gdb` shows source lines and a backtrace. The
hand-checked systems programs and the System V ABI fixtures pass.

### P2a: native compiler fixed point [M2]

*Depends on:* P2 and a pinned, independently obtainable seed executable.

1. The x86-64 seed compiles the systems-tier Lub compiler sources into a
   native Linux compiler, stage 1.
2. Stage 1 compiles the same sources and declared inputs into a native
   Linux compiler, stage 2.
3. Stage 2 compiles the same sources into stage 3. Stage 1 was built by
   the seed's code generator and stage 2 by Lub's own, so their bytes
   differ; compare the stage 2 and stage 3 compiler executables byte for
   byte ([bootstrap subset](spec/bootstrap-subset.md#the-fixed-point)).
   Record the exact binaries, digests, host, flags and input manifests.
   No stage uses the ordinary VM, upstream Luau or a C/C++ tool.

*Exit:* **M2.** Stages 2 and 3 match. Report diverse
double-compiling separately: the two builds, compared artifact and the
second seed's independence must be specified. A rebuild with the same
seed establishes repeatability, not independent source correspondence.

The Linux x86-64 bootstrap gate runs
`python3 tests/bootstrap/fixed_point.py /path/to/new-output-directory`.
It resolves the compiler manifest to the Linux platform unit, checks the
raw stage 2 and 3 ELFs, then uses stage 3 to compile and run the M1 smoke
program. Native bootstrap CI retains the seed and compiler binaries and a
build record with ordered input hashes, tool versions, flags and binary
SHA-256 digests. This does not check an independent seed or an Eidolon
fixed point.

### P3: staging and the IR interpreter

*Depends on:* P2 and the staging specification. Systems-tier evaluation
can begin then; ordinary macros wait for the Lub VM in P5. Neither is
a prerequisite of the native fixed point.

- Quotes, escapes and macros as ordinary functions (Terra-style). Hygiene:
  names introduced by a quote do not capture or get captured unless the
  code asks for it.
- The Lub compile-time evaluator uses declared inputs, budgets counted in
  instructions and bytes, and no clock, entropy or undeclared files.
- **An interpreter for Lub IR.** This evaluates systems-tier functions at
  compile time (constant sizes, lookup tables, static assertions), and
  later serves the systems tier in the REPL before there is a JIT.
- Source maps through staging: an error in generated code points at both
  the generated code and the quote that produced it.
- Generics by specialisation: a function on types returns a specialised
  function, and specialisations are cached by cache key (decision 7).
- The systems half of [arrays](spec/arrays.md): shaped views, element-wise
  operations, `reduce`, `scan`, `compress` and `where`, generated and fused
  by staging. This is also the first substantial test of staging.

*Exit:* a generic container (for example, a growable array of `T`) is
specialised for three types; an error inside one specialisation names the
quote and the instantiation site; compile-time evaluation that exceeds its
budget fails deterministically.

### P4: Eidolon platform [M3]

*Depends on:* P2a. Target support may be developed earlier; this milestone
is a native toolchain handoff, not a bytecode bootstrap.

- Eidolon's native ABI, executable layout and system-call shims as a
  platform layer. The back end does not change. The
  [convergence plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/lub-convergence.md)
  states them exactly, names the Eidolon revision they are pinned to,
  and orders this work (its steps J2 and J4 come before P2a).
- A build recipe that produces a sealed artifact matching Eidolon's
  handoff, with a pinned compiler, declared inputs and a scoped build
  sandbox. An existing shell may launch the native compiler on a
  transitional image; it does not interpret the compiler source.

*Exit:* **M3.** The M1 program is built for Eidolon and runs through `run`.
A native Lub compiler runs inside Eidolon, builds the scalar or AVX2
component from declared inputs, and hands the exact sealed artifact to an
independent controller check before promotion. A failed trial preserves
the confirmed component.

### P5: ordinary-tier bytecode and the Lub VM [M4, first part]

*Depends on:* P1 for ordinary parsing, P2a for the native compiler,
decisions 1, 3, 5, 6 and 9, and the bytecode specification. P4 is not
required to start the Linux VM; it supplies the Eidolon target.

- The bytecode format: register-based, versioned and hash-bound, with
  debug information (lines, local names, upvalue names).
- The ordinary-tier compiler, from the checked tree to bytecode.
- A VM written in the systems tier:
  - the interpreter loop;
  - tables (array part plus hash part), strings (interned), closures and
    upvalues, and coroutines (stackful, one stack per coroutine);
  - metatables;
  - GC version 1: a non-moving, incremental mark-and-sweep with weak
    tables and finalizers;
  - polls as described in decision 3.
- The ordinary-tier bytecode compiler and VM are built by the native Lub
  systems compiler. LuaJIT-style FFI can make a declared native call
  within the host's granted authority.

*Exit:* the Lub-built VM runs ordinary bytecode and passes a declared
native-call fixture. The remaining M4 conformance gate is in P6.

### P6: conformance and the full runtime [M4]

*Depends on:* P5 and the library-profile specification.

- The full ordinary-tier runtime: `string` (Lua patterns), `table`, `math`,
  `utf8`, `coroutine`, and `os`/`io` backed by grants; `debug` limited.
- The integer subtype in the ordinary tier. Lub code observes exact 64-bit
  integers; Luau and Lua 5.1 code keep their documented numeric behaviour,
  with design.md's 2^53 rule at the boundary (decision 1).
- GC version 2: generational, still non-moving, unless measurement says
  otherwise.
- Differential fuzzing against upstream Lua 5.1 and Luau: generated
  programs run on both, and their outputs and errors are compared.
  Upstream is an independent oracle here, because it shares no code with
  Lub.

*Exit:* **M4.** The Lua 5.1 and Luau conformance suites pass on the Lub VM,
apart from listed and justified exclusions (for example, the C API).

### P7: the shell

*Depends on:* P3, P4 and P6. This phase makes Lub Eidolon's shell, and
[Part 3](#forced-by-the-shell) describes what it needs.

- An embedding API for hosts: binding services as typed functions, passing
  capability handles, setting budgets, and installing the poll handler.
  This is Lub's own API, not `lua_*`.
- An incremental REPL: input that is not yet complete continues on the
  next line; each entry is compiled as a chunk against a persistent
  environment; functions may be redefined; `_` holds the last result.
- Command mode (Part 3), structured pipelines, rendering at the terminal
  edge, and cancellation through polls.
- Records in ordinary Lub (Part 3), so pipeline rows have named fields.
- The ordinary half of [arrays](spec/arrays.md): array values, tables of
  columns, and the full query set (filter, sort, group, join, set
  operations, aggregates, windows), so pipelines run as a few array
  operations rather than a loop per row.
- Verify the scalar file-table query and join against the [hand-worked cases](spec/arrays.md#observable-behaviour). Then exercise the caller-owned bitmap `where` kernel. At P9 compare scalar and AVX2 values, validity, order, traps, callback traces and writes. Measure built-ins and callback workloads separately.
- Fast start-up: a bytecode cache keyed by cache key, and a heap snapshot
  of the initialised shell.
- On Eidolon, [pipelines as live connections](#forced-by-the-shell): the
  shell's commands for them follow Eidolon's connection contract, and wait
  for it without holding up the rest of this phase.
- A line editor with completion driven by command signatures and types,
  syntax highlighting from the lossless tree, and history.

*Exit:* Eidolon's existing shell workloads and tests (REPL, packages,
recovery, the roguelike) run unchanged on Lub in place of upstream Luau.
Cold start-up is measured, and must be no slower than the current upstream
Luau shell.

### P8: tools

*Depends on:* P1 (for the language server and formatter) and P6 (for the
debugger and profiler). It can run in parallel with P7.

- A formatter that works from the lossless tree.
- A language server: diagnostics, go to definition, hover with types and
  completion. The same code drives the shell's completion.
- A debugger: breakpoints, stepping and inspection in interpreted code,
  and in systems code through DWARF, so `gdb` and `lldb` work on Linux.
- A sampling profiler that understands interpreter frames, JIT code (Linux
  `perf` map files) and systems frames.
- `lub test`, `lub bench` and `lub doc`.

*Exit:* a bug planted in a staged generic is found by stepping from its
call site in the debugger and in the editor.

### P9: the optimizing back end and PGO version 1

*Depends on:* P2 and P5. It is needed by P10.

- SSA passes: constant and copy propagation, GVN, DCE, LICM, inlining, SROA,
  escape analysis, bounds-check elimination and block layout.
- A better register allocator, used only in the optimizing pipeline.
- Vector instructions for array kernels, selected by the hardware profile
  (for example AVX2), with results identical to the scalar kernels.
- Deoptimization states (decision 2), emitted for the first time.
- Guarded AOT for the ordinary tier: chosen functions are compiled to
  native code with type guards, and a failed guard resumes the interpreter
  from the deoptimization state the guard records. This is the `@native`
  model, available before any JIT.
- PGO:
  - instrumented builds write counters (block counts, call targets, value
    types seen), each tagged with the identity *and* revision of the
    function measured;
  - the profile format is canonical: sorted and deterministic, so the same
    run gives the same bytes;
  - `lub profile merge` combines profiles;
  - profiles are **declared build inputs**, pinned by hash like sources,
    so a PGO build stays reproducible;
  - functions whose revision changed since profiling are reported as
    stale, and their profile data is ignored;
  - the optimizer uses profiles for inlining, block layout, hot/cold
    splitting, devirtualising dynamic calls, and choosing which ordinary
    functions get guarded AOT.

*Exit:* the compiler built with PGO from a profile of building itself is
measurably faster, and that PGO build is itself byte-identical across two
runs.

### P10: JIT and tiering

**The JIT is an explicit design goal, but its implementation is gated on
a workload.** Before P10 starts, the bytecode interpreter and both AOT
pipelines are measured. The trigger is a long-running workload with
dynamically loaded code, where native specialization at run time pays back
its compilation time within the same session and AOT (guarded or not)
cannot do the same. The decisions in Part 1 keep the JIT possible in the
meantime.

*Depends on:* P9, and on the platform installing code (on Eidolon, the
kernel under an explicit sandbox relaxation, as design.md says).

- Type feedback in the interpreter: inline caches for table access and
  calls, and value profiles at guard points.
- Table *shapes* (hidden classes) for tables used like records, so that
  field access becomes a check plus a load.
- A baseline JIT that uses the fast pipeline on hot functions.
- An optimizing JIT that uses feedback and the optimizing pipeline.
- On-stack replacement into hot loops, and deoptimization back to the
  interpreter through deoptimization states.
- Code installation: pages are never writable and executable at once;
  invalidation when an assumption breaks (for example, a metatable change).
- Hardening for untrusted code: constant blinding, CET-compatible code
  (`endbr64`, shadow-stack-safe returns), and speculation barriers where the
  sandbox requires them.
- Export from JIT to AOT: JIT feedback written as a PGO profile, so a
  shell's long-running session can feed a release build.
- Differential testing: every program runs on the interpreter, the baseline
  JIT, the optimizing JIT, and with deoptimization forced at every guard,
  and all results must match.

*Exit:* the triggering workload is measurably faster across a session,
compilation time included; sustained numeric and table-heavy benchmarks
reach a set fraction of LuaJIT (fixed in the decision note, not here);
forced deoptimization
passes the full conformance suite; interpreter-only mode still passes
everything.

### P11: kernel-ready systems tier, more targets and transpilers

These can be pulled forward independently.

- **Kernel features** (some are needed earlier, by Eidolon's recoverable
  component test):
  - a freestanding profile with no red zone and no implicit SIMD;
  - interrupt and exception entry conventions, and naked functions;
  - sections and linker scripts; per-CPU state through GS;
  - the polling rules for kernel and interrupt contexts (decision 3);
  - MMIO accessors that are never merged or reordered;
  - atomics with a defined memory model;
  - packed structs and bitfields; layout static asserts;
  - privileged instructions as intrinsics;
  - CET and IBT code generation.
- **Targets:** AArch64 second, as a second 64-bit target that also fits
  Eidolon's planned ARM testing; with it come the AAPCS64 ABI fixtures.
  RISC-V moves ahead only if a particular RISC-V board becomes the next
  machine Eidolon brings up. The IR and the fast pipeline are designed so
  a new target is an instruction selector, an assembler and a calling
  convention.
- **Transpilers:**
  - Lub → Lua/Luau source: ordinary-tier code with staging already
    expanded and Lub types erased, so Lub libraries can run on stock
    runtimes.
  - Later and optional: WebAssembly, if Eidolon's portable cells or a
    browser playground want it.
- **Cached native code** (deferred in design.md): JIT or AOT output stored
  under its cache key (decision 7), so revisions, dependencies, target
  features, compiler settings and profiles are all distinguished. It is
  validated and relocated on load.

### P12: later

- Lua 5.4 (it must justify itself when scheduled, per design.md).
- Isolates for concurrency in the ordinary tier (Part 3).
- A moving GC, if measurement asks for it; decision 5 keeps it possible.
- Rebuild the already-native systems compiler with the optimizing back end
  once that back end supports the required subset.

### Critical paths

- **Native bootstrap:** P0 → P2 (M1) → P2a (M2); independent of the VM.
- **First recoverable Eidolon component:** P2a → P4 (M3). This does not
  wait for a new shell, the VM or a Lub-only OS build.
- **The shell on Lub:** P1 and P2a → P5 → P6, plus P3 and P4 → P7.
  The interpreter-only configuration does not wait for the JIT (P10).
- **Eidolon's Lub-only image:** the native tools, the required Eidolon
  platform/runtime and kernel features (P11); the resulting named image
  boots and passes Eidolon's release gate. Clang remains a separate
  supported build. See Eidolon's integration contract for promotion and
  recovery, not just component compilation.
- **Speed:** P9 → P10. Nothing else waits on it.

## Part 3: features not yet planned

These are the features that the design doc does not yet cover, grouped by
what forces them. Each says where it lands in Part 2.

### Forced by having many execution modes

- **The IR interpreter** (P3). It gives the systems tier a REPL and
  compile-time evaluation without a JIT, and gives every compiled path a
  reference implementation.
- **Deoptimization states** (decision 2, P9, P10), recorded only at
  speculative guards and the safepoints that need them. These are what let
  guarded AOT, the JIT and the debugger fall back to the interpreter.
- **One polling protocol, with rules by context** (decision 3).
- **Unwind and stack-map information** (decision 4). Without it there is
  no precise GC in compiled code, no profiler and no debugger.
- **Identity, revision and cache keys** (decision 7).
- **Differential testing across tiers, plus independent oracles** (P0, P6,
  P10). With six ways to run the same function, comparing them is the
  main correctness tool. It is never the only one, because all six share
  the front end.
- **The Lua/Luau transpiler** (P11). It expands staging and erases Lub
  types, so Lub libraries run on stock runtimes.
- **A canonical profile format as a build input** (P9). This is how PGO
  coexists with reproducible builds.
- **Heap snapshots** (P7). These matter for shell start-up, and later for
  saving REPL sessions.
- **Hot reload** (P7). Redefining a function in the REPL installs a new
  revision under the same identity, so breakpoints follow it; frames
  already running keep the old revision.
  Compiled callers are invalidated, just as for a JIT assumption.

### Forced by the shell

- **Command mode** (decided). Typing `ls -l /tmp` must feel familiar,
  and a language call such as `ls{long = true, "/tmp"}` must stay exact.
  Command mode is a surface syntax that *lowers* each command line into
  an ordinary Lub call. It is not POSIX shell; POSIX compatibility belongs
  to a separate shell or personality. The rules below are the starting
  specification; the decision note before P7 settles the details.

  *Where it applies.* Command mode is enabled per chunk: always in the
  REPL, and in scripts that declare it in their header. The same rules
  apply in both. Ordinary library code never sees it.

  *Choosing the mode.* If a line parses as a Lub statement, it is Lub.
  Otherwise, if its first word names a command in scope, it is a command
  line. Otherwise it is a syntax error that reports both readings. The
  rule is deterministic, never a heuristic.

  *Words and quoting.* Arguments are literal by default: nothing is
  globbed, expanded or split after the line is read.
  - Unquoted whitespace separates words. A bare word is a literal string.
  - `'...'` is fully literal, with no escapes.
  - `"..."` takes Lua's escape sequences (`\n`, `\"`, `\\` and so on)
    and no interpolation.
  - Adjacent pieces with no whitespace between them join into one word,
    so `a'b c'd` is the single word `ab cd`.
  - A word that is exactly `(expr)` evaluates the Lub expression and
    passes its value as *one* argument, whatever its type; `$name` is
    shorthand for `(name)`. Nothing else is evaluated, so `$` inside a
    word, `*` and `~` are ordinary characters. Globbing is an explicit
    command or function (`(glob "*.lub")`).

  *Options.* Each command declares typed parameters, and options bind to
  them by name.
  - `--name` sets a boolean parameter to true, and `--no-name` sets it to
    false.
  - `--name value` and `--name=value` set a valued parameter. The value is
    converted by the parameter's type, and a conversion failure is an
    error before the command runs.
  - `-abc` is the bundle `-a -b -c` of single-letter aliases the command
    declares. A single-letter option that takes a value takes the next word.
  - A parameter typed as a list accumulates repeated options.
  - `--` ends option parsing; every later word is positional, even if it
    starts with `-`.
  - An option the command does not declare is an error. Options are never
    passed through as text.
  - Remaining words bind to positional parameters in order, each converted
    by its type.

  *Paths.* A word bound to a path-typed parameter becomes a path value,
  resolved against the *caller's* directory grants. In native Eidolon,
  `/tmp` means whatever grant the caller holds at `/tmp`. If no grant
  covers the path, the command fails with an error that names the path
  and the missing grant. There is no ambient filesystem to fall back on.

  *Pipelines.* `a x | b y | c` lowers to calls in which each stage
  receives the previous stage's output stream as its `input` parameter:
  roughly `c{input = b{input = a{x}, y}}`, except that all stages are
  created first and then run together, so streaming, back-pressure and
  cancellation apply. A command that declares no `input` parameter cannot
  follow `|`, and that is reported before anything runs. An external
  program in a pipeline exchanges bytes, and a codec named in the
  pipeline (`lines`, `json-lines`, `bytes`) converts them to values.

  *Not in the first version:* redirection operators (use `| save path`),
  `&&` and `||` (use Lub's `if`), background `&` (use the job commands),
  and here-documents.

  Because commands are typed, options are parsed, completed, documented
  and checked from one definition.
- **Structured pipelines.** These are lazy streams of values with
  back-pressure and cancellation; values are rendered only at the terminal.
  External programs are spawned with explicit argv, and their byte
  streams are converted only by explicitly chosen codecs (bytes, lines,
  JSON Lines). This matches Eidolon's scripting-runtime design.
- **Pipelines as live connections, on Eidolon.** Eidolon's
  [live connections plan](https://github.com/Earnest-Williams/eidolon/blob/main/docs/live-connections-plan.md)
  connects running programs in any shape and lets a user change the
  connections while they run. `a | b` is the simplest case: a chain the
  shell creates, owns and closes. The language and the shell library need
  a few things so that the pipeline isn't a dead end:
  - A stage's streams are ordinary handles, so a connection made outside
    the shell can feed one.
  - Commands to send once, connect, disconnect and list connections, as
    typed commands and not new syntax. Fan-in, fan-out and loops use these;
    `|` stays linear.
  - A way to wait for whichever of several streams, children or timers is
    ready first.
  - A back-pressured stream is one delivery rule of three. The others,
    *observing* (never slows the source, and counts what was missed) and
    *latest value*, are visible in the stream's type or its opening call.
  - A REPL session can be a stage: a function applied to live input, and
    kept running after its view closes.

  Lub is the native way to write these, not the only one; a stage may be
  any program. A compiled systems-tier Lub program can be a stage before P7.
- **Records** (decided; P7). Ordinary Lub has a record type with named
  fields, and pipeline rows are records. A record behaves identically in
  the interpreter, the debugger and compiled code: the same fields, the
  same printing, the same equality and the same errors. Whether a
  particular record is allocated on the heap, kept in registers or split
  into its fields is the optimizer's business and never observable.
  Records also give the JIT a fixed shape without having to infer one.
- **Exact integers and byte strings** for object IDs, offsets, file sizes
  and binary data. The runtime represents exact 64-bit integers, and Lub
  code observes them; Luau and Lua 5.1 code keep their documented
  behaviour (decision 1). Strings stay byte strings, with `utf8` helpers
  and explicit, checked decoding.
- **Capability handles as values.** Grants are unforgeable values that
  can be passed, attenuated (for example, narrowed to read-only) and
  dropped, but never created from a number or a string. This is already
  Eidolon's model; the language must make sure no reflection or `debug`
  facility can forge a handle.
- **Budgets and cancellation.** Instruction and time budgets, Ctrl-C, and
  job control all go through polls. A host binding that is stuck is the
  supervisor's job, not the language's.
- **Pretty printing and inspection.** Printing must be safe on cycles,
  truncate deep or long values, and be extensible through a metamethod.
- **Completion, highlighting and help** come from the same tree and types
  as the language server (P8).
- **Agents** use the same language through the shell's embedding, with
  only the handles their job needs. A deterministic evaluation mode, with
  ordered iteration and no clock unless granted, makes agent scripts
  replayable.

### Forced by the systems tier and kernels

- **Memory safety by default.** Views (pointer plus length) are
  bounds-checked; unchecked access needs an explicit `unsafe` block that is
  easy to audit. The optimizer removes checks it can prove redundant.
- **A defined memory model and atomics** (P11), before any code is shared
  between cores. Eidolon already runs on many cores.
- **C interop:** `extern "C"` imports and exports with the System V ABI.
  This allows calling Linux libraries during development and linking with
  Eidolon's C while the migration is under way. Importing C headers through
  staging is possible but large; generating bindings from a declaration
  file is the cheap first step.
- **Attributes**, a single extensible mechanism: `@inline`, `@cold`,
  `@nopoll`, `@noalloc`, `@interrupt`, `@section`, `@align`, `@native`.
- **Sanitizer profiles:** a debug build with checked arithmetic, poisoned
  uninitialised memory and use-after-free detection for explicit
  allocators.

### Forced by being a language people keep

- **Modules and separate compilation.** Explicit imports, an interface hash
  per module (only interface changes recompile dependents), and Luau
  `require` support for Luau chunks.
- **A build system in Lub.** Staging already runs Lub at compile time with
  declared inputs, so a build description is ordinary staged Lub. Its lock
  file is the list of pinned hashes, which is exactly what Eidolon's
  sealed-artifact handoff consumes.
- **Isolates for concurrency** (decided; P12). Lua states are
  single-threaded, and Lub keeps that within an isolate.
  - Each isolate has its own heap and its own GC. Isolates communicate
    only by messages, so no concurrent collector is needed.
  - Messages copy ordinary values. Frozen (`table.freeze`) values may be
    shared without copying.
  - Large payloads move by explicit *transfer of buffer ownership*: the
    sender's handle becomes invalid, and the receiver gets the buffer
    without a copy.
  - An isolate's identity is independent of the thread that runs it. An
    isolate is a schedulable unit that a host may run on any thread, so
    Eidolon can place isolates on its core pools and move them between
    cores.
  - Coroutines stay as they are, within an isolate.
- **Deterministic iteration.** `pairs` order over tables keyed by
  addresses is not deterministic. An opt-in ordered table, or a
  deterministic mode, gives reproducible output for build scripts, tests
  and agents. Compile-time code already needs this (design.md).
- **A specification.** A written spec for Lub's additions (systems tier,
  staging, command mode, editions) and a conformance suite for them,
  alongside the Lua and Luau suites.

### Forced by Eidolon's discovery facility

Eidolon's discovery design (`docs/discovery-design.md` in the Eidolon
repository, approved as its architectural baseline) builds finding by
association as a public Lub library, with `esk` as an interpreter that
writes ordinary Lub. Every query `esk` runs is a chunk a person could have
written, and learning changes which chunk a phrase produces, never what
Lub means. That design needs the following from Lub. All are general
language features; none is specific to `esk`.

| Capability | Status | Lands in |
| --- | --- | --- |
| A structured syntax representation that tools can build, inspect and verify | Planned: the lossless syntax tree | P1 |
| **Canonical source serialization:** printing a tree built by a program as formatted, re-parseable Lub, deterministically | New; the lossless tree only re-prints parsed source | P1 (printer), P8 (formatter) |
| Immutable function revisions, for pinning a chunk's dependencies | Planned: identities and revision hashes (decision 7) | P1 |
| **Effect classification:** a function's effects (reads under a granted session, storage writes, launches, sends, grant acquisition) part of its type, checked by the compiler through callbacks and dynamic dispatch, and bound to the revision. Discovery uses it to certify read-only query functions | New | Specified in [library profile](spec/library-profile.md#effects), including unknown effects, callbacks, native bindings and indirect calls; checked from P6 |
| Runtime work accounting: counted budgets that make a deterministic result independent of the machine | Planned: host budgets (P7) and counted staging budgets (P3) | P6 to P7 |
| Table cardinality accounting: join and expansion sizes checked before materialising | Specified in [arrays](spec/arrays.md#table-keys-and-materialisation) | P3, P7 |
| **Opaque comparable values:** values with a stable order and equality whose contents cannot be read or serialized, for references and ordering keys | New | P6 (with capability handles) |
| **Structured runtime diagnostics:** errors as typed values with stable codes, so a program classifies a failure (permission, invalid argument, exhausted budget, unavailable version) without parsing English | New for runtime errors; compile-time codes are planned in P1 | P6 |
| Resource lifetime management: cursors, leases and pins released on every exit path | Planned: `defer` and to-be-closed variables (decision 6) | P5 to P6 |

The design also asks that laziness and fusion never change where a
counted budget truncates a result, which the [arrays
specification](spec/arrays.md#effects-fusion-and-bounded-output) already
requires of observations in general.

## Not planned

- A tracing JIT. A method JIT with type feedback behaves more
  predictably for shell commands, and Eidolon's runtime notes already
  list trace variability as a risk to measure.
- The `lua_*` C embedding API (design.md).
- Running untrusted bytecode or native code from a cache without
  validation (decision 9).
- Treating execution modes as dialects (decision 10).

- A Lub → C translation path. A diverse-compilation check uses an
  independently produced seed. Sharing Lub's production front end or IR
  would make translation errors in them invisible to the comparison.

## Decisions recorded

Agreed by Earnest on 4 December 2026:

1. **Shell syntax:** commands are lowered into ordinary calls, with the
   exact rules specified under [command mode](#forced-by-the-shell).
   Arguments are literal by default. POSIX shell compatibility belongs to
   a separate shell or personality. In native Eidolon, paths resolve only
   through the caller's directory grants.
2. **Heap model:** isolates with messages, a heap per isolate, explicit
   transfer of buffer ownership, and isolate identity independent of the
   host thread.
3. **Records** are part of ordinary Lub, with identical observable
   behaviour everywhere.
4. **Second architecture:** AArch64. RISC-V moves ahead only if a RISC-V
   board becomes the next machine to bring up.
5. **JIT:** an explicit design goal, with implementation gated on a
   workload (P10).

Agreed on 5 December 2026:

6. **Arrays:** APL-style whole-array operations are built in, including
   everything APL and SQL share. Names are primary; glyphs are supported
   where a glyph's use matches a Lub function exactly, and infix APL is
   available inside delimited `apl[[ ... ]]` expressions
   ([arrays](spec/arrays.md)).

Agreed on 6 December 2026:

7. **AVX2 in the systems tier:** typed, target-specific intrinsics
   (`x86_64.avx2.loadu`, `xor`, `storeu`) over an opaque, local-only
   vector type, bounds-checked through views and gated at compile time
   by the build's hardware profile. No vector ABI, inline assembly or
   portable vector types yet
   ([decision 0002](decisions/0002-target-intrinsics.md)).

Decided on 7 December 2026, following from Earnest's acceptance of
Eidolon's replay plan:

8. **Polls count down:** a poll decrements a per-thread allowance and
   asks the platform at zero, in every build. Nothing outside a thread
   sets a flag for its polls to read, and an isolate's receive is
   obtained at a point the platform can record
   ([decision 0003](decisions/0003-polls-count-down.md)).
