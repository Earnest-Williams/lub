# Lub IR

**Status: proposed P2/P3 specification, 18 December 2026. Not
implemented.** `lub1` lowers the checked tree straight to x86-64 and has no
IR. This specification fixes the IR that roadmap decision 2 names: the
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

## Decisions for Earnest

The rest of this document follows these recommendations. Approving it
settles them for the first implementation only.

| Decide | Recommendation |
| --- | --- |
| Form | SSA with **block parameters** (no φ instructions), as decision 2 says. Every value is defined once; a block's parameters receive the arguments of the branches into it. Critical edges are allowed; the back end splits them. |
| Where aggregates live | **Not in SSA values.** Structs, arrays and error unions live in memory slots; SSA values are scalars, pointers and views only. Aggregate copies are an explicit `copy` instruction. This keeps every pass and the interpreter free of aggregate registers, and matches how System V passes them anyway. A scalar-replacement pass in the optimizing back end (P9) may promote slots. |
| Checks | **Each check is an instruction with its trap kind and source span** (`add.chk`, `index.chk`, …), never a branch the front end builds by hand. A check that is proved never to fail may be rewritten to its unchecked form only by a pass that records why (systems-types principle 5). |
| Effects and ordering | **Effectful instructions are totally ordered within a block** by their position; pure instructions float. No memory tokens in version 1. Alias analysis, when it arrives, follows the no-type-based-aliasing rule and treats integer-derived pointers as aliasing anything. |
| Calling conventions | A call names its convention: `sysv` (the only one in M1) or `lub` (reserved for the measured internal convention). Calls carry the callee's effect set (see [the library profile](library-profile.md#effects)). |
| Traps and stack exhaustion | `trap` is a terminator with a kind and span. Stack exhaustion is a platform trap the back end arranges; the IR does not model it. |
| Guards and deoptimization | Reserve the `guard` instruction and the deoptimization-state record now; reject both in systems functions. Specify them fully in P9. |
| Polls | An explicit `poll` instruction at function entry and on continuing back edges ([decision 0003](../decisions/0003-polls-count-down.md)). The front end inserts them; `@nopoll` functions have none, and the verifier checks both. |
| Textual form | A line-oriented form, printed and parsed exactly, used in tests and diagnostics. Printing then parsing then printing is byte-identical. It is not an interchange format and carries no compatibility promise. |
| Verifier | Run after lowering and after every pass in checked builds; always run on IR from staging before it is interpreted or emitted. A verifier failure is a compiler bug, reported with the pass that produced it. |
| Identity | A function's IR is not its revision. The revision is a hash of the checked tree (decision 7); the IR's printed form is hashed only for cache keys of compiled output. |

## Structure

A **module** holds, in order: target and profile (`x86_64-linux`,
`x86_64-eidolon`, hardware profile `scalar` or `avx2`), record types,
statics, string constants and functions. Order is deterministic: the
order of first declaration in the source.

A **function** has a name (its identity, decision 7), a signature, a
calling convention, attributes (`@nopoll`, `@noalloc`, `@unsafe`), a list
of stack slots and a list of blocks. The first block is the entry; its
parameters are the function's parameters.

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

Signedness is part of the integer type, because the checked operations
differ (`>>`, `//`, `%`, overflow, conversions). Integer values do not
carry undefined upper bits: an `i8` value is the integer, and the back
end extends as the ABI requires.

Record types are declared once per module with their computed layout
(size, alignment, field offsets). The IR never recomputes layout; the
verifier checks that a declared layout matches systems-types.md.

## Instructions

Each instruction is `%name = op.type operands [, attributes]` or a bare
effect. Operands are SSA names, block parameters or literal constants of
the instruction's type.

### Constants and arithmetic

| Instruction | Meaning |
| --- | --- |
| `const.T k` | constant; floats as exact hexadecimal |
| `add.chk`, `sub.chk`, `mul.chk` | exact arithmetic; traps `overflow` |
| `add.wrap`, `sub.wrap`, `mul.wrap` | the `+%` family |
| `fdiv.chk`, `fmod.chk` | Lua floor division and remainder; trap `zero-divisor`, and `overflow` on signed `MIN // -1` |
| `quot.chk`, `rem.chk` | truncating forms; same traps as systems-types.md |
| `neg.chk` | traps on signed `MIN` and nonzero unsigned |
| `and`, `or`, `xor`, `not` | bitwise |
| `shl.chk`, `shr.chk` | traps `shift-count`; `shr` is arithmetic for signed types |
| `fadd`, `fsub`, `fmul`, `fdivf`, `ffloordiv`, `ffmod`, `fneg`, `fma` | IEEE, round to nearest even, never reassociated or contracted |
| `cmp.eq` … `cmp.ge` | integer and pointer comparisons (pointers: `eq`, `ne` only) |
| `fcmp.oeq`, `fcmp.une`, `fcmp.olt`, … | ordered and unordered float comparisons, so `NaN ~= NaN` is `fcmp.une` |
| `select` | `%r = select.T %c, %a, %b`; pure |

### Conversions

| Instruction | Meaning |
| --- | --- |
| `conv.chk T` | `T(x)`: traps `conversion-range` (integers) or `conversion-float` (NaN, infinity, out of range) |
| `trunc`, `sext`, `zext` | `x as T` for integers |
| `bitcast T` | same-size reinterpretation; not to or from `i1` |
| `itof`, `ftof` | rounding conversions, never trap |

