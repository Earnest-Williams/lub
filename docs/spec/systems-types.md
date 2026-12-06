# Systems-tier types

**Status: draft for M1, 5 December 2026. The subset the
[bootstrap seed](bootstrap-subset.md) accepts is implemented there.** This
specification covers the subset of the systems tier that milestone M1
needs: scalars, pointers, views, arrays, structs and functions, with their
layout and their checked operations. The semantics here are meant to be
exact. The syntax of the forms listed in decision 7 is decided; P1 writes
the full grammar around it. [Decisions to confirm](#decisions-to-confirm)
lists which choices are decided and which Earnest has not yet confirmed.

Related specifications:
[systems-errors.md](systems-errors.md) (error unions, `try`, `errdefer`) and
[abi-x86-64.md](abi-x86-64.md) (calling convention and how values are passed).

## Principles

1. **No undefined behaviour in checked code.** Every operation outside an
   `unsafe` block either has a defined result or *traps*. A trap is
   deterministic and reports the source location; see [Traps](#traps).
2. **No implicit conversions between different types.** Integer and float
   literals take the type their context requires, if the value fits.
   Everything else is converted explicitly.
3. **Layout depends only on the target.** The same source and the same
   target produce the same sizes, alignments and offsets. No layout depends
   on the compiler's settings or on optimization.
4. **Types change meaning.** Unlike Luau's annotations, which are erased,
   systems-tier types decide representation and operations.
5. **The optimizer may remove a check only when it can prove the check
   never fails.** Removing checks is never a build setting in M1.

## Scalar types

| Type | Size and alignment (bytes) | Values |
| --- | --- | --- |
| `bool` | 1, 1 | `false` (stored as 0) or `true` (stored as 1) |
| `i8`, `i16`, `i32`, `i64` | 1, 2, 4, 8 | two's complement signed integers |
| `u8`, `u16`, `u32`, `u64` | 1, 2, 4, 8 | unsigned integers |
| `isize`, `usize` | target pointer size (8 on x86-64 and AArch64) | signed and unsigned, pointer-sized |
| `f32`, `f64` | 4, 8 | IEEE 754 binary32 and binary64 |

Storing any byte other than 0 or 1 into a `bool` is possible only in
`unsafe` code. Reading such a `bool` is undefined behaviour, and the
sanitizer profile traps on it.

### Literals

- An integer literal has no type of its own. It takes the type its
  context requires, and it is a compile-time error if the value does not
  fit that type. With no context (for example, `local n = 5`) it is `i64`.
- A float literal takes `f32` or `f64` from its context, defaulting to
  `f64`. Converting it to `f32` rounds to nearest, ties to even.
- `true` and `false` are `bool`.
- A unary `-` whose operand is an integer literal is part of the literal
  for range checking, as in Rust and Zig: `-2147483648` is a valid `i32`
  and `-128` a valid `i8`. Parenthesising the literal, `-(128)`, makes
  it an ordinary negation of a literal that must itself fit.

### Conversions

| Form | Meaning |
| --- | --- |
| `T(x)` | **Checked.** Integer to integer: traps if the value does not fit `T`. Float to integer: traps on NaN, infinity, or a value whose truncation does not fit `T`; otherwise truncates toward zero. Integer to float: rounds to nearest, ties to even. `f64` to `f32`: rounds to nearest, ties to even; overflow gives infinity. |
| `x as T` | **Modular, integers only.** Truncates or extends (sign-extending from a signed source, zero-extending from an unsigned one) and reinterprets the bits. Never traps. |
| `bitcast(T, x)` | **Same-size reinterpretation** of scalars, for example `f32` to `u32`. Never traps. Allowed outside `unsafe` because every bit pattern of the destination types listed here is valid; `bool` is excluded. |

### Integer conversions (resolved)

An explicit conversion's destination does not supply the source operand's
type. With no other context, a literal operand has the same default type
as an ordinary expression. Thus `u8(-1)` checks the value `-1` from an
`i64` expression and fails the conversion; `-1 as u8` reduces it modulo
256 and yields `255`. Likewise `i8(300)` fails at the conversion,
`i32(300)` succeeds with `300`, and `300 as i8` yields `44`.

The same operand value and destination produce the same result or checked
failure under constant evaluation and at run time. See [Traps](#traps)
for how each failure is reported.

## Operators

The systems tier uses Lua 5.4's operator set, including the bitwise
operators, regardless of the chunk's Lua version. Both operands of a binary
operator must have the same type, except shift counts (below).

### Integer arithmetic

| Operator | Meaning | Traps when |
| --- | --- | --- |
| `a + b`, `a - b`, `a * b` | exact arithmetic | the result does not fit the type |
| `a +% b`, `a -% b`, `a *% b` | wrapping (modulo 2^width) | never |
| `a // b` | floor division, as in Lua | `b == 0`; signed `MIN // -1` |
| `a % b` | floor modulo, as in Lua: the result has the sign of `b` | `b == 0` |
| `-a` | negation | signed `a == MIN`; any nonzero unsigned `a` |
| `a & b`, `a \| b`, `a ~ b`, `~a` | bitwise and, or, exclusive or, not | never |
| `a << n`, `a >> n` | shifts; `>>` is arithmetic for signed types and logical for unsigned types | `n` is negative or at least the width of `a` |

`a / b` is not defined on integers, as in Lua, where `/` is float
division. `quot(a, b)` and `rem(a, b)` are the truncating forms: round
the quotient towards zero, and give any nonzero remainder the sign of
the dividend. Both trap on zero divisors and on signed `MIN, -1`. The
floor remainder `MIN % -1` instead returns zero: it does not require the
floor quotient to fit. An emitter using an instruction that computes
quotient and remainder together must handle this floor-remainder case
without executing a trapping division. Shift counts may be any integer
type; the value is what is checked.

Checked overflow, wrapping and signed division are pinned by the
[reference outcomes](#reference-outcomes). These rules scale to every
integer width.

### Floating point

`+`, `-`, `*`, `/`, `//` (floor of the quotient) and `%` (as in Lua) follow
IEEE 754 with round-to-nearest-even. There is no fast-math mode: the
compiler never reassociates, contracts into fused multiply-add, or assumes
values are finite. Fused multiply-add is available only as the explicit
`fma(a, b, c)`. Float operations never trap.

### Comparison and logic

- `==`, `~=`, `<`, `<=`, `>`, `>=` compare scalars of the same type.
  Floats compare per IEEE 754, so `NaN ~= NaN`. Pointers support `==` and
  `~=` only. Structs, arrays and views have no `==` in M1.
- `and`, `or` and `not` take and return `bool`. **Conditions must be
  `bool`.** The ordinary tier's truthiness (anything except `nil` and
  `false` is true) does not exist in systems code, so `if n then` with an
  integer `n` is a compile-time error.

## Pointers

| Type | Meaning |
| --- | --- |
| `*T` | pointer to a `T`; never null |
| `?*T` | pointer to a `T`, or `nil` |
| `*const T` | pointer through which the `T` cannot be modified |
| `?*const T` | the nullable form |

- Dereferencing is allowed in checked code: `p.*` reads or writes the
  whole `T`. Indexing a pointer (`p[i]`) is not allowed; use a view. A
  `?*T` must be narrowed first: `if p ~= nil then` gives `*T` inside the
  branch, and `must(p)` traps on `nil`.
- `&x` takes the address of a local, a struct field or an array element.
  Taking the address of a `@packed` field is a compile-time error.
- **Only in `unsafe` blocks:** pointer arithmetic, conversion between
  pointer types, conversion between pointers and integers, and creating a
  pointer from anything other than `&`, an allocator or a view.
- A pointer to a struct accesses fields directly: `p.x` means the field `x`
  of the struct `p` points at.

**What the systems tier does and does not promise.** Checked code is free
of null dereferences, out-of-bounds access through views and arrays, type
confusion and integer overflow. It is **not** protected against using a
pointer after the memory it points at has been freed or has gone out of
scope: there is no garbage collector and no lifetime checker in the systems
tier. The sanitizer profile (roadmap, Part 3) detects use after free for
Lub's own allocators. A lifetime discipline may be added later; nothing in
this specification rules one out.

### Aliasing and provenance

- There are **no type-based aliasing rules.** Two pointers of different
  types may point at the same memory, and the optimizer must assume they
  might. Reinterpreting memory is therefore well defined in `unsafe` code
  (subject to alignment), as with C compiled with `-fno-strict-aliasing`.
- A pointer may be used only to access the object it was derived from
  (through `&`, an allocation or a view) and that object's fields and
  elements. Pointers made from integers in `unsafe` code may access
  whatever memory they address; the optimizer treats such accesses as
  possibly aliasing anything. This is deliberately conservative: precise
  provenance rules can be added later without changing the meaning of
  checked code.

## Views

A view `[]T` (or `[]const T`) is a pointer and a length (`usize`) passed
together. It refers to `#v` consecutive `T`s that it does not own.

- **Indexing is zero-based** (unlike the ordinary tier's tables): `v[i]`
  is valid for `0 <= i < #v` and traps otherwise. The index may be any
  integer type; negative values trap.
- `#v` is the length, a `usize`.
- `v:sub(lo, hi)` is the view of elements `lo` up to but not including
  `hi`. It traps unless `0 <= lo <= hi <= #v`.
- A view is made from an array (`arr:view()`), from another view, or in
  `unsafe` code from a pointer and a length (`view_from(p, n)`).
- An empty view (`#v == 0`) may have any pointer value, including one
  that must not be dereferenced; indexing it always traps.
- A `[]T` is accepted where a `[]const T` is expected. This is the only
  implicit conversion between different types; the reverse requires
  `unsafe`.

## Arrays

`[N]T` is a value holding `N` consecutive `T`s, where `N` is a
compile-time constant `usize`. Its size is `N * size(T)` and its alignment
is that of `T`. Indexing is zero-based and checked as for views. Arrays are
copied when assigned or passed by value. `[0]T` is allowed and has size 0.
An array literal `{a, b, c}` takes its type from its context and must have
exactly `N` elements; `{..zero}` is the all-zero array. An array that is
addressable (a static or a local) has the methods of a view: `arr:view()`
is the view of all its elements, with the array's constness, and
`arr:sub(lo, hi)` is `arr:view():sub(lo, hi)`.

## Structs

```lua
struct Point
  x: i32
  y: i32
end

@packed struct Header
  tag: u8
  length: u32
end
```

### Layout

- Fields are laid out **in declaration order**; the compiler never
  reorders them.
- Each field is placed at the next offset that is a multiple of its
  alignment. The struct's alignment is the largest field alignment; its
  size is rounded up to a multiple of its alignment. This matches the
  System V AMD64 and AAPCS64 rules for C structs of the same fields.
- `@packed` removes all padding and sets the struct's alignment to 1.
  Fields of a packed struct are read and written with unaligned accesses,
  and their addresses cannot be taken.
- `@align(N)` on a struct raises its alignment to `N`, a power of two at
  least its natural alignment; the size is rounded up accordingly.
- A struct with no fields is a compile-time error in M1.
- Structs may refer to themselves and to each other through pointers, in
  any order of declaration. A struct cannot contain itself by value.

### Padding and initialization

- **Constructing a struct value zero-fills its padding.** Copying a struct
  copies all of its bytes. As a result, writing a struct's bytes to a file
  is reproducible. (Padding written through `unsafe` code can still hold
  anything.)
- A struct literal names every field: `Point{x = 1, y = 2}`. A field may be
  omitted only if the literal is written `Point{x = 1, ..zero}`, meaning the
  remaining fields are zero.
- `zero(T)` is the all-zero value of any type made of scalars, nullable
  pointers, views (the empty view), arrays and structs of those. A struct containing a
  non-null `*T` has no zero value.

### Layout queries and assertions

`size(T)`, `align(T)` and `offset(T, "field")` are compile-time constants.
`static_assert(condition, "message")` fails the build if the condition is
false; it is evaluated by the IR interpreter once that exists (P3) and is
limited to these queries and literal arithmetic before then.

## Static storage

```lua
systems static buffer: [65536]u8 = {..zero}
systems static count: i64 = 0
```

`systems static` declares storage at chunk level that lives for the whole
run and that every systems function in the chunk may read and assign. Its
initializer must be a compile-time constant: a literal, `true`, `false`,
an array or struct literal of constants, or `{..zero}`. The bytes of a
static are fixed by its type and initializer, so an image containing it is
reproducible. Systems functions still cannot capture locals; statics are
not upvalues. Thread-local storage and statics shared with the ordinary
tier come later.

## Functions

```lua
systems function area(w: u32, h: u32): u64
  return u64(w) * u64(h)
end
```

- Every parameter type and the return type must be written. A function
  that returns nothing omits the return type.
- Local variables may omit their type when it follows from the initializer
  (`local total = u64(0)`). **Every local must be initialized.** Reading
  memory that has never been written is possible only in `unsafe` code.
- Parameters are immutable bindings; locals are mutable unless declared
  `local const`.
- In M1 a function returns at most one value. That value may be an
  aggregate (including an error union). When the aggregate is classified
  MEMORY the caller supplies a hidden pointer; this is still a single
  return value. Multiple distinct return values come later.
- A function type is written `fn(u32, u32): u64`. A function value is a
  code pointer and is never null; `?fn(...)` is the nullable form.
- Systems functions have no closures: they cannot capture locals.
- Recursion and forward references are allowed.
- Control flow: `if`, `while`, `repeat ... until`, numeric `for` and
  `break`, with Lua's syntax. A numeric `for` over integers computes its
  bounds once, never overflows the loop variable, and runs zero times when
  the start is past the limit. `return` must appear on every path of a
  function that returns a value.

## Strings

A string literal in systems code has type `[]const u8`. Its bytes live in
read-only data, it is **not** NUL-terminated, and its length is exact. A
NUL-terminated copy for C interfaces is a library function, not a literal
form.

## `unsafe`

`unsafe ... end` marks a block in which the operations listed above as
unsafe are allowed. An `unsafe` block does not turn off any check: integer
overflow, view bounds and the rest still trap inside it. It only permits
operations whose correctness the compiler cannot check. `@unsafe` on a
function permits them throughout the function and requires every caller to
call it from an `unsafe` block.

## Traps

A trap stops the program deterministically with a report naming the source
location and the check that failed.

- On Linux in M1, a trap attempts to report to standard error and exits
  with status 134 (see [Trap reporting](abi-x86-64.md#trap-reporting)).
- On Eidolon, the platform layer reports the trap as a sandbox failure.
- In the kernel profile (P11), a trap enters a handler the platform
  supplies.

Exhausting the stack is a trap too, never a crash or undefined behaviour.
Where it happens depends on the platform's stack limit, not on the source
alone: the same program may trap at a different recursion depth under a
different limit, but it either completes or traps.

A trap is not an error value and cannot be caught by systems code. Failures
that callers are expected to handle are errors
([systems-tier errors](systems-errors.md#recoverable-errors-and-traps)), not
traps.

If the language requires an expression's value at compile time, a checked
failure rejects that constant evaluation with the same check and source
span as the corresponding run-time trap. Opportunistic folding is not a
required constant evaluation. For ordinary executable code, an emitter
may lower a provably failing operation to an equivalent trap, but may
not turn it into a build error, trap on an unexecuted path, or move the
trap ahead of observable effects that would have occurred first.

## Example: the M1 program

```lua
--!lub

struct Point
  x: i32
  y: i32
end

static_assert(size(Point) == 8, "Point is two i32s")
static_assert(offset(Point, "y") == 4, "y follows x")

systems function sum(points: []const Point): i64
  local total = i64(0)
  local i = usize(0)
  while i < #points do
    total = total + i64(points[i].x) + i64(points[i].y)
    i = i + 1
  end
  return total
end

systems function main(): i32
  local pts: [3]Point = {
    Point{x = 1, y = 2}, Point{x = 3, y = 4}, Point{x = -5, y = 10},
  }
  if sum(pts:view()) ~= 15 then
    return 1
  end
  return 0
end
```

## Not in M1

These are deferred, not rejected: atomics and the memory model (P11),
volatile and MMIO accessors (P11), bitfields, enums, tagged and untagged
unions, generics (through staging, P3), SIMD vector types, `i128` and `u128`,
`f16`, variadic functions, multiple return values and struct equality.
Allocation is not a language feature: it belongs to the minimal systems
library, which is specified separately.

## Reference outcomes

These hand-checked results are the independent reference for the IR
interpreter, fast emitter and optimizing emitter. In the following rows,
`min32` is an `i32` binding initialized by
`-i32(2147483647) - i32(1)`. The type column is the expected type of a
successful result, not an extra input to the expression.

| Source | Result type | Outcome |
| --- | --- | --- |
| `i32(2147483647) + i32(1)` | `i32` | trap (overflow) |
| `i32(2147483647) +% i32(1)` | `i32` | `-2147483648` |
| `-min32` | `i32` | trap (overflow) |
| `min32 // i32(-1)` | `i32` | trap (overflow) |
| `min32 % i32(-1)` | `i32` | `0` |
| `quot(min32, i32(-1))` | `i32` | trap (overflow) |
| `rem(min32, i32(-1))` | `i32` | trap (overflow) |
| `i32(-7) // i32(3)` | `i32` | `-3` |
| `i32(-7) % i32(3)` | `i32` | `2` |
| `i32(-7) // i32(-3)` | `i32` | `2` |
| `i32(-7) % i32(-3)` | `i32` | `-1` |
| `quot(i32(-7), i32(3))` | `i32` | `-2` |
| `rem(i32(-7), i32(3))` | `i32` | `-1` |
| `i32(1) // i32(0)` | `i32` | trap (zero divisor) |
| `i32(1) % i32(0)` | `i32` | trap (zero divisor) |
| `quot(i32(1), i32(0))` | `i32` | trap (zero divisor) |
| `rem(i32(1), i32(0))` | `i32` | trap (zero divisor) |
| `u8(-1)` | `u8` | trap (conversion range) |
| `-1 as u8` | `u8` | `255` |
| `i8(300)` | `i8` | trap (conversion range) |
| `i32(300)` | `i32` | `300` |
| `300 as i8` | `i8` | `44` |
| `2147483647 + 1` | `i64` | `2147483648` |

For each failure, the diagnostic names the failing operation, whether it
is rejected in a required constant context or reached as a run-time
trap. To check the optimization boundary, the same failing expressions
behind a branch not taken must not trap and must not reject the build.

## Decisions to confirm

1. **Overflow traps by default,** with `+%`, `-%` and `*%` for wrapping. *(resolved; see [reference outcomes](#reference-outcomes))*
2. **No type-based aliasing rules.**
3. **Zero-based indexing for views and arrays,** while ordinary-tier tables
   stay one-based. Views are memory offsets, and kernel code depends on
   that; the difference is visible at the boundary between the tiers.
   *(decided)*
4. **`//` and `%` follow Lua** (floor division, the remainder takes the
   divisor's sign), with C's truncating forms as `quot` and `rem`. *(resolved)*
5. **Pointers are dereferenceable in checked code** without a lifetime
   checker: the systems tier promises bounds, null and type safety, not
   freedom from use after free.
6. **Conditions must be `bool`.** *(decided)*
7. **The syntax** `systems function`, `struct ... end`, `*T`, `?*T`, `[]T`,
   `[N]T`, `name: T` annotations and `unsafe ... end`. *(decided)* The
   error-union syntax is decided separately, in
   [systems-errors.md](systems-errors.md#decisions-to-confirm).
8. **Static storage** is `systems static name: T = constant`, with
   constant initializers only. Added for the
   [bootstrap subset](bootstrap-subset.md), whose compiler keeps its
   tables in statics. *(decided)*
9. **A minus sign applied directly to an integer literal** belongs to the
   literal for range checking. *(decided)*
10. **`[]T` converts implicitly to `[]const T`,** and nothing else
    converts implicitly. *(decided)*
