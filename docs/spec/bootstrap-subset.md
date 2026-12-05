# Bootstrap subset

**Status: draft for M1, 5 December 2026. S1 and S2 are implemented; S3 is
specified only.** This specification defines the
systems-tier subset that the assembly seed `lub0` accepts, the Linux ELF
and ABI contract of what it emits, and the rules that keep compiler
sources inside the subset. The semantics are meant to be exact. The
syntax is that of [systems-types.md](systems-types.md), whose decision 7
fixes it.

Related specifications: [systems-types.md](systems-types.md),
[systems-errors.md](systems-errors.md), [abi-x86-64.md](abi-x86-64.md).

## Why a subset

The native bootstrap has no C, C++, Luau or upstream runtime on its path
(roadmap, P2 and P2a). Something must therefore be written directly in
machine code, and every feature written that way is expensive to write
and to audit. The seed implements the smallest language in which a
compiler can reasonably be written, and no more:

```text
lub0 (assembly)  --compiles-->  lub1 sources (written in S3)
lub1             --compiles-->  the M1 language: structs, pointers,
                                views of any type, error unions,
                                DWARF line tables and call frames
```

Structs, pointers, error unions and debug information are implemented
once, in Lub, by `lub1`. The seed never implements them.

## Principles

1. **A subset, never a dialect.** Every program the seed accepts is a
   valid Lub program, and running the seed's output has the same
   observable behaviour as running the output of any conforming Lub
   compiler: the same exit status and the same bytes on standard output.
   Trap diagnostics name the same operation; their wording belongs to
   the implementation. The seed may reject valid Lub programs. It may
   never accept a program with a different meaning.
2. **Monotonic levels.** The subset grows in levels, S1 to S3. A program
   accepted at one level is accepted at every later level with the same
   meaning. Names that later levels or the full language give meaning to
   are reserved from S1 onwards.
3. **Deterministic.** The same input produces the same output bytes. No
   output depends on the time, the environment, the input's path or the
   memory addresses the seed runs at.