### Memory

| Instruction | Meaning |
| --- | --- |
| `slot.addr s` | address of stack slot `s` (each slot has a size, alignment and an optional source name for debug information) |
| `static.addr g` | address of a static |
| `field.addr %p, R, "f"` | `%p + offset(R, f)`; the verifier checks `R` has `f` |
| `index.chk %v, %i, T` | address of element `i` of view `%v` holding `T`s; traps `bounds` unless `0 <= i < len` |
| `sub.chk %v, %lo, %hi` | the view `lo..hi`; traps `bounds` |
| `load.T %p [, align N] [, packed]` | read a `T`; `bool` loads check nothing in checked code |
| `store.T %p, %v [, align N] [, packed]` | write a `T` |
| `copy %dst, %src, R` | copy all bytes of a record or array type, padding included |
| `zero %dst, R` | fill with zero bytes |
| `nonnull.chk %p` | `must(p)`: traps `nil` |
| `ptr.int`, `int.ptr`, `ptr.add` | only in `unsafe` regions; carry the attribute `unsafe` and the verifier rejects them elsewhere |

Loads and stores are effects. `align` defaults to the type's natural
alignment; `packed` permits an unaligned access.

### Calls and control

| Instruction | Meaning |
| --- | --- |
| `call conv @f(args) [-> T]` | direct call |
| `call.indirect conv %fp : fn(T...): R (args)` | call through a function value; the signature is part of the instruction |
| `func.addr @f` | a function value |
| `poll` | the countdown poll (decision 0003); an effect |
| `br ^b(args)` | terminator |
| `cbr %c, ^t(args), ^f(args)` | terminator |
| `switch.T %x, ^default(args), [k: ^b(args)]...` | terminator, for error-union tags and dense `if` chains |
| `ret [%v]` | terminator; aggregate results go through the hidden result pointer, which is an ordinary first parameter in the IR |
| `trap kind, span` | terminator; no successor |
| `unreachable` | terminator after a call that never returns; reaching it is a compiler bug |

Error unions are records `{tag: u16, payload}` in slots (layout as
abi-x86-64.md). `try` lowers to a tag load, `switch` and a branch to the
function's error exit, which runs the active `errdefer` blocks before
returning the tag. `defer` lowers to explicit copies of the cleanup code
on every exit edge; the front end, not the IR, decides which cleanups are
active on which edge.

### Reserved for the dynamic tier

`guard kind, %c, deopt ^state` and the `deopt` record (resume position,
how to rebuild each live interpreter value, whether the effect at that
point has happened, decision 2) are reserved names. Version 1 of the
verifier rejects them in every function.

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
   carry a signature equal to the function value's type.
7. A function with a result returns on every path, or reaches `trap` or
   `unreachable`.
8. `poll` appears at entry and on every continuing back edge of a
   function without `@nopoll`, and nowhere in one with it; a `@nopoll`
   function calls only `@nopoll` callees.
9. `v256` values appear only under the `avx2` profile, never in slots,
   arguments or results, and are not live across calls (as `lub1` checks
   today).
10. No `guard` or `deopt` record (version 1).

## Textual form

```
module x86_64-linux profile scalar

record Point size 8 align 4 { x: i32 @0, y: i32 @4 }

func @sum(%points: view) -> i64 sysv {
^entry(%points: view):
  poll
  %n = view.len %points
  br ^head(const.i64 0, const.u64 0)
^head(%total: i64, %i: u64):
  %more = cmp.lt.u64 %i, %n
  cbr %more, ^body, ^done
^body:
  %p = index.chk %points, %i, Point          ; span 12:21-12:30
  %xp = field.addr %p, Point, "x"
  %x = load.i32 %xp
  %x64 = sext.i64 %x
  %t1 = add.chk.i64 %total, %x64              ; span 12:13-12:31
  %yp = field.addr %p, Point, "y"
  %y = load.i32 %yp
  %y64 = sext.i64 %y
  %t2 = add.chk.i64 %t1, %y64
  %i1 = add.chk.u64 %i, const.u64 1
  poll
  br ^head(%t2, %i1)
^done:
  ret %total
}
```

The printer is canonical: names are renumbered in definition order,
attributes are printed in a fixed order, spans as `line:col-line:col` of
the chunk. A parser for this form is part of the test tools.

## The IR interpreter (P3)

The interpreter runs verified IR with the meaning above. Every check
traps exactly as compiled code does, with the same kind and span, so the
[reference outcomes](systems-types.md#reference-outcomes) are its tests as
well as the back end's. It counts executed instructions and allocated
bytes against the budgets in [staging.md](staging.md#budgets-and-repeatability);
`poll` decrements the instruction budget like any other instruction. It
has no clock, entropy or undeclared input. Stack slots live in an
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

## Not in version 1

SIMD types other than `v256`; atomics and fences (P11); volatile and MMIO
accesses (P11); exceptions or landing pads (errors are values); guards and
deoptimization; the internal calling convention; inlining metadata.

## Exit

P2's IR work is done when `lub` lowers the M1 programs and the hand-checked
corpus to this IR, the verifier accepts them, the textual form round-trips
byte for byte, and the fast back end built on it reproduces `lub1`'s test
results. P3 adds the interpreter and runs the reference outcomes on it.
