# Lub IR

**Status: P2/P3 specification, decided 20 December 2026. Partially
implemented.** See [the native P2 path](../p2-native.md) for coverage,
inspection commands and the remaining differences. This specification fixes the IR that roadmap decision 2 names: the
form between the checked tree and every code generator, the input of the
verifier, the format the IR interpreter (P3) runs, and a textual form for
tests. It starts with the systems tier. The ordinary tier's guards and
deoptimization states are reserved here, so that P9 and P10 add
instructions, not a second IR.

Related specifications: [systems-types.md](systems-types.md) (the meaning
every operation below must keep), [systems-errors.md](systems-errors.md)
(error unions, `try`, `errdefer`), [abi-x86-64.md](abi-x86-64.md) (what a
call lowers to), [staging.md](staging.md) (which runs this IR at compile
time) and [bytecode.md](bytecode.md) (the ordinary tier's separate,
interpreted format).

## Decisions

Earnest settled these on 20 December 2026
([decision 0004](../decisions/0004-ir-and-library-profile.md), which also
records the architectural intent behind them). They bind the first
implementation. Where this document says **intent**, it records a
direction later work must keep possible, not a version 1 requirement.

| # | Decision | Settled |
| --- | --- | --- |
| IR1 | Form | SSA with **block parameters** (no φ instructions), as roadmap decision 2 says. Every value is defined once; a block's parameters receive the arguments of the branches into it, and those arguments belong to the edge. Critical edges are allowed; the back end splits them. Block parameters may carry any IR value, effect tokens included, so later runtime and deoptimization state needs no new mechanism. |
| IR2 | Where aggregates live | **Not in SSA values in version 1.** Structs, arrays and error unions live in memory slots; SSA values are scalars, pointers, views and effect tokens. Aggregate copies are an explicit `copy`. This is a decision about the initial representation and lowering only: an optimizing pass may replace aggregates by scalars, promote slots to values and remove copies. A slot records whether its address is **observable** (taken by the program and possibly escaping) or a **temporary** the compiler created, and passes keep that distinction. |
| IR3 | Checks | **Each check is an instruction with its trap kind and source span** (`add.chk`, `index.chk`, …), never a branch the front end builds by hand. A check may be rewritten to its unchecked form or deleted only by a pass that records it in the function's [check log](#the-check-log) (systems-types principle 5). |
| IR4 | Effects and ordering | **Explicit effect tokens** ([below](#effect-tokens)). Every instruction with an effect, every instruction that may trap, every call, every `poll` and every `stack.check` consumes the current token and produces the next. Pure instructions that cannot trap take none and move freely within their data dependencies. Version 1 has one token per path. Alias analysis, when it arrives, follows the no-type-based-aliasing rule and treats integer-derived pointers as aliasing anything. |
| IR5 | Calling conventions | A call names its convention: `sysv` (the only one in M1) or `lub` (reserved for a measured internal convention). Calls carry the callee's effect set ([library profile](library-profile.md#effects)). A function value's type carries its convention, so an indirect call is verified against it. The convention is the physical ABI; the logical signature is separate from it. |
| IR6 | Traps and stack exhaustion | `trap` is a terminator with a kind and span. **Stack capacity is explicit:** every function's entry has a `stack.check` ([below](#stack-capacity)) whose failure is the trap kind `stack`, unless the check log records why it was removed. |
| IR7 | Guards and deoptimization | Reserve the `guard` instruction and the deoptimization-state record now; reject both in systems functions. Specify them fully in P9. Version 1 must not discard what P9 will need ([intent](#intent-for-later-phases)). |
| IR8 | Polls | An explicit `poll` at function entry and on continuing back edges ([decision 0003](../decisions/0003-polls-count-down.md)). The front end inserts them; `@nopoll` functions have none, and the verifier checks both. `@nopoll` does not remove `stack.check`. |
| IR9 | Textual form | A line-oriented form, printed and parsed exactly. Printing, parsing and printing again is byte-identical. It is used in tests and diagnostics; it is not an interchange format and carries no compatibility promise. |
| IR10 | Verifier | Run after lowering and after every pass in checked builds. **Always run, in every build, at a trust boundary:** IR from staging, and any IR the compiler did not produce in the same run from source it checked. A verifier failure on IR the compiler produced is a compiler bug, reported with the pass that produced it. |
| IR11 | Identity | Three identities, kept apart ([below](#identity)): the source identity, the **semantic revision** (a hash of the checked tree, decision 7) and the **compilation identity** of one compiled implementation. The IR's printed form is hashed only into the last. |

## Structure

A **module** holds, in order: target and profile (`x86_64-linux`,
`x86_64-eidolon`, hardware profile `scalar` or `avx2`), record types,
statics, string constants and functions. Order is deterministic: the
order of first declaration in the source.

A **function** has a name (its identity, decision 7), a signature, a
calling convention, attributes (`@nopoll`, `@noalloc`, `@unsafe`), a list
of stack slots, a list of blocks and a [check log](#the-check-log). The
first block is the entry; its first parameter is the initial effect token
and the rest are the function's parameters.

A **block** has a label, typed parameters, a sequence of instructions and
exactly one terminator.

## Types

| IR type | Source types |
| --- | --- |
| `i1` | `bool` (stored as one byte; `i1` only in values) |
| `i8`, `i16`, `i32`, `i64` | the signed integers; `isize` is `i64` on x86-64 |
| `u8`, `u16`, `u32`, `u64` | the unsigned integers; `usize` is `u64` on x86-64 |
| `f32`, `f64` | IEEE floats |
| `ptr` | `*T`, `?*T`, `*const T`, function values. The pointee type is not part of the IR type; each load and store names the type it accesses. Nullability and constness are checked by the front end and recorded only as attributes on loads for the verifier. |
| `view` | `[]T` and `[]const T`: a pointer and a `u64` length. `view.ptr` and `view.len` take it apart; `view.make` builds one. |
| `v256` | `x86_64.avx2.v256`, only under the `avx2` profile |
| `eff` | an [effect token](#effect-tokens); no source type, no runtime representation |

Signedness is part of the integer type, because the checked operations
differ (`>>`, `//`, `%`, overflow, conversions). Integer values do not
carry undefined upper bits: an `i8` value is the integer, and the back
end extends as the ABI requires.

Record types are declared once per module with their computed layout
(size, alignment, field offsets). The IR never recomputes layout; the
verifier checks that a declared layout matches systems-types.md.

## Instructions

Each instruction is `%name = op.type operands [, attributes]`. An
instruction that takes a token writes it first and defines the next token
last: `%x, %e2 = load.i32 %e1, %p`. Operands are SSA names, block
parameters or literal constants of the instruction's type. In the tables
below, **T** marks an instruction that takes and produces a token.

### Constants and arithmetic

| Instruction | Meaning |
| --- | --- |
| `const.T k` | constant; floats as exact hexadecimal |
| `add.chk`, `sub.chk`, `mul.chk` | **T** exact arithmetic; traps `overflow` |
| `add.wrap`, `sub.wrap`, `mul.wrap` | the `+%` family |
| `fdiv.chk`, `fmod.chk` | **T** Lua floor division and remainder; trap `zero-divisor`, and `overflow` on signed `MIN // -1` |
| `quot.chk`, `rem.chk` | **T** truncating forms; same traps as systems-types.md |
| `neg.chk` | **T** traps on signed `MIN` and nonzero unsigned |
| `and`, `or`, `xor`, `not` | bitwise |
| `shl.chk`, `shr.chk` | **T** traps `shift-count`; `shr` is arithmetic for signed types |
| `fadd`, `fsub`, `fmul`, `fdivf`, `ffloordiv`, `ffmod`, `fneg`, `fma` | IEEE, round to nearest even, never reassociated or contracted |
| `cmp.eq` … `cmp.ge` | integer and pointer comparisons (pointers: `eq`, `ne` only) |
| `fcmp.oeq`, `fcmp.une`, `fcmp.olt`, … | ordered and unordered float comparisons, so `NaN ~= NaN` is `fcmp.une` |
| `select` | `%r = select.T %c, %a, %b`; pure |

### Conversions

| Instruction | Meaning |
| --- | --- |
| `conv.chk T` | **T** `T(x)`: traps `conversion-range` (integers) or `conversion-float` (NaN, infinity, out of range) |
| `trunc`, `sext`, `zext` | `x as T` for integers |
| `bitcast T` | same-size reinterpretation; not to or from `i1` |
| `itof`, `ftof` | rounding conversions, never trap |

### Memory

| Instruction | Meaning |
| --- | --- |
| `slot.addr s` | address of stack slot `s` (each slot has a size, alignment and an optional source name for debug information) |
| `static.addr g` | address of a static |
| `field.addr %p, R, "f"` | `%p + offset(R, f)`; the verifier checks `R` has `f` |
| `index.chk %v, %i, T` | **T** address of element `i` of view `%v` holding `T`s; traps `bounds` unless `0 <= i < len` |
| `sub.chk %v, %lo, %hi` | **T** the view `lo..hi`; traps `bounds` |
| `load.T %p [, align N] [, packed]` | **T** read a `T`; `bool` loads check nothing in checked code |
| `store.T %p, %v [, align N] [, packed]` | **T** write a `T` |
| `copy %dst, %src, R` | **T** copy all bytes of a record or array type, padding included |
| `zero %dst, R` | **T** fill with zero bytes |
| `nonnull.chk %p` | **T** `must(p)`: traps `nil` |
| `ptr.int`, `int.ptr`, `ptr.add` | only in `unsafe` regions; carry the attribute `unsafe` and the verifier rejects them elsewhere |

`align` defaults to the type's natural alignment; `packed` permits an
unaligned access. `ptr.int`, `int.ptr` and `ptr.add` cannot trap and take
no token, but a pointer made by `int.ptr` may alias anything.

### Calls and control

| Instruction | Meaning |
| --- | --- |
| `call conv @f(args) [-> T]` | **T** direct call |
| `call.indirect conv %fp : fn(T...): R (args)` | **T** call through a function value; the signature and convention are part of the instruction |
| `func.addr @f` | a function value |
| `poll` | **T** the countdown poll (decision 0003) |
| `stack.check frame` | **T** [stack capacity](#stack-capacity) for this function's frame; traps `stack` |
| `stack.check.foreign bytes` | **T** stack capacity for the next potentially foreign call; traps `stack` |
| `br ^b(args)` | terminator |
| `cbr %c, ^t(args), ^f(args)` | terminator |
| `switch.T %x, ^default(args), [k: ^b(args)]...` | terminator, for error-union tags and dense `if` chains |
| `ret %e [, %v]` | terminator; consumes the final token; aggregate results go through the hidden result pointer, which is an ordinary first parameter in the IR |
| `trap %e, kind, span` | terminator; consumes the final token; no successor |
| `unreachable` | terminator after a call that never returns; reaching it is a compiler bug |

M1 error unions are records `{tag: u32, payload}` in slots (layout as
abi-x86-64.md). `try` lowers to a tag load, `switch` and a branch to the
function's error exit, which runs the active `errdefer` blocks before
returning the tag. `defer` lowers to explicit copies of the cleanup code
on every exit edge; the front end, not the IR, decides which cleanups are
active on which edge.

### Reserved for the dynamic tier

`guard kind, %c, deopt ^state` and the `deopt` record (resume position,
how to rebuild each live interpreter value, whether the effect at that
point has happened, decision 2) are reserved names. Version 1 of the
verifier rejects them in every function. A `guard` will take a token, and
a `deopt` record will name the token at its position: that is how it says
which effects have already happened.

## Effect tokens

An effect token (`eff`) stands for everything the program has done so
far that can be observed: memory it wrote, calls it made, polls it
passed, and whether it has trapped. Tokens are a compile-time dependency.
They have no runtime representation, occupy no register and generate no
instruction. In particular a token is **not** a memory fence and implies
nothing about other threads; atomics and fences (P11) need their own
memory-model rules.

Version 1 rules:

1. The entry block's first parameter is the initial token.
2. **Every block has exactly one `eff` parameter, first.** Every branch
   passes a token to its target. A terminator with several successors
   may pass the same token to each, since only one edge is taken.
3. Instructions marked **T** above, `poll`, `stack.check` and every call
   consume the current token and define the next. Pure instructions that
   cannot trap take no token.
4. **Tokens are linear.** In a block, each token is consumed exactly
   once, by the next instruction that takes one or by the terminator; no
   token is dropped, duplicated or used after a later one exists. `ret`
   and `trap` consume the last token. `unreachable` takes none, because
   the call before it never returns.
5. A call carries the token whatever its effect set. Version 1 gives every
   call a token, because every function may trap unless proved otherwise.
6. The interpreter and the fast back end may simply execute instructions
   in written order; tokens matter only to passes that move, merge or
   delete instructions.
7. A pass may remove an instruction from the token chain only by
   recording why in the check log: a check proved never to fail, a call
   proved pure and unable to trap. Holding the same handle value proves
   nothing about authority: an operation on a handle is never merged with,
   reused from or moved past another effectful operation on the strength
   of the handle being unchanged, because revocation may fall between
   them ([library profile](library-profile.md#revocation)).

Effect tokens and effect *sets* are different things. A function's effect
set ([library profile](library-profile.md#effects)) says what the
function may do; tokens order the individual operations inside a
function. Each is recorded, and neither is derived from the other.

**Intent.** A later version may split the single token into independent
**domains** (stack-private memory, one arena, shared memory, external
I/O, runtime state, one capability's operations) where independence is
proved, so that work on two arenas is unordered. The name `eff` is kept
for the single conservative domain; domain names and the rules for
splitting and joining them are not specified.

## Stack capacity

Stack exhaustion is a defined trap, kind `stack`, raised before a
function's frame is used. `lub1` and the assembly seed already compare
`%rsp` with a limit in `%r15` at every function entry
([bootstrap subset](bootstrap-subset.md)); the IR makes that check an
instruction so that every engine has it.

- **The instruction.** `%e1 = stack.check %e0, frame` is the first
  instruction of every function's entry block, before `poll`. `frame` is
  symbolic until the back end lays out the frame; the back end replaces
  it with the frame's full size, including saved registers, spills,
  alignment and outgoing arguments, and validates that figure itself.
- **When it is checked.** Before any byte of the new frame is written.
  The limit the runtime provides leaves headroom for what a call writes
  before the check (the return address and the saved frame pointer on
  x86-64) and for the trap path, so the trap path can run when the
  ordinary stack is exhausted. `abi-x86-64.md` fixes the headroom and
  where the limit is kept, with the first back end that emits this
  instruction.
- **The limit belongs to the execution context**, not to the language:
  the runtime sets it per thread, task or fibre from that context's stack
  budget, and the platform decides what a `stack` trap ends (a task, an
  isolate, a compile-time evaluation, or for kernel code something
  stricter).
- **`@nopoll` keeps it.** A function that cannot be interrupted still
  uses stack.
- **Removal.** A pass or the back end may delete or merge checks where it
  proves the space is already ensured: a leaf frame within the headroom,
  an inlined callee covered by its caller's check, a tail call reusing
  its frame, or several calls covered by one larger check. Each removal
  is recorded in the check log. The verifier accepts a function whose
  entry has no `stack.check` only if the log records its removal.
- **Dynamic stack allocation**, if added later, takes its own capacity
  check before the space is used.
- **Foreign calls.** A Lub frame check covers the caller's own needs.
  A potentially foreign call requires a preceding `stack.check.foreign`
  with the reserve from [the ABI](abi-x86-64.md#stack-red-zone-and-alignment).
  In M1, every indirect SysV call is potentially foreign. The check
  follows argument evaluation and is adjacent to the call in the effect
  chain.
- **Guard pages** may sit below the limit as a second line of defence;
  they do not replace the check.
- **Physical capacity, not recursion depth.** Equivalent programs use
  different amounts of stack under different engines and optimization
  levels, so the point where `stack` traps may differ between them. That
  difference is permitted. If identical failure points are ever required,
  a separate logical frame budget will be specified as its own
  instruction; `stack.check` is not it.

Version 1 does not implement growable or segmented stacks, recovery from
a `stack` trap within the same task, or moving a stack between contexts.
The contract above leaves each of them possible.

## The check log

Each function carries a log of every check, token link and `stack.check`
a pass removed or relaxed. An entry records the check's kind and original
source span, the pass, and the justification with the facts it rests on,
for example:

```
check-log index.chk span 47:12-47:20 pass loop-range
  reason "induction variable proven within view extent" assumes "%n == view.len %v"
```

The log is printed with the function in the textual form and is carried
into compiled output's debug information, so that a question like "why
did this bounds check disappear?" has an answer. It is not a proof
object, and nothing checks the justification; the verifier checks only
that a missing `stack.check` has an entry.

## Verifier

The verifier checks, at least:

1. Every block ends in exactly one terminator, and terminators appear
   only last.
2. SSA: every value is defined once and its definition dominates each
   use; block arguments match their targets' parameter types and count.
3. Every instruction's operand types match its declared type; integer
   operations do not mix signedness or width, except shift counts.
4. Every `field.addr` names a field of its record; declared layouts match
   systems-types.md; `packed` appears only for packed fields, and no
   pointer to a packed field escapes except through a `packed` access.
5. `unsafe` instructions appear only in functions or regions marked
   `unsafe`; `@unsafe` callees are called only from such regions.
6. Calls agree with the callee's signature and convention; indirect calls
   carry a signature and convention equal to the function value's type.
7. A function with a result returns on every path, or reaches `trap` or
   `unreachable`.
8. `poll` appears at entry and on every continuing back edge of a
   function without `@nopoll`, and nowhere in one with it; a `@nopoll`
   function calls only `@nopoll` callees.
9. `v256` values appear only under the `avx2` profile, never in slots,
   arguments or results, and are not live across calls (as `lub1` checks
   today).
10. No `guard` or `deopt` record (version 1).
11. **Tokens** follow the [effect-token rules](#effect-tokens): one `eff`
    parameter per block, first; every instruction that needs a token has
    one; each token is consumed exactly once in its block; `ret` and
    `trap` consume the last token; and no `eff` value is stored, compared,
    passed to a call as an argument or returned.
12. **Stack capacity:** the entry block begins with `stack.check`, in
    `@nopoll` functions too, unless the check log records its removal;
    every potentially foreign call is preceded by its foreign-reserve check.

Rule 8 checks back edges as the front end produced them. **Intent:** once
passes can create irreducible control flow, the verifier should instead
prove that no cycle in the control-flow graph avoids a `poll`, and that
unrolling, vectorization and inlining keep the polling interval within
what decision 0003's allowance assumes. **Intent:** a `@nopoll` function
should eventually be shown not to recurse without bound, loop without
bound, block or call a runtime service that suspends, so that `@nopoll`
is a constrained contract for interrupt-sensitive code and never a way
around resource enforcement in untrusted code. Neither is required in
version 1.

## Textual form

```
module x86_64-linux profile scalar

record Point size 8 align 4 { x: i32 @0, y: i32 @4 }

func @sum(%points: view) -> i64 sysv {
^entry(%e0: eff, %points: view):
  %e1 = stack.check %e0, frame
  %e2 = poll %e1
  %n = view.len %points
  br ^head(%e2, const.i64 0, const.u64 0)
^head(%e3: eff, %total: i64, %i: u64):
  %more = cmp.lt.u64 %i, %n
  cbr %more, ^body(%e3), ^done(%e3)
^body(%e4: eff):
  %p, %e5 = index.chk %e4, %points, %i, Point     ; span 12:21-12:30
  %xp = field.addr %p, Point, "x"
  %x, %e6 = load.i32 %e5, %xp
  %x64 = sext.i64 %x
  %t1, %e7 = add.chk.i64 %e6, %total, %x64        ; span 12:13-12:31
  %yp = field.addr %p, Point, "y"
  %y, %e8 = load.i32 %e7, %yp
  %y64 = sext.i64 %y
  %t2, %e9 = add.chk.i64 %e8, %t1, %y64
  %i1, %e10 = add.chk.u64 %e9, %i, const.u64 1
  %e11 = poll %e10
  br ^head(%e11, %t2, %i1)
^done(%e12: eff):
  ret %e12, %total
}
```

The printer is canonical: names are renumbered in definition order,
blocks are printed in a fixed order (entry, then reverse postorder),
every value's type is printed where it is defined, attributes are printed
in a fixed order, spans as `line:col-line:col` of the chunk, and the check
log after the blocks. A parser for this form is part of the test tools.

**Intent:** the compiler driver exposes each stage separately: emit IR,
emit it after a named pass, verify a file of IR, interpret it, and print
the check log as an explanation of removed checks. The option names are
not fixed here.

## The IR interpreter (P3)

The interpreter runs verified IR with the meaning above. Every check
traps exactly as compiled code does, with the same kind and span, so the
[reference outcomes](systems-types.md#reference-outcomes) are its tests as
well as the back end's. It counts executed instructions and allocated
bytes against the budgets in [staging.md](staging.md#budgets-and-repeatability);
`poll` decrements the instruction budget like any other instruction.
Frames live in an interpreter-owned frame array, and `stack.check`
compares the frame's size with what is left of it and traps `stack`; the
point where that happens need not match compiled code. Tokens are
ignored: instructions run in written order. It has no clock, entropy or
undeclared input. Stack slots live in an
interpreter-owned arena; pointers are (arena, offset) pairs so that a
pointer escaping a frame is detected as a use after return, which compiled
code does not promise.

## Lowering from the systems tier

- Locals whose address is never taken, and that hold a scalar, pointer or
  view, become SSA values (block parameters at joins). Every other local
  becomes a slot.
- Struct literals lower to `zero` then field stores, so padding is zero.
- `a and b`, `a or b` lower to branches.
- A numeric `for` lowers to a pre-computed trip count, so the loop
  variable never overflows (systems-types.md).
- String literals become module constants with `view.make`.
- Every function's entry gets `stack.check` then `poll` (or only
  `stack.check` under `@nopoll`), and the token is threaded through every
  block in source order.
- Slots for locals whose address is taken are marked observable; slots
  the lowering creates (call results, aggregate temporaries) are marked
  temporary.

## Not in version 1

SIMD types other than `v256`; atomics and fences (P11); volatile and MMIO
accesses (P11); exceptions or landing pads (errors are values); guards and
deoptimization; the internal calling convention; inlining metadata;
effect domains; growable stacks; a logical recursion budget.

## Identity

| Identity | What it names | Hash of |
| --- | --- | --- |
| Source | the original source material | the chunk's bytes |
| Semantic revision | the checked meaning of one function (decision 7) | its checked tree with resolved types, effects, declarations, compile-time inputs and the semantic revisions it depends on |
| Compilation | one compiled implementation | the semantic revision, the compiler and IR versions, target and processor features, calling convention, optimization settings, runtime ABI, the compilation identities of what it inlined, and code-generation options |

Compiling the same revision with the fast back end and with the
optimizing one gives two compilation identities and one semantic
revision. Live replacement, persistent execution and JIT tiers depend on
that separation.

## Intent for later phases

None of this is a version 1 requirement. Version 1 must not make any of it
harder.

- **Deoptimization (P9).** Rebuilding an execution state needs source
  variables, logical frames including inlined ones, live values,
  materialized aggregates, the resume position, runtime state and **which
  effects have already happened**, so that resuming never repeats a
  completed external operation. Lowering keeps source names on slots and
  values, tokens mark effect order, and IR2's observable and temporary
  slots tell which aggregates must be materialized.
- **Calling conventions.** Nothing in the IR assumes System V or x86-64
  beyond the convention named on each call. Later conventions may include
  a Lub-native one, other processors, runtime-managed and coroutine
  transitions, JIT transitions and kernel entry.
- **Differential testing.** The interpreter, the fast back end, the
  optimizing back end, the compile-time evaluator and any JIT implement
  one semantics. Observable differences are allowed only where a
  specification says so (the `stack` trap point is one); differential
  tests between engines are part of compiler development.

## Exit

P2's IR work is done when `lub` lowers the M1 programs and the hand-checked
corpus to this IR, tokens and `stack.check` included, the verifier accepts
them and rejects hand-made IR that breaks each token and stack rule, the
textual form round-trips byte for byte, and the fast back end built on it
reproduces `lub1`'s test results, `stack exhausted` included. P3 adds the interpreter and runs the reference outcomes on it.
