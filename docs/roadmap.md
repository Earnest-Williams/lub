# Lub technical roadmap

**Status: proposal, 4 December 2026. Nothing is implemented.** This roadmap
extends [design.md](design.md). The four milestones there are kept unchanged
and appear here as checkpoints. Phases are ordered by dependency, not by
date. Each phase ends with something usable and an exit test that a script
can check.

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
   entry that reads a per-thread (or per-CPU) flag, emitted by every code
   generator. What a poll may *do* depends on the context it is compiled
   for, and the compiler enforces it:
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
| `abi-x86-64.md` | P2 (M1) | To write | System V for every systems function at first, so the ABI fixtures test the only convention there is. A faster internal convention only if measurement asks for it. |
| `staging.md` | P3 | To write | Terra-style quotes and escapes. Compile-time code may use `string`, `table`, `math` and a read API limited to declared inputs. Generated code is type-checked when its function is specialised, before it is emitted. Budgets count instructions executed and bytes allocated, never wall-clock time, so whether a build fails cannot depend on the machine; the seed's interrupt and allocator hooks enforce them without a separate sandbox. |
| `bytecode.md` | P5 (M3) | To write | Register-based, versioned and hash-bound (decision 9). |
| `bootstrap-subset.md` | P5 (M3) | To write | A declared subset of Luau that the *compiler's own source* is restricted to and checked against (for example, no coroutines and only a few metamethods). The bootstrap VM implements exactly that subset, so M3's VM stays small. |
| [Arrays and tables](spec/arrays.md) | P3 (systems half), P7 (ordinary half) | Proposal | APL-style whole-array operations, including everything APL and SQL share: filter, sort, group, join, set operations, aggregates and windows. Names first, APL glyphs as exact one-to-one aliases, and delimited `apl[[ ... ]]` expressions with APL's own infix rules and full glyph set. Fused by staging in systems code; one kernel call per operation in ordinary code. Deterministic orders: stable `grade`, first-appearance grouping, a fixed tree for floating-point reductions. |
| `library-profile.md` | P6 (M4) | To write | Lub defines the capability *mechanism*: handles, attenuation, and how a program receives grants. Each platform defines its *vocabulary*; Eidolon's grants are Eidolon's. A minimal systems library (memory, views, formatting) is needed earlier, by P2. |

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
- The seed toolchain pinned by revision and hash: upstream Luau runs the
  compiler until the fixed point. Tools used for testing (a reference Lua
  5.1, upstream Luau, binutils for cross-checking disassembly) are pinned
  too.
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
- Luau type annotations are parsed and then erased in the ordinary tier.
  Systems-tier types are checked: sized integers, floats, structs, pointers,
  views, function types, layout and alignment rules.
- Diagnostics: stable error codes, spans, notes and fix suggestions.
- Function and module identities and revision hashes (decision 7).

*Exit:* the front end parses the Lua 5.1 and Luau test suites without
errors, re-prints them byte-for-byte, and recovers from at least one
error in every statement form of a fuzzed corpus.

### P2: systems tier to machine code, Linux [M1]

*Depends on:* P1, decisions 2–4, and the systems-types, systems-errors
and x86-64 ABI specifications.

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

### P3: staging and the IR interpreter

*Depends on:* P2 and the staging specification.

- Quotes, escapes and macros as ordinary functions (Terra-style). Hygiene:
  names introduced by a quote do not capture or get captured unless the
  code asks for it.
- The compile-time evaluator. At first it is the seed (upstream Luau)
  running ordinary code, with declared inputs, budgets counted in
  instructions and bytes, and no clock, entropy or undeclared files.
- **An interpreter for Lub IR.** This evaluates systems-tier functions at
  compile time (constant sizes, lookup tables, static assertions), and
  later serves the systems tier in the REPL before there is a JIT.
- Source maps through staging: an error in generated code points at