4. **No constant folding.** The seed evaluates nothing at compile time
   except literal values and their range checks. A provably failing
   operation becomes a run-time trap, as
   [systems-types.md](systems-types.md#traps) requires.
5. **Fail closed.** Anything the seed does not recognise is rejected. It
   never guesses.

## Levels

| Level | Adds | Status |
| --- | --- | --- |
| S1 | One `systems function main(): i32`; `i32` locals; `if`/`else`, `while`; comparisons; `+`, `-`, `*`, unary `-` | Implemented |
| S2 | Several functions with up to six parameters, calls, recursion and forward references; `i64` and `bool`; `elseif`, `break`, call statements; the integer operators `//`, `%`, `+%`, `-%`, `*%`, `&`, `\|`, `~`, `<<`, `>>`; `and`, `or`, `not`; conversions `i32(x)` and `i64(x)`; `quot` and `rem`; hexadecimal literals; local type inference | Implemented |
| S3 | Chunk-level static storage; `u8` and `usize`; arrays of scalars; views of bytes; string literals; `#`; three Linux system calls | Specified |

`lub1` is written in S3. S3 is the last level of the seed. If writing
`lub1` shows that S3 is too small, S3 is amended here before the seed
changes.

## Lexical rules

- Source is bytes. Outside comments and (from S3) string literals, only
  ASCII is accepted.
- Whitespace is space, horizontal tab, line feed, vertical tab, form
  feed and carriage return.
- A comment starts with `--` and runs to the next line feed or carriage
  return. Long comments (`--[[`, `--[==[`, and so on) are rejected.
- A name is `[A-Za-z_][A-Za-z0-9_]*` and is not reserved.
- A decimal literal is `[0-9]+`. A hexadecimal literal is `0x` or `0X`
  followed by `[0-9A-Fa-f]+` (S2). A literal immediately followed by a
  name character or by `.` is rejected; there are no float literals.
- Operators are matched longest first. `--` always starts a comment, so
  `a - -b` must be written with a space.
- Statements are not separated by `;`. A `;` is rejected.

### Reserved names

All of the following are rejected as function, parameter, local or
static names at every level:

- Lua and Luau keywords: `and`, `break`, `do`, `else`, `elseif`, `end`,
  `false`, `for`, `function`, `goto`, `if`, `in`, `local`, `nil`, `not`,
  `or`, `repeat`, `return`, `then`, `true`, `until`, `while`, `continue`,
  `export`, `type`, `typeof`.
- Systems-tier words: `systems`, `static`, `struct`, `unsafe`, `as`,
  `error`, `try`, `defer`, `errdefer`.
- Type names: `bool`, `i8`, `i16`, `i32`, `i64`, `u8`, `u16`, `u32`,
  `u64`, `isize`, `usize`, `f32`, `f64`.
- Built-in functions: `quot`, `rem`, `zero`, `size`, `align`, `offset`,
  `static_assert`, `must`, `bitcast`, `fma`, `view_from`, `sys_read`,
  `sys_write`, `sys_exit`.

## Grammar

The grammar is written in EBNF. `{ x }` is zero or more, `[ x ]` is
optional. Items marked (S2) or (S3) are accepted from that level on.

```text
chunk     = item { item } .
item      = function | static .                         (static: S3)
function  = "systems" "function" name "(" [ params ] ")" [ ":" type ]
            block "end" .
params    = param { "," param } .                       (S2)
param     = name ":" type .
static    = "systems" "static" name ":" stype "=" sinit . (S3)

block     = { stat } [ laststat ] .
stat      = "local" name [ ":" type ] "=" expr
          | name "=" expr
          | name "[" expr "]" "=" expr                  (S3)
          | call                                         (S2)
          | "if" expr "then" block
              { "elseif" expr "then" block }             (elseif: S2)
              [ "else" block ] "end"
          | "while" expr "do" block "end" .
laststat  = "return" [ expr ]
          | "break" .                                    (S2)

expr      = or .
or        = and { "or" and } .                           (S2)
and       = cmp { "and" cmp } .                          (S2)
cmp       = bor { cmpop bor } .
cmpop     = "==" | "~=" | "<" | "<=" | ">" | ">=" .
bor       = bxor { "|" bxor } .                          (S2)
bxor      = band { "~" band } .                          (S2)
band      = shift { "&" shift } .                        (S2)
shift     = add { ( "<<" | ">>" ) add } .                (S2)
add       = mul { ( "+" | "-" | "+%" | "-%" ) mul } .    (wrapping: S2)
mul       = unary { ( "*" | "*%" | "//" | "%" ) unary } . (S2 except "*")
unary     = ( "-" | "not" | "~" | "#" ) unary | primary . (not, ~: S2; #: S3)
primary   = literal | name | call | "(" expr ")"
          | "true" | "false"                             (S2)
          | conv "(" expr ")"                            (S2)
          | ( "quot" | "rem" ) "(" expr "," expr ")"     (S2)
          | string                                       (S3)
          | name "[" expr "]"                            (S3)
          | name ":" "view" "(" ")"                      (S3)
          | name ":" "sub" "(" expr "," expr ")" .       (S3)
call      = name "(" [ expr { "," expr } ] ")" .         (S2)
conv      = "i32" | "i64"                                (S2)
          | "u8" | "usize" .                             (S3)
type      = "i32"
          | "i64" | "bool"                               (S2)
          | "u8" | "usize" | "[]u8" | "[]const u8" .    (S3)
stype     = "i32" | "i64" | "bool" | "u8"
          | "[" decimal "]" ( "i32" | "i64" | "bool" | "u8" ) .
sinit     = literal | "true" | "false" | "{..zero}" .
```

Precedence is Lua 5.4's, from loosest to tightest: `or`; `and`;
comparisons; `|`; `~`; `&`; shifts; additive; multiplicative; unary.
Binary operators, comparisons included, associate to the left:
`a == b == c` parses as `(a == b) == c` and is accepted only if it
type-checks. (S1 accepted a single comparison, only as a condition.)

A `return` or `break` must be the last statement of its block, which is
valid in every Lua dialect. `break` must be inside a `while`.

A `-` whose operand is an integer literal (after any whitespace and
comments) is part of that literal for range checking: `-2147483648` is a
valid `i32`, while `-(2147483648)` is not. This is the rule recorded in
[systems-types.md](systems-types.md#literals).

## Programs and functions

- A chunk declares one or more functions (and, from S3, statics) in any
  order. Exactly one function is named `main`, and its signature is
  `main(): i32`.
- Function names are unique across the chunk. A function may call any
  function in the chunk, including itself and functions declared after
  it.
- A function has at most six parameters (S2), and from S3 its
  parameters together occupy at most six integer registers: a view
  occupies two.
- Parameters are immutable. Assigning to a parameter is rejected.
- A local may not have the name of a visible local or parameter (no
  shadowing). A local's scope ends with its block, so sibling blocks may
  reuse a name. Locals may not have the name of a function or static.
- A function with a return type must end with a `return` at the top
  level of its body; the seed does not analyse other paths. A `return`
  inside it must have a value, and a `return` inside a function without a
  return type must not.
- A function without a return type returns when control reaches its
  final `end`. Calling it in an expression is rejected; it may only be
  called as a statement.
- A call statement may call a function with a return type; the result
  is discarded.

## Types and typing

The subset has the types `i32`, `i64` and `bool` (S2), and `u8`,
`usize`, `[]u8` and `[]const u8` (S3). Their sizes, alignments and
operations are those of [systems-types.md](systems-types.md).

The seed checks types in a single pass, so integer literals take their
type from an *expected type* that flows down the expression from its
context:

| Context | Expected type |
| --- | --- |
| `local x: T = e`, assignment to a `T` | `T` |
| `return e` | the function's return type |
| argument `i` of a call | the type of parameter `i` |
| a condition (`if`, `elseif`, `while`) | `bool` |
| operand of `and`, `or`, `not` | `bool` |
| `local x = e`; operand of a conversion; shift count; index (S3) | none |
| left operand of `+`, `-`, `*`, the wrapping forms, `//`, `%`, `&`, `\|`, `~`, `<<`, `>>`, unary `-` and `~` | the expected type of the whole operation |
| left operand of a comparison | none, unless the operation's expected type is not `bool`, in which case it is passed on (and the comparison then fails to type-check) |
| right operand of a binary arithmetic, bitwise or comparison operator | the type of the left operand |
| `quot(a, b)`, `rem(a, b)` | `a` as for `+`; `b` the type of `a` |

An integer literal with expected type `i32` or `i64` has that type and is
rejected if its value does not fit. With no expected type it is `i64`.
With expected type `bool` (or, in S3, a view type) it is rejected. Every
expression's type must equal its expected type when there is one.

This rule rejects some valid Lub programs. For example, `1 < x` with `x:
i32` is rejected because the literal is typed `i64` before `x` is seen;
`x > 1` is accepted. Full Lub may accept the former. Since the subset
only rejects, both compilers agree on every program the seed accepts.

## Operations and traps

Arithmetic follows [systems-types.md](systems-types.md#operators) exactly
for the subset's types:

| Operation | Operand types | Result | Traps |
| --- | --- | --- | --- |
| `+`, `-`, `*` | `i32`, `i64` | same | overflow |
| `+%`, `-%`, `*%` | `i32`, `i64` | same | never |
| `//`, `%` (floor, as Lua) | `i32`, `i64` | same | zero divisor; `MIN // -1` overflows; `MIN % -1` is 0 |
| `quot`, `rem` (truncating) | `i32`, `i64` | same | zero divisor; `MIN, -1` overflows for both |
| unary `-` | `i32`, `i64` | same | `MIN` overflows |
| `&`, `\|`, `~`, unary `~` | `i32`, `i64` | same | never |
| `<<`, `>>` (arithmetic) | value `i32` or `i64`; count any integer type | value's type | count negative or at least the width |
| `==`, `~=` | two operands of one type: `i32`, `i64`, `bool` (S3: `u8`, `usize`) | `bool` | never |
| `<`, `<=`, `>`, `>=` | two operands of one integer type | `bool` | never |
| `and`, `or` (short-circuit), `not` | `bool` | `bool` | never |
| `i32(x)`, `i64(x)` | any integer type | named type | value out of range |
| `u8(x)`, `usize(x)` (S3) | any integer type | named type | value out of range |

In S3, `u8` and `usize` support only comparisons, conversions, indexing
and (for `usize`) `#`; arithmetic on them is rejected. Convert to `i64`
first.

Operands are evaluated left to right, and arguments left to right before
the call. A trap is reported for the first failing operation in that
order.

### Trap reports

A trap writes one line to standard error and exits with status 134
through `exit_group`, ignoring `SIGPIPE` first, as
[the ABI](abi-x86-64.md#trap-reporting) requires. The line is

```text
lub0: <check> at byte <offset>
```

where `<offset>` is the zero-based byte offset in the source of the
operator, conversion or built-in name that failed, and `<check>` is one
of:

| Check | Raised by |
| --- | --- |
| `i32 overflow '<op>'`, `i64 overflow '<op>'` | `+`, `-`, `*`, unary `-`; `//`, `quot` and `rem` with `MIN` and `-1` |
| `zero divisor '<op>'` | `//`, `%`, `quot`, `rem` |
| `shift count '<op>'` | `<<`, `>>` |
| `conversion range '<type>'` | a failing conversion to `<type>` |
| `index out of bounds` (S3) | indexing, `sub` |
| `stack exhausted` | entering a function with too little stack left; the offset is that of the function's `systems` keyword |

`<op>` is the operator as written (`//`, `quot`, `<<`, ...), and the
offset is that of its first byte.

The S1 wording, `lub0: i32 overflow '+' at byte 47`, is unchanged.

## Static storage, arrays, views and strings (S3)

- `systems static name: T = init` declares storage that lives for the
  whole run. A scalar static is initialised with a literal (or `true`,
  `false`) of its type. An array static `[N]T` has `1 <= N <= 2^31 - 1`
  and is initialised with `{..zero}`. Statics may be read and assigned
  by every function. See [systems-types.md](systems-types.md#static-storage).
- `a[i]` reads element `i` of an array static or a view; `a[i] = e`
  writes it. Indexing is zero-based. `i` may have any integer type and
  traps unless `0 <= i < #a`. Element types are those of `stype`; views
  have element type `u8`.
- `#a` is the length of an array static or a view, as `usize`.
- `a:view()` is a `[]u8` view of a `[N]u8` static. `v:sub(lo, hi)` is the
  view of elements `lo` up to but not including `hi` of a view or a
  `[N]u8` static; `lo` and `hi` may have any integer types and the
  operation traps unless `0 <= lo <= hi <= #v`. The result is a view of
  the same constness.
- A `[]u8` is accepted where a `[]const u8` is expected. Nothing else
  converts implicitly.
- A string literal is `"..."` with the escapes `\n`, `\r`, `\t`, `\\`,
  `\"`, `\'`, `\xXX` and `\ddd` (one to three decimal digits, at most
  255). It may not contain a raw line break. Its type is `[]const u8`,
  its bytes are read-only and not NUL-terminated.
- Views are values: they may be parameters, locals and return values.
  Writing through a `[]const u8` is rejected.

## Platform built-ins (S3)

These are predeclared in every subset chunk. `lub1` must provide them
with the same names, types and behaviour in the minimal systems library.

| Built-in | Behaviour |
| --- | --- |
| `sys_read(fd: i32, buffer: []u8): i64` | Linux `read(2)` into the view. Returns the byte count or the negated `errno`. |
| `sys_write(fd: i32, bytes: []const u8): i64` | Linux `write(2)` from the view. Returns the byte count or the negated `errno`. |
| `sys_exit(status: i32)` | Linux `exit_group(2)`. Never returns. |

They are raw: retrying after `EINTR` and short transfers is the caller's
business. Their use outside `unsafe` is permitted because each is
checked: a view's pointer and length always describe memory the program
owns.

## Output contract

The seed writes a static, non-position-independent Linux x86-64
executable:

- An ELF64 little-endian `ET_EXEC` file for `EM_X86_64`, with no section
  headers, no symbol table, no interpreter and no dynamic section.
- One `PT_LOAD` segment, read and execute, at virtual address `0x400000`
  holding the ELF header, the program header and all code (S1, S2). S3
  adds read-only data to it and a second read and write segment for
  statics.
- Execution starts in a fixed entry stub that calls `main`, then passes
  its `i32` result to `exit_group`.
- Every function follows System V AMD64 for the subset's types: `i32`,
  `i64`, `bool`, `u8` and `usize` are INTEGER values in `%rdi`, `%rsi`,
  `%rdx`, `%rcx`, `%r8`, `%r9`; a view is its pointer followed by its
  length in two such registers; a scalar result is returned in `%rax`
  and a view in `%rax` (pointer) and `%rdx` (length). `%rsp` is 16-byte
  aligned at every call to a subset function; calls to the runtime's own
  trap and division helpers are internal and need not be. Stack arguments
  never occur in the subset. Functions keep a frame pointer in `%rbp` and
  preserve the System V callee-saved registers.
- **Stack limit.** The entry stub reads `RLIMIT_STACK` and puts in
  `%r15` the lowest `%rsp` a function may start with: half of the smaller
  of that limit and 8 MiB below the entry stack. Every function compares
  `%rsp` with `%r15` after making its frame and traps with
  `stack exhausted` below it. `%r15` is otherwise callee-saved as usual,
  and no subset function changes it. Foreign code calling into a seed
  program would have to preserve it; the seed links no foreign code.
- **No DWARF or call-frame information is emitted.** The seed's output
  is not an M1 artefact; [abi-x86-64.md](abi-x86-64.md#unwind-information)
  binds the compilers the seed builds, not the seed.
- The output depends only on the source bytes.

## Diagnostics and limits

| Event | Standard error | Exit status | Standard output |
| --- | --- | --- | --- |
| Source rejected | `lub0: invalid or unsupported source at byte <n>` | 1 | empty |
| A limit below exceeded | `lub0: bootstrap limit exceeded at byte <n>` | 1 | empty |
| Reading input or writing output fails | nothing guaranteed | 2 | unspecified |

The byte offset is where the seed stopped and is advisory: it is meant
for the person reading it and is not part of the subset's meaning. Tests
compare the rest of the line exactly.

| Limit | S1 | S2 and S3 |
| --- | --- | --- |
| Source size | 65,535 bytes | 1,048,575 bytes |
| Functions | 1 | 4,096 |
| Parameters and locals in scope in one function | 64 | 128 |
| Nested blocks | 64 | 64 |
| Nested expressions (unary operators, parentheses, calls) | 128 | 128 |

## Keeping compiler sources inside the subset

The sources of `lub1` must stay inside S3. This is checked, not assumed:

1. **The seed is the checker.** `lub1` is built by the seed from its
   recorded sources on every CI run, so a construct outside S3 fails the
   build.
2. **No seed-only behaviour.** Programs in the seed's test corpus, the
   generated differential programs among them, are also compiled by
   `lub1` once it exists; the two executables must behave identically.
   This catches a seed that accepts something with the wrong meaning.
3. **Valid Lub.** Once `lub1`'s own front end checks full Lub, it checks
   its own sources in full-language mode. A construct the seed accepts but
   full Lub rejects is a bug in the seed or in this specification.
4. **Independent reference.** `tests/bootstrap/lub0_model.py` implements
   this specification separately from the seed, and differential tests
   compare them on hand-written and generated programs.

Sources are given to the seed as one chunk on standard input. A
multi-file compiler is the concatenation of its files in the order named
by a recorded manifest.

### The fixed point

The seed's code generator is not `lub1`'s, so a seed-built `lub1`
(stage 1) and a `lub1`-built `lub1` (stage 2) differ in their bytes even
when both are correct. The M2 comparison is between stage 2 and stage 3
(stage 2 compiling the same sources), as the roadmap's P2a records.

## Choices this subset depends on

The subset rests on three decisions of
[systems-types.md](systems-types.md#decisions-to-confirm), all decided:

- **3. zero-based views and arrays** (S3 indexing and `sub`);
- **6. conditions must be `bool`** (S2: an integer condition is
  rejected);
- **7. the syntax** of `systems function`, `[]T`, `[N]T` and type
  annotations, used throughout.

It also depends on three additions recorded in systems-types.md with this
draft and not yet confirmed: static storage (`systems static`), negative
literals and the `[]T` to `[]const T` conversion (decisions 8 to 10).
Changing any of them changes S2 or S3 before `lub1` is written against
it.

## Not in the subset

Structs, pointers, `unsafe`, error unions, `defer`, numeric `for`,
`repeat`, `goto`, floats, `as` and `bitcast`, arithmetic on `u8` and
`usize`, views of types other than `u8`, arrays as locals or parameters,
function values, more than six parameter registers, and all of the
ordinary tier. `lub1` implements these as the M1 language requires.
