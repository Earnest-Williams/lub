# Systems-tier types

**Status: draft for M1, 5 December 2026. The subset the
[bootstrap seed](bootstrap-subset.md) accepts is implemented there; since
18 December 2026 `lub1` also implements the integer types, pointers,
arrays, views and function values below ([What `lub1`
implements](#what-lub1-implements)).** This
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
- The other operand of an arithmetic, bitwise or comparison operator is
  context, on either side: with `x: u64`, both `x % 10 + 48` and
  `48 + x % 10` are `u64`, and `u8(48 + x % 10)` converts a `u64`. A shift
  count is not context for the shifted value. Two literals that meet with
  no other context are both `i64`, so `2 * 3 + x` is refused where
  `x + 2 * 3` is a `u64`. *(`lub1` rule, 22 December 2026; the general
  rule for constant expressions comes with the full checker.)*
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

These checked scalar operations, comparisons and conversions have the same
semantics regardless of the caller's floating-point environment, including
rounding mode, exception masks and flush-to-zero or denormals-are-zero
settings. Subnormals are supported. Hardware floating-point exceptions
must not replace defined results or the specified checked conversion
traps. Floating-point exception status flags are not part of the scalar
language contract; explicitly target-specific intrinsics have their own
specified semantics.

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
- Narrowing applies to a local (or parameter) named alone on the left of
  `~= nil`, as the whole condition of an `if` or `elseif` arm, and only
  inside that arm. It does not apply to a local whose address is taken
  anywhere in the function, since a write through that address could
  store `nil` inside the arm. `?fn(...)` values narrow the same way.
- `&x` takes the address of a local, a struct field or an array element.
  Taking the address of a `@packed` field is a compile-time error. The
  pointer is `*const T` when the place cannot be written: a parameter (a
  parameter is an immutable binding), something reached through a
  `*const T` or a `[]const T`, or part of a temporary.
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
- On byte views, `v:alignment_padding(mask)` returns the number of bytes
  to advance to the next address aligned to `mask+1`, for a mask one
  less than a power of two. It returns `#v+1` when the padding is
  larger than the view. It reads no bytes, even for an empty view.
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
is the `[]T` view of all its elements, and
`arr:sub(lo, hi)` is `arr:view():sub(lo, hi)`. `#arr` is `N`, a `usize`.
The view of an array that cannot be written (a parameter, or one reached
through a `*const T`) is a `[]const T`.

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
an array or struct literal of constants, or `{..zero}`. An array
literal lists exactly `N` constants, each checked against the element
type: `systems static digits: [4]u8 = {48, 49, 50, 51}`. A struct static
uses a struct literal of constants, nested to any depth:

```lua
systems static origin: Box = Box{lo = Point{x = 0, y = 0}, hi = Point{..zero}, marks = {1, 2, 3}, next = nil}
systems static path: [3]Point = {Point{x = 1, y = 1}, Point{..zero}, Point{x = -1, y = 2}}
```

The constants are integers, `true`/`false`, `nil` for `?*T` and `?fn`
fields, and tags for error values. `..zero` and `{..zero}` follow the
same rules as in code: a type without a zero value (a `*T`, an error
value) must be given. Float constants in statics, views and pointers
other than `nil` are not available yet. The bytes of a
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
  code pointer and is never null; `?fn(...)` is the nullable form. The
  name of a function, not followed by a call, is its value. Two function
  types are the same type when their parameter and result types are the
  same; calling a value of function type is an indirect call with the
  System V convention.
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

### Every integer width

These rows extend the table above to the other integer types. Each was
worked by hand from the rules in [Operators](#operators) and
[Conversions](#conversions); none was produced by running a compiler.
Every operand is written with its type, so the rows do not depend on
literal context. In particular `~u64(0)` stands for the largest `u64`,
because `u64(18446744073709551615)` is a compile-time error: the literal
operand has the default type `i64`, which it does not fit. Unsigned
`//` and `%` are the same as `quot` and `rem`. A shift is modular in
the shifted type (`u8(3) << 7` is `128`), and only its count traps.

| Source | Result type | Outcome |
| --- | --- | --- |
| `u8(255) + u8(1)` | `u8` | trap (overflow) |
| `u8(255) +% u8(1)` | `u8` | `0` |
| `u8(0) - u8(1)` | `u8` | trap (overflow) |
| `u8(0) -% u8(1)` | `u8` | `255` |
| `u8(16) * u8(16)` | `u8` | trap (overflow) |
| `u8(16) *% u8(17)` | `u8` | `16` |
| `-u8(1)` | `u8` | trap (overflow) |
| `-u8(0)` | `u8` | `0` |
| `~u8(0)` | `u8` | `255` |
| `u8(200) // u8(7)` | `u8` | `28` |
| `u8(200) % u8(7)` | `u8` | `4` |
| `u8(129) >> 7` | `u8` | `1` |
| `u8(3) << 7` | `u8` | `128` |
| `u8(1) << 8` | `u8` | trap (shift count) |
| `i8(127) + i8(1)` | `i8` | trap (overflow) |
| `i8(127) +% i8(1)` | `i8` | `-128` |
| `i8(-128) // i8(-1)` | `i8` | trap (overflow) |
| `i8(-128) % i8(-1)` | `i8` | `0` |
| `rem(i8(-128), i8(-1))` | `i8` | trap (overflow) |
| `-i8(-128)` | `i8` | trap (overflow) |
| `i8(-7) // i8(2)` | `i8` | `-4` |
| `i8(-7) % i8(2)` | `i8` | `1` |
| `quot(i8(-7), i8(2))` | `i8` | `-3` |
| `rem(i8(-7), i8(2))` | `i8` | `-1` |
| `i8(-128) >> 7` | `i8` | `-1` |
| `i8(64) << 1` | `i8` | `-128` |
| `i16(32767) + i16(1)` | `i16` | trap (overflow) |
| `i16(-32768) - i16(1)` | `i16` | trap (overflow) |
| `i16(-32768) -% i16(1)` | `i16` | `32767` |
| `i16(181) * i16(181)` | `i16` | `32761` |
| `i16(182) * i16(182)` | `i16` | trap (overflow) |
| `i16(1) << 15` | `i16` | `-32768` |
| `i16(1) << 16` | `i16` | trap (shift count) |
| `i16(7) // i16(0)` | `i16` | trap (zero divisor) |
| `u16(65535) + u16(1)` | `u16` | trap (overflow) |
| `u16(65535) +% u16(1)` | `u16` | `0` |
| `u16(1) - u16(2)` | `u16` | trap (overflow) |
| `u16(256) *% u16(257)` | `u16` | `256` |
| `u16(65535) // u16(256)` | `u16` | `255` |
| `u16(65535) % u16(256)` | `u16` | `255` |
| `u16(1) % u16(0)` | `u16` | trap (zero divisor) |
| `u32(4294967295) + u32(1)` | `u32` | trap (overflow) |
| `u32(4294967295) +% u32(1)` | `u32` | `0` |
| `u32(0) -% u32(1)` | `u32` | `4294967295` |
| `u32(65536) * u32(65536)` | `u32` | trap (overflow) |
| `u32(65536) *% u32(65537)` | `u32` | `65536` |
| `u32(4294967295) >> 31` | `u32` | `1` |
| `-u32(5)` | `u32` | trap (overflow) |
| `~u64(0) + u64(1)` | `u64` | trap (overflow) |
| `~u64(0) +% u64(1)` | `u64` | `0` |
| `u64(0) - u64(1)` | `u64` | trap (overflow) |
| `u64(0) -% u64(1)` | `u64` | `18446744073709551615` |
| `u64(4294967296) * u64(4294967296)` | `u64` | trap (overflow) |
| `u64(4294967296) *% u64(4294967297)` | `u64` | `4294967296` |
| `~u64(0) // u64(2)` | `u64` | `9223372036854775807` |
| `~u64(0) % u64(10)` | `u64` | `5` |
| `~u64(0) >> 63` | `u64` | `1` |
| `u64(1) << 64` | `u64` | trap (shift count) |
| `isize(9223372036854775807) + isize(1)` | `isize` | trap (overflow) |
| `(-9223372036854775808 as isize) // isize(-1)` | `isize` | trap (overflow) |
| `isize(-7) // isize(2)` | `isize` | `-4` |
| `usize(0) - usize(1)` | `usize` | trap (overflow) |
| `usize(7) // usize(2)` | `usize` | `3` |
| `u16(70000)` | `u16` | trap (conversion range) |
| `70000 as u16` | `u16` | `4464` |
| `i16(-32769)` | `i16` | trap (conversion range) |
| `-32769 as i16` | `i16` | `32767` |
| `u32(-1)` | `u32` | trap (conversion range) |
| `-1 as u32` | `u32` | `4294967295` |
| `i32(u32(4294967295))` | `i32` | trap (conversion range) |
| `u32(4294967295) as i32` | `i32` | `-1` |
| `u8(i16(-1))` | `u8` | trap (conversion range) |
| `i16(u8(200))` | `i16` | `200` |
| `u64(-1)` | `u64` | trap (conversion range) |
| `-1 as u64` | `u64` | `18446744073709551615` |
| `i64(~u64(0))` | `i64` | trap (conversion range) |
| `~u64(0) as i64` | `i64` | `-1` |
| `i8(~u64(0) -% u64(127))` | `i8` | trap (conversion range) |
| `i8(-1) as u16` | `u16` | `65535` |
| `u8(255) as i8` | `i8` | `-1` |
| `usize(i8(-1))` | `usize` | trap (conversion range) |
| `isize(~u64(0) >> 1)` | `isize` | `9223372036854775807` |

`tests/l8/check_systems.py` reads both tables from this file and checks
every row against `lub1`'s output, in the reached and the untaken
branch.

### Floating-point outcomes

These rows were worked by hand from IEEE 754 binary32 and binary64 with
round to nearest, ties to even, and from the Lua definitions of `//`
(the floor of the quotient) and `%` (`fmod`, then adding the divisor when
the remainder is nonzero and its sign differs from the divisor's). Each
was then compared with Python's `float`, `math.fmod` and `struct`, an
implementation that shares nothing with `lub1`. "bits" gives the
result's bit pattern. "NaN" means any NaN: the sign and payload of a NaN
are not specified. A literal is rounded once, directly to its type, so
`16777217.0` as an `f32` is `16777216`; `f32(16777217.0)` rounds an `f64`
that already holds `16777217` exactly, with the same result.

| Source | Result type | Outcome |
| --- | --- | --- |
| `0.1 + 0.2` | `f64` | bits `0x3fd3333333333334` |
| `0.1 + 0.2 == 0.3` | `bool` | `false` |
| `f32(0.1) + f32(0.2) == f32(0.3)` | `bool` | `true` |
| `f64(1) / f64(0)` | `f64` | bits `0x7ff0000000000000` |
| `-f64(1) / f64(0)` | `f64` | bits `0xfff0000000000000` |
| `f64(0) / f64(0)` | `f64` | NaN |
| `(0.0 / 0.0) == (0.0 / 0.0)` | `bool` | `false` |
| `(0.0 / 0.0) ~= (0.0 / 0.0)` | `bool` | `true` |
| `(0.0 / 0.0) < 1.0` | `bool` | `false` |
| `(0.0 / 0.0) <= 1.0` | `bool` | `false` |
| `(0.0 / 0.0) > 1.0` | `bool` | `false` |
| `(0.0 / 0.0) >= 1.0` | `bool` | `false` |
| `1.0 < (0.0 / 0.0)` | `bool` | `false` |
| `1.0 >= (0.0 / 0.0)` | `bool` | `false` |
| `(1.0 / 0.0) > 1.7976931348623157e308` | `bool` | `true` |
| `-0.0 == 0.0` | `bool` | `true` |
| `-0.0 < 0.0` | `bool` | `false` |
| `bitcast(u64, -0.0)` | `u64` | `9223372036854775808` |
| `0.0 * -1.0` | `f64` | bits `0x8000000000000000` |
| `-0.0 + 0.0` | `f64` | bits `0x0000000000000000` |
| `-0.0 - 0.0` | `f64` | bits `0x8000000000000000` |
| `1.0 / -0.0` | `f64` | bits `0xfff0000000000000` |
| `-(0.0)` | `f64` | bits `0x8000000000000000` |
| `-f32(0)` | `f32` | bits `0x80000000` |
| `7.5 // 2.0` | `f64` | bits `0x4008000000000000` |
| `-7.5 // 2.0` | `f64` | bits `0xc010000000000000` |
| `-0.5 // 1.0` | `f64` | bits `0xbff0000000000000` |
| `0.5 // 1.0` | `f64` | bits `0x0000000000000000` |
| `-0.0 // 1.0` | `f64` | bits `0x8000000000000000` |
| `7.5 % 2.0` | `f64` | bits `0x3ff8000000000000` |
| `-7.5 % 2.0` | `f64` | bits `0x3fe0000000000000` |
| `7.5 % -2.0` | `f64` | bits `0xbfe0000000000000` |
| `-7.5 % -2.0` | `f64` | bits `0xbff8000000000000` |
| `-1.0 % (1.0 / 0.0)` | `f64` | bits `0x7ff0000000000000` |
| `1.0 % (1.0 / 0.0)` | `f64` | bits `0x3ff0000000000000` |
| `-0.0 % 1.0` | `f64` | bits `0x8000000000000000` |
| `5.0 % 0.0` | `f64` | NaN |
| `(1.0 / 0.0) % 2.0` | `f64` | NaN |
| `5.5 % 1.0e-300` | `f64` | bits `0x01a3ecbcf1c8cbcd` |
| `f32(1) / f32(3)` | `f32` | bits `0x3eaaaaab` |
| `f32(16777216) + f32(1)` | `f32` | bits `0x4b800000` |
| `-7.5 % f32(2)` | `f32` | bits `0x3f000000` |
| `4.9e-324` | `f64` | bits `0x0000000000000001` |
| `2.4703282292062327e-324` | `f64` | bits `0x0000000000000000` |
| `2.4703282292062328e-324` | `f64` | bits `0x0000000000000001` |
| `1.7976931348623157e308` | `f64` | bits `0x7fefffffffffffff` |
| `1.7976931348623159e308` | `f64` | bits `0x7ff0000000000000` |
| `1e23` | `f64` | bits `0x44b52d02c7e14af6` |
| `0.1` | `f32` | bits `0x3dcccccd` |
| `16777217.0` | `f32` | bits `0x4b800000` |
| `3.4028235e38` | `f32` | bits `0x7f7fffff` |
| `3.4028236e38` | `f32` | bits `0x7f800000` |
| `1.0e-45` | `f32` | bits `0x00000001` |
| `7.0e-46` | `f32` | bits `0x00000000` |
| `7.1e-46` | `f32` | bits `0x00000001` |
| `f32(16777217.0)` | `f32` | bits `0x4b800000` |
| `f32(f64(16777219))` | `f32` | bits `0x4b800002` |
| `f32(1.0e39)` | `f32` | bits `0x7f800000` |
| `f64(f32(0.1))` | `f64` | bits `0x3fb99999a0000000` |
| `f64(~u64(0))` | `f64` | bits `0x43f0000000000000` |
| `f64(i64(-9007199254740993))` | `f64` | bits `0xc340000000000000` |
| `f32(u32(4294967295))` | `f32` | bits `0x4f800000` |
| `f32(~u64(0))` | `f32` | bits `0x5f800000` |
| `i32(2147483647.9)` | `i32` | `2147483647` |
| `i32(2147483648.0)` | `i32` | trap (conversion range) |
| `i32(-2147483648.9)` | `i32` | `-2147483648` |
| `i32(-2147483649.0)` | `i32` | trap (conversion range) |
| `u8(-0.9)` | `u8` | `0` |
| `u8(-1.0)` | `u8` | trap (conversion range) |
| `u8(255.9)` | `u8` | `255` |
| `u8(256.0)` | `u8` | trap (conversion range) |
| `i16(-32768.75)` | `i16` | `-32768` |
| `i16(32768.0)` | `i16` | trap (conversion range) |
| `u32(4294967295.5)` | `u32` | `4294967295` |
| `u32(4294967296.0)` | `u32` | trap (conversion range) |
| `i64(f64(9223372036854775807))` | `i64` | trap (conversion range) |
| `i64(-f64(4611686018427387904) * 2.0)` | `i64` | `-9223372036854775808` |
| `u64(f64(~u64(0) -% u64(2047)))` | `u64` | `18446744073709549568` |
| `u64(f64(~u64(0)))` | `u64` | trap (conversion range) |
| `usize(1.0e19)` | `usize` | `10000000000000000000` |
| `u64(-0.0)` | `u64` | `0` |
| `i8(0.0 / 0.0)` | `i8` | trap (conversion range) |
| `i64(1.0 / 0.0)` | `i64` | trap (conversion range) |
| `i32(f32(2147483648.0))` | `i32` | trap (conversion range) |
| `bitcast(u32, f32(1))` | `u32` | `1065353216` |
| `bitcast(i32, f32(-2))` | `i32` | `-1073741824` |
| `bitcast(f64, u64(4607182418800017408)) == 1.0` | `bool` | `true` |
| `bitcast(i64, -0.0)` | `i64` | `-9223372036854775808` |
| `bitcast(f32, u32(2143289344)) ~= bitcast(f32, u32(2143289344))` | `bool` | `true` |

`tests/l9/check_float.py` reads this table and checks every row.

## What `lub1` implements

`lub1` compiles these forms in chunks that start with `--!lub` (L8,
18 December 2026):

- every integer type in [Scalar types](#scalar-types), with every
  operator and conversion above and the outcomes in both reference
  tables;
- `*T`, `?*T`, `*const T` and `?*const T`, with `&`, `.*`, field access
  through a pointer, `nil`, narrowing and `must`;
- `[N]T` and `[]T`/`[]const T` of every scalar, pointer, function, record
  and array type, with checked indexing, `sub`, `view`, `#`, array
  literals and `{..zero}`, as locals, fields, parameters and results;
  statics of every integer width, `bool`, error values, `?*T`, records
  and arrays of them, initialised with literals of constants or
  `{..zero}`;
- `fn(...)` and `?fn(...)` values: function names as values, values in
  locals, fields, arrays and views, and indirect calls through them;
- `zero(T)` for every type that has a zero value.

Since L9 it also compiles `f32` and `f64`: decimal literals rounded once
to their type (at most 18 significant digits; more is a reported
bootstrap limit), integer literals that convert exactly, `+ - * / // %`,
the six comparisons, checked conversions to and from every integer
width, `f32`/`f64` conversions and `bitcast`, in locals, fields, arrays,
views, parameters and results, with the System V SSE classification.
`//` and `%` use no instruction beyond SSE2 and x87, and x87 `fprem`
gives the exact `fmod` that `%` needs.

Since 22 December 2026 a literal on the left of a binary operator takes
the type of the right operand (see [Literals](#literals)), and error
unions can be caught with `catch` (see
[systems-errors.md](systems-errors.md#catching-errors)). Since 23 December
it compiles struct statics, error-value types `error(A, B)` and block-scoped
`defer`/`errdefer`.
`tests/forms/check.py` runs a program for each, rebuilds it
byte-identically, checks the trap site of a literal on the left, and
checks 61 refusals.

Not yet: `fma`, float statics and float hexadecimal literals, `unsafe`,
`view_from`, `@align` above 16, struct equality, and the IR. `tests/l8/check_systems.py`
checks the reference tables, a hash table of records keyed by `u64` built
through pointers and called through a table of function values, the
refusals, and an independent C caller built by GCC and Clang at `-O2`;
`tests/l8/integer_oracle.py` checks generated cases against a model
written from this document. `tests/l9/check_float.py` and
`tests/l9/float_oracle.py` do the same for floating point.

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
    converts implicitly. *(decided)* `lub1` applies the same rule to
    pointers and function values (`*T` to `?*T` and `*const T`; `fn` to
    `?fn`), which cost nothing at run time and cannot make a program
    unsafe. *(decided 19 December 2026)*
11. **Narrowing is limited** to the `if name ~= nil then` form, and to
    locals whose address is not taken in the function. *(decided 19 December 2026)*
12. **The address of a parameter is `*const T`.** *(decided 19 December 2026)*
