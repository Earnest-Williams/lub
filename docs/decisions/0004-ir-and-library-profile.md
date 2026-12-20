# The IR and the library profile (L10)

Decided by Earnest on 20 December 2026. [ir.md](../spec/ir.md) and
[library-profile.md](../spec/library-profile.md) each opened with a table
of decisions, and Claude offered three options for each. Earnest chose the
recommended option for all of them except **IR4** (explicit effect tokens)
and **IR6** (explicit stack checks). He also added clarifications, which
are now in the two specifications: requirements where they bind version
1, and **intent** where they record a direction to keep possible.

He drew one distinction throughout: deferring *implementation* complexity
is acceptable, but deferring *architectural* decisions is not. Lub is meant
to be Eidolon's native language: for its kernel, runtime, applications,
agents and, eventually, its own compiler. The representation should
account for that now, even where the machinery comes later.

## Choices

| # | Choice | # | Choice |
| --- | --- | --- | --- |
| IR1 | Block parameters | LP1 | Authority only from the entry point |
| IR2 | Aggregates in slots (version 1) | LP2 | Opaque typed handles |
| IR3 | Checks as instructions | LP3 | Local narrowing, enforced |
| **IR4** | **Explicit effect tokens** | LP4 | Platform revokes, language reports |
| IR5 | Named calling conventions | LP5 | Lua names bound to grants |
| **IR6** | **Explicit stack checks** | LP6 | Restricted `debug` |
| IR7 | Reserve guards and deoptimization | LP7 | Effects in types and revisions |
| IR8 | Explicit polls | LP8 | Limited effect polymorphism |
| IR9 | Exact textual form | LP9 | Minimal P2 library |
| IR10 | Verifier, always at trust boundaries | LP10 | Explicit allocators |
| IR11 | Separate identities | LP11 | Clocks and entropy as capabilities |

## Why effect tokens (IR4)

Several engines share the IR: the interpreter, a fast compiler, an
optimizing compiler, compile-time evaluation, an eventual JIT with
deoptimization, and execution under replay and capability limits. They
need one precise statement of what may be reordered.

- **Optimization:** dead stores, redundant loads, code motion,
  scheduling, alias analysis, vectorization and parallel work all start
  from explicit dependencies. Tokens do not make these legal by
  themselves; they give the analyses something to work on.
- **Replay:** reads, clock readings, entropy and writes must keep their
  order through every compilation, so that interpreted, compiled, staged,
  replayed and post-JIT runs can be compared.
- **Capabilities:** two identical operations on one handle can differ
  because revocation fell between them. The compiler must never infer
  continued authority from an unchanged handle value.
- **Traps:** moving a checked division ahead of a write changes whether
  the write happens. An operation that can trap is not freely movable.
- **Polls** let the runtime intervene, so they must not be removed,
  duplicated or moved carelessly.
- **Parallelism, later:** a single token is conservative now. The
  representation leaves room to split it into proved-independent domains.

Adding tokens later would touch the instructions, block parameters,
lowering, the verifier, the textual form, the interpreter, both back ends,
every pass and every IR test. Paying now costs less. Version 1 is
deliberately minimal: one token per path, no runtime representation, no
fences, and in-order execution by the simple engines.

## Why explicit stack checks (IR6)

Stack space is one of the resources Eidolon budgets per execution context.
An agent might have 64 MiB of heap and 256 KiB of stack, and a kernel
task much less. Many small contexts are only affordable with small,
explicit budgets: at 8 MiB each, 10,000 contexts reserve 78 GiB of
address space, against 625 MiB at 64 KiB each. Exhaustion must be a
defined failure with a kind, function, source location, context and
budget. The platform then decides what it ends.

An explicit check:
- keeps fixed, committed-on-demand, segmented, growable and per-task
  stacks all possible;
- gives every engine the same failure condition;
- lets snapshots know how much stack a context has used and needs;
- cooperates with polls without being one: `@nopoll` code still uses
  stack.

Checks may be removed where space is proved, for example in leaf
functions, inlined callees and tail calls. Physical capacity and logical
recursion depth are different resources: failure points may differ
between engines unless a logical budget is specified separately.

## Architectural intent

Earnest asked that these principles be recorded even where their
implementation falls outside L10. They guide the specifications. They are
not version 1 requirements.

1. **One language, several engines.** The interpreter, fast compiler,
   optimizing compiler, compile-time evaluator and JIT implement one
   semantics. Observable differences need a documented allowance.
   Differential testing between engines is part of compiler development.
2. **Execution can be explained.** Where practical, keep enough to answer:
   why an operation was permitted, why a check was removed, why a
   function allocated, suspended, trapped or was recompiled, which
   capability authorized an operation, and which optimization changed a
   representation. Collecting the detail may be optional; obtaining it
   must be possible. The IR's check log is the first instance.
3. **Resource use is attributable** to a context, task, agent or
   operation: computation, memory, stack, external operations, storage,
   compilation and accelerators. The compiler and runtime enforce budgets
   together at suitable granularities, not with an accounting operation
   per instruction.
4. **Semantics are not bound to today's hardware.** Logical types are
   kept apart from physical representations, semantics from instruction
   selection, conventions from function meaning, memory capabilities from
   addresses, effects from hardware synchronization, and budgets from how
   they are measured.
5. **Generated code is a first-class workload.** Eidolon is meant to take
   part in its own development, so much source and IR will be produced by
   software. That calls for:
   - canonical representations and machine-readable diagnostics;
   - stable semantic identities and explicit dependencies;
   - queryable types and effects;
   - independently verifiable IR;
   - reproducible and fine-grained incremental compilation;
   - inspectable optimization decisions.
6. **Future freedom.** Establish contracts now and defer the machinery:

| Establish now | Defer |
| --- | --- |
| Explicit effect dependencies | Effect domains and partitioning |
| Stack-capacity semantics | Growable and segmented stacks |
| Explicit capability authority | Complex delegation infrastructure |
| Defined revocation behaviour | Revocation notifications |
| Semantic function identity | Live function replacement |
| Deoptimization compatibility | Full JIT and deoptimization |
| Explicit allocation contracts | An allocator ecosystem |
| Polling guarantees | Adaptive scheduling |
| Canonical IR | Persistent distributed compilation |
| Verifiable execution boundaries | Autonomous optimization agents |

Milestone boundaries are unchanged. P2 gains only what IR4 and IR6 need:
tokens in the IR, its verifier and its textual form, and `stack.check` in
lowering and the fast back end. `lub1` already checks the stack at every
function entry.
