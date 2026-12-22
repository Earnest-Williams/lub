# Arrays and tables

**Status: partially agreed specification, 5 December 2026.** The [recorded decisions](#decisions-recorded) and [observable behaviour](#observable-behaviour) are agreed. Other details remain proposals, including function names and the exact glyph list. **Implemented so far** (22 December 2026): scalar systems-tier kernels on one-dimensional views, written in Lub ([as built](#systems-kernels-as-built)), a hand-written bitmap `where` in assembly, and a Python reference for the file-table fixture. Nothing in the ordinary tier, no shaped views, no fusion and no `apl[[ ]]`.

## Purpose

Lub gets a set of built-in, whole-array operations in the tradition of APL:
a small number of operations that compose, and that replace most loops over
data. The set includes everything APL and SQL have in common, so the same
operations filter, sort, group, join and aggregate.

Eidolon is the main user:

- **The shell:** structured pipelines become queries over columns. Filtering
  is `compress`, sorting is `grade`, grouping is `key`, joins are
  `index_of`, totals are `reduce`.
- **Storage:** free-extent bitmaps (`where` finds free runs), rolling hashes
  for deduplication chunking (`scan`, `stencil`), checksums, and generation
  diffs (and so phantom diffs) as a mask plus positions.
- **Scheduling and accounting:** core-pool accounting is a sandbox-by-core
  matrix; totals per pool are reductions, and lending candidates come from
  `where`.
- **Logs, crash dumps and live queries:** histograms (`key` then `reduce`),
  time-series windows (`stencil`), columnar indexes.
- **Graphics:** a framebuffer is a two-dimensional view with strides; blits
  and compositing are array operations; small transforms come from `inner`.
- **Kernel code:** the non-allocating subset only (see
  [The systems tier](#the-systems-tier)).

This is a library and a fusion pass, not APL's whole language, and not a
machine-learning tensor framework.

## Why whole-array operations suit Lub

1. **Built-in operations amortise interpreter dispatch.** A built-in kernel loops over elements in systems code. An ordinary callback passed to `each` may enter the VM for every element.
2. **Staging makes them fast in systems code.** An expression such as
   `a + b * c` is fused at compile time into one loop with no temporary
   arrays, specialised for its element type. The hardware profile, a build
   input, decides whether that loop uses AVX2 or plain x86-64.
3. **They extend decisions already made:** views (a pointer and a length)
   generalise to shaped views; records give named columns; isolates
   transfer buffer ownership, so large arrays move between isolates without
   copying.

## The array value

An array has an **element type**, a **shape** (a list of non-negative
lengths, one per axis; its length is the *rank*) and its elements.

- **Element types:** the systems tier's sized integers (`i8` to `i64`, `u8`
  to `u64`), `f32`, `f64`, and **`bool`, stored one bit per element**. Tables also support byte-string columns (see below). Exact
  64-bit integers are available in both tiers.
- **Rank:** 0 (a scalar) and up. Scalars, vectors (rank 1) and matrices
  (rank 2) are the common cases; nothing limits rank to 2.
- **Major cells:** the sub-arrays along the first axis. The rows of a matrix
  are its major cells. Operations such as `grade`, `unique` and `index_of`
  work on major cells, so homogeneous matrix rows can be compared as units.
- **Layout:** elements are stored in row-major order. A *shaped view* adds
  strides, so a transpose, a column, a sub-matrix or a reversal is a view of
  the same memory and copies nothing.
- **Arrays are not tables** in the Lua sense. An array is a typed value of
  its own; conversion to and from Lua tables is explicit (`array.from`,
  `array.to_table`), so Lua and Luau table semantics are untouched.
- **Nested arrays** (arrays of arrays of different shapes, APL's boxes) are
  not included at first. A table of columns (below) covers the common need.

### Index origin

Indexes produced or consumed by array operations (`where`, `grade`, `iota`,
`index_of`, indexing) use **the tier's index origin**:

- **ordinary tier: 1**, consistent with Lua tables and with APL's default
  (`⎕IO←1`);
- **systems tier: 0**, consistent with views
  ([systems types](systems-types.md#views)), and equal to APL with
  `⎕IO←0`.

Both are standard APL settings, so every operation still matches APL
exactly within its tier.

### Missing values

SQL has `NULL`; APL has nothing equivalent. Columns built from records need
one, because a record field may be absent.

- An array may carry a **validity bitmap**, one bit per element, as Apache
  Arrow does. An array without one has no missing values and pays nothing.
- **Element-wise operations** on a missing value give a missing value.
- **A mask treats missing as false**, as SQL's `WHERE` treats unknown, so
  `compress` and `where` drop those rows.
- **Named aggregates follow SQL:** `sum`, `min`, `max`, `avg` and `count`
  skip missing values; `count` of no present values is 0, and the others
  are missing, as SQL gives `NULL`. `tally` counts major cells regardless of
  element validity. For a 2 × 3 matrix, `tally(matrix)` is 2 (rows), and
  `tally(ravel(matrix))` is 6 (elements of the flattened vector).
- **`reduce` follows APL:** it requires an array without missing values
  (or an explicit `fill`), and reducing an empty array gives the
  function's identity (0 for `add`, 1 for `mul`); a function without an
  identity is an error on an empty array.
- `is_missing(a)` gives the bitmap as a `bool` array; `fill(a, v)` replaces
  missing values.

## Tables

A **table** is a record whose fields are columns: arrays of the same length
along their first axis. It is a column store. The shell's pipelines produce
tables from streams of records, and render them only at the terminal.

```lua
local t = table_of(rows)                   -- records to columns
local big = t:compress(t.size > 1e6)       -- WHERE size > 1e6
local by_ext = big:key("ext", { total = sum("size"), n = count() })
local top = by_ext:sort_by("total", "desc"):take(10)   -- ORDER BY ... LIMIT 10
```

Every table operation is defined in terms of the array operations below,
applied to every column with the same indexes. That is why a filter, a sort
or a join never misaligns columns.

## Operations

In each table, the APL column gives the glyph that may be used as an alias
(see [Glyphs](#glyphs)); a dash means no glyph alias. The SQL column gives
the SQL construct with the same meaning, where there is one.

### Shape and structure

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `shape(a)` | `⍴` (monadic) | — | the lengths of each axis |
| `reshape(s, a)` | `⍴` (dyadic) | — | `a`'s elements, in order, arranged to shape `s`, repeating cyclically |
| `tally(a)` | `≢` (monadic) | `COUNT(*)` | number of major cells |
| `ravel(a)` | — | — | all elements as a vector (`,` is Lua syntax, so no glyph) |
| `cat(a, b)` | — | `UNION ALL` (for tables) | join along the first axis |
| `transpose(a)` | `⍉` (monadic) | — | reverse the axes |
| `reverse(a)` / `rotate(n, a)` | `⌽` | — | along the last axis |
| `reverse_first(a)` / `rotate_first(n, a)` | `⊖` | — | along the first axis |
| `take(n, a)` | `↑` (dyadic) | `LIMIT n` | first `n` major cells (last `n` when `n` is negative) |
| `drop(n, a)` | `↓` (dyadic) | `OFFSET n` | all but the first `n` |
| `iota(n)` | `⍳` (monadic) | — | the indexes `1..n` (ordinary) or `0..n-1` (systems) |

### Element-wise

Arithmetic and comparison work on whole arrays, with **scalar extension**:
a scalar is used against every element. Two arrays must have the same
shape, or the operation is an error (ordinary tier) or a compile-time error
or trap (systems tier). In ordinary Lub code the Lua operators are
overloaded for arrays, so `a + b * c` reads naturally.

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `+`, `-`, `*`, `/` | `+ - × ÷` | `+ - * /` | arithmetic; `×` and `÷` are aliases for dyadic `*` and `/` only (monadic `×` and `÷` mean signum and reciprocal in APL) |
| `max(a, b)`, `min(a, b)` | `⌈ ⌊` (dyadic) | `GREATEST`, `LEAST` | larger and smaller |
| `ceil(a)`, `floor(a)` | `⌈ ⌊` (monadic) | `CEIL`, `FLOOR` | |
| `abs(a)` | — | `ABS` | (APL's `\|` clashes with Lub's bitwise or) |
| `==`, `~=`, `<`, `<=`, `>`, `>=` | `= ≠ < ≤ > ≥` | `= <> < <= > >=` | comparisons giving `bool` arrays (`≠`, `≤`, `≥` are aliases) |
| `land`, `lor`, `lnot` | `∧ ∨` | `AND`, `OR`, `NOT` | logic on `bool` arrays |
| `choose(mask, a, b)` | — | `CASE WHEN` | element-wise selection |
| `between(a, lo, hi)` | — | `BETWEEN` | inclusive range test |

### Operators (operations on functions)

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `reduce(f, a)` | — (`/` is Lua division) | aggregates | combine along the last axis |
| `reduce_first(f, a)` | `⌿` | aggregates | combine along the first axis (down columns) |
| `scan(f, a)` | — (`\` is reserved) | `SUM(...) OVER (ORDER BY ...)` | running reduction along the last axis |
| `scan_first(f, a)` | `⍀` | running totals | along the first axis |
| `each(f, a)` | `¨` | — | apply `f` to every element |
| `rank(f, k, a)` | `⍤` | — | apply `f` to every rank-`k` sub-array |
| `outer(f, a, b)` | — (`∘.` is two tokens) | `CROSS JOIN` | `f` applied to every pair |
| `inner(f, g, a, b)` | — | — | generalised matrix product; `inner(add, mul, a, b)` is matrix multiplication |
| `stencil(f, size, a)` | `⌺` | window frames (`ROWS BETWEEN`) | `f` applied to each sliding window |
| `power(f, n, a)` | `⍣` | — | apply `f` `n` times |

Named aggregates are reductions with SQL's names: `sum`, `count`, `min`,
`max`, `avg`, and `first`, `last`. `lag(n, a)` and `lead(n, a)` shift a
column, filling with missing values, as SQL's window functions do.

### Selection

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `compress(mask, a)` | — | `WHERE` | keep the major cells where `mask` is true |
| `where(mask)` | `⍸` (monadic) | — | the indexes where `mask` is true |
| `replicate(counts, a)` | — | — | repeat each major cell `counts[i]` times |
| `expand(mask, a)` | — | — | insert fill cells where `mask` is false |
| `a[i]`, `pick(i, a)` | indexing | column and row selection | rank-generic indexing; an array of indexes selects many cells |

### Search, order and sets

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `grade(a)` | `⍋` (monadic) | `ORDER BY ... ASC` | the permutation that sorts `a` ascending |
| `grade_down(a)` | `⍒` (monadic) | `ORDER BY ... DESC` | descending |
| `sort(a)`, `sort_down(a)` | — | `ORDER BY` | `a` indexed by its grade |
| `index_of(a, b)` | `⍳` (dyadic) | equi-`JOIN` lookup | for each cell of `b`, the index of its first occurrence in `a`, or one past the end if absent |
| `member(a, b)` | `∊` (dyadic) | `IN` | whether each cell of `a` occurs in `b` |
| `unique(a)` | `∪` (monadic) | `DISTINCT` | first occurrence of each distinct cell, in order |
| `unique_mask(a)` | `≠` (monadic) | — | `true` at each first occurrence |
| `union(a, b)` | `∪` (dyadic) | `UNION` | `a`, then the cells of `b` not in `a` |
| `intersect(a, b)` | `∩` (dyadic) | `INTERSECT` | cells of `a` that occur in `b` |
| `without(a, b)` | — (`~` is Lub syntax) | `EXCEPT` | cells of `a` that do not occur in `b` |
| `interval_index(bounds, a)` | `⍸` (dyadic) | bucketing (`WIDTH_BUCKET`) | which interval of the sorted `bounds` each value falls in |

### Grouping and joins

| Lub | APL | SQL | Meaning |
| --- | --- | --- | --- |
| `key(f, keys, values)` | `⌸` | `GROUP BY` | apply `f` to the values of each distinct key |
| `t:key(cols, aggs)` | `⌸` | `GROUP BY ... SELECT aggs` | the table form |
| `t:compress(mask)` after `key` | — | `HAVING` | filter groups |
| `t:join(u, on)` | — (built on `index_of`) | `INNER JOIN` | rows matching on the key columns |
| `t:left_join(u, on)` | — | `LEFT JOIN` | unmatched rows of `t` get missing values |
| `t:semi_join(u, on)` | — | `WHERE EXISTS` | rows of `t` with a match (`member`) |
| `t:anti_join(u, on)` | — | `WHERE NOT EXISTS` | rows of `t` without a match |

A composite key is an ordered tuple of fields from independently typed columns. Compare corresponding fields in their declared types. Duplicate keys require all matching row pairs. A sorted interval lookup can find each matching range; execution cost also includes emitting every output pair.

## Rules that keep results deterministic

Lub's builds and Eidolon's agents depend on the same input always giving
the same output, so these orders are part of the specification:

- **`grade` is stable:** equal cells keep their original order, as in APL.
  SQL leaves the order of ties unspecified; Lub does not.
- **`unique`, `union` and `key` keep first-appearance order.** Groups come
  out in the order their keys first appear. Sorting is always explicit.
- Numeric grouping, overflow and reproducibility follow the contracts below.
- **Comparisons of floats** in `grade`, `unique`, `index_of` and `key` use a
  total order: `-0` equals `+0`, and every NaN equals every other NaN and
  sorts after all numbers.

## Observable behaviour

### Reductions and scans

`reduce(f, a)` folds each selected axis from the right. For three elements
the inner call is `f(b,c)`, followed by `f(a,result)`. A checked operation
may trap at either call. The existing identity and missing-value rules apply.
`scan(f, a)` gives the right reduction of each successive nonempty prefix.
For subtraction over `[10,7,2]`, the reduction is 5 and the scan is
`[10,3,5]`. The initial generic scan supports pure callbacks; effectful
scan callbacks require a specified invocation order and count before admission.

Named integer `sum` skips missing elements, computes the mathematical
total, and checks the declared result type once. An all-missing or empty
input gives missing. For an i64 result, `[MAX,1,-1]` sums to MAX and
`[MAX,1]` overflows. A two-word accumulator suffices for 64-bit elements
and a 64-bit element count. Checked generic addition retains its per-call
overflow semantics.

Named floating-point `sum` requires a single versioned scalar algorithm:
specify block length, traversal, rounding at each addition, pairing of
block totals, treatment of an odd tail and placement of missing elements
before freezing its golden bits. Scalar, SIMD and parallel kernels must
match those bits, including for cancellation across block boundaries.

### Table keys and materialisation

Store each string column as offsets into a byte buffer with optional
validity. Compare strings by bytes in lexicographic order. Empty strings
are present values. Group missing keys together when their other fields
match. Equality joins require every key field to be present and equal.
Enumerate results in left input order, then right input order within each
match. A left join emits one missing right side for an unmatched left row.
Check output cardinality, byte-size arithmetic and the job's allocation
budget before materialising results. Failure leaves both inputs intact.

A scalar reference must pass this file-table fixture. Let N be exactly
2^53. The left rows (extension, i64 size), in order, are
`[("x",N), ("",1), ("x",N+1), (missing,2), ("x",N), (missing,3)]`.
Group by extension in first-appearance order. The expected rows
(extension, sum of sizes, row count, present extension count) are
`[("x",3*N+1,3,3), ("",1,1,1), (missing,5,2,0)]`.
Here `count()` counts rows and `count("ext")` counts present values.
Filtering to present extensions and sorting totals descending gives
`[("x",3*N+1), ("",1)]`.

Join on both fields against right rows
`[("x",N), ("x",N+1), ("x",N), (missing,2), ("x",N)]`.
The expected inner-join row pairs (ordinary indexes) are
`[(1,1),(1,3),(1,5),(3,2),(5,1),(5,3),(5,5)]`. The left join also
retains rows 2, 4 and 6 at their input positions with missing right fields.

### Positions across tiers

Index vectors carry position semantics. The same position reads as 1 in
ordinary code and 0 in systems code for the first row. Implementations
can store zero-based offsets and convert at observation. The lookup miss
reads as length+1 in ordinary code and length in systems code. Subscripting
with it fails bounds checking. Joins carry match validity separately.

Grade `[20,10]` in ordinary Lub, apply the permutation in systems Lub,
and return it: the observed indexes are `[2,1]`, `[1,0]`, then `[2,1]`,
and both tiers select `[10,20]`. Also exercise an empty input, repeated
positions, a lookup miss in each direction and a plain i64 vector whose
numbers survive both crossings unchanged.

### Effects, fusion and bounded output

APL expression evaluation proceeds right to left. Reduction grouping is
defined above. `each` traverses elements in logical row-major order.
Fusion must preserve callback order and count, the first reported trap
and its location, and caller-visible writes up to failure. Compare scalar
and fused execution with two logging callbacks, competing traps in
successive operations, and overlapping input and output views. Use scalar
execution whenever an optimisation cannot preserve those observations.

The first Eidolon-facing kernel is bitmap `where` into caller-owned
storage. Count live positions within the logical bit length. If capacity
is insufficient, return the required count and leave the entire output
untouched. Check empty, partial-byte, exact-capacity and one-short cases
with guard values around the output. For logical bits `[1,0,1]` the systems
result is `[0,2]`; capacity one reports two and preserves the guard values
and output slot.

## Glyphs

Names are primary. A glyph may be used instead of a name, in Lub-dialect
chunks only, when **its use matches the Lub function exactly**: the same
operation, the same valence (monadic or dyadic) and the same result as APL
gives with the tier's index origin. The tables above list every alias.

- A glyph is not supported if it is already a Lua or Lub token (`,`, `/`,
  `\`, `~`, `|`, `*`, `-`, `+`, `<`, `>`, `=`), or if APL dialects disagree
  about its meaning (monadic `↑`, for example).
- Glyphs are called like functions: `⍋(sizes)`, `⍴(shape, a)`. For an
  operator glyph the function comes first: `⌿(add, a)`, `⌸(f, k, v)`.
- **Infix use** is never part of Lub's own grammar. Mixing APL's rule (no
  precedence, right to left) with Lua's precedence would make expressions
  such as `2 × 3 + 4` mean different things in the two languages. Infix APL
  is available instead inside [APL expressions](#apl-expressions), where
  APL's rules apply exactly.
- The formatter can convert between names and glyphs in either direction,
  so neither style is locked in by the source.

## APL expressions

`apl[[ ... ]]` is an expression written in APL, with APL's own rules, inside
Lub code:

```lua
local mask   = apl[[ sizes > 1E6 ]]
local big    = apl[[ mask / names ]]
local totals = apl[[ exts {+/⍵}⌸ sizes ]]
local scaled = apl[[ 2 × 3 + 4 ]]           -- 14, as in APL
```

### Rules inside the delimiters

- **APL's grammar and evaluation:** infix functions, no precedence, right
  to left, monadic and dyadic forms, operators binding to their operands,
  strands (`1 2 3`), high minus (`¯1`), parentheses, `⍬`.
- **Every relevant glyph is available, including those that are Lua or Lub
  tokens outside the delimiters,** with its APL meaning: `,` `/` `\` `~` `|`
  `*` `-` `+` `<` `>` `=` as well as `⍴ ≢ ⍪ ⌽ ⊖ ⍉ ↑ ↓ ⍳ ⍸ ∊ ⍷ ∪ ∩ ⍋ ⍒ ⌿ ⍀`
  `× ÷ ⌈ ⌊ ⍟ ○ ! ∧ ∨ ⍲ ⍱ ≤ ≥ ≠ ≡`, the operators `¨ ⍨ ∘ ⍤ ⍥ ⍣ ⌸ ⌺ .`
  and `∘.`, and `⊣ ⊢`. For example, `|` is residue, `~` is not and
  without, `*` is power, and `,` is ravel and catenate.
- **The reference is Dyalog APL** (version 19), configured with
  `⎕IO` equal to the tier's index origin, `⎕ML←1`, and `⎕CT←0` and
  `⎕DCT←0` so that comparisons are exact, as everywhere else in Lub. These
  are all standard Dyalog settings, so where the semantics below do not
  differ, an expression gives the same result as Dyalog.
- **Names** inside the delimiters refer to Lub variables in scope. A Lub
  function used as an APL function is called with one argument in monadic
  position and two (`⍺`, then `⍵`) in dyadic position.
- **Local assignment and statements:** `x←expr` creates a name local to the
  block; `⋄` separates statements; the block's value is the value of its
  last statement. Nothing inside the block can assign to a Lub variable
  outside it: results leave only as the block's value.
- **Direct functions** (`{⍺+⍵}`, a single expression using `⍺` and `⍵`) are
  supported. Guards (`:`) and self-reference (`∇`) are deferred.

### What is excluded, and the intended differences from Dyalog

- **Excluded, as compile-time errors:**
  - `⍎` (execute) and anything else that evaluates text at run time;
  - `?` (roll and deal), which needs entropy; a granted random source may
    allow it later;
  - all system names (`⎕` and `⍞`), and input and output;
  - `⍕` (format) pending a formatting contract;
  - any operation whose argument or result would be a nested array, such
    as `⊂`, `⊃`, `⊆`, monadic `↑` and `↓`, and `⍳` of a vector. These
    follow whatever is decided for [nested arrays](#open-questions).
- **Integer overflow:** Dyalog silently converts an overflowing integer
  result to floating point. Lub does not: overflow follows the tier's
  integer rules (an error in ordinary code, a trap in systems code).
- **Element types:** Lub arrays have fixed element types (`u8`, `i64`,
  `f64` and so on), while APL chooses representations internally. The type
  of each result follows Lub's rules for element types, so a result can
  differ from Dyalog's only where Dyalog's value would not fit Lub's type,
  and that case is an error, never a silent change.

### How it is compiled

- `apl[[ ... ]]` is already valid Lua syntax: a call of `apl` with a long
  string. In a Lub-dialect chunk, when `apl` names the built-in (it is not
  shadowed by a local), the compiler treats the string as APL source and
  **parses it at compile time through staging.** There is no parsing and no
  evaluation at run time.
- Long-bracket levels work as in Lua: `apl[==[ a[b[1]] ]==]` may contain
  `]]`.
- The block lowers to the same array operations as the named functions, so
  it fuses in systems code and dispatches built-ins to native kernels in ordinary code. User callbacks retain their observable effects.
- Errors point at the glyph inside the block, and name the APL construct.
- Under the kernel profile, a block that would allocate is a compile-time
  error, as for the named functions.

## The systems tier

- **Multi-dimensional arrays and shaped views** generalise `[N]T` and
  `[]T`: `[N, M]T` is a value with a static shape, and `[,]T` is a view of
  rank 2 whose shape is known at run time (`[,,]T` for rank 3), held as a
  pointer, a shape and strides. Indexing and slicing are bounds-checked, as
  for one-dimensional views. This syntax is provisional, like the rest of
  the [systems types](systems-types.md).
- **Fusion by staging:** element-wise expressions, `reduce`, `scan`,
  `compress` and `where` are generated by staging (P3), specialised for the
  element type and the shape's rank, and fused so that intermediate arrays
  are not created.
- **Hardware profiles** select the vector instructions (P9); the source and
  the results do not change.
- **The kernel subset** never allocates: views, element-wise operations
  into caller-supplied output, `reduce`, `scan`, and `where` over bitmaps
  writing into a caller-supplied buffer.

### Systems kernels as built

`systems/array.lub` holds the operations that need no staging, written by
hand in M1 Lub. `lub1` compiles one chunk, so a program uses them by
appending its own code to that file. When staging exists (P3), these are
the reference that generated and fused kernels must match, value for
value and trap for trap.

- **Scope:** one-dimensional views of `i64`, plus `f64` for `grade`;
  bitmaps (one bit per element, least significant bit first) for masks
  and `bool` results; the systems index origin, 0.
- **Operations:**
  - **structure:** `iota`, `reverse`, `rotate`, `take` (overtake pads
    with 0, as APL does), `drop`, `cat`;
  - **reductions:** `reduce` and `scan` with an `fn(i64, i64): i64`;
  - **named aggregates:** `sum` (exact, through a two-word accumulator),
    `sum_valid` (with a validity bitmap), `min`, `max`;
  - **selection:** `where`, `compress`, `replicate`;
  - **order and search:** `grade` and `grade_down` (stable, for `i64`
    and `f64`), `interval_index`, `index_of`, `member`;
  - **sets:** `unique_mask`, `unique`, `union`, `intersect`, `without`;
  - **grouping:** `key` (groups and first positions, in
    first-appearance order), `group_sum`, `group_count`.
- **Contracts:**
  - An output too short for a result whose size the inputs fix traps
    through the checked view `sub`, and so do inputs whose lengths must
    match.
  - A bounded result returns the count it needs and writes nothing when
    the output is shorter, as the bitmap `where` contract above requires.
  - Data-dependent failures are errors from one set, `ArrayError`:
    `Missing` (the sum or minimum of nothing), `Overflow` (a total that
    does not fit `i64`) and `Domain` (unsorted interval bounds, a
    negative count, a group number out of range).
  - A mask writer changes only the bits below the logical length.
  - `f64` order is the total order above.
- **Complexity:** the reference favours being obviously right. Search,
  set and grouping operations compare every pair (quadratic), and `scan`
  re-reduces each prefix, because a callback need not be associative.
- **Tests:** `tests/arrays/kernels.py` builds driver programs that call
  every kernel on generated inputs, about 860 cases per seed. Each driver
  prints results with the whole output buffer, guard cells included, and
  the output is compared with an independent Python model and the spec's
  worked cases. Inputs are statics with array literals, and each error is
  caught with `catch` and printed by its tag, so the model checks which
  error, not only that one happened. It also checks five traps and a reproducible Eidolon
  build of every driver.
- **Not yet:** other element types, shaped views and rank, element-wise
  operations (they need generics or staging), `expand`, `outer`,
  `inner`, `stencil`, `power`, `each`, `rank`, string columns and
  tables, and missing values beyond `sum_valid`.

## The ordinary tier

- An array is a value of its own type, holding typed elements in one buffer.
  Built-ins dispatch to systems-tier kernels. A user callback may incur interpreter work per element.
- Arrays and tables are shared across isolates by transferring their
  buffers' ownership, or by freezing them.
- In the shell, tables are what pipelines carry, and the terminal renders
  them.

## Decisions recorded

Agreed by Earnest on 5 December 2026:

1. **Names are primary.** Glyphs are supported where a glyph's use matches a
   Lub function exactly, one to one.
2. **The full data-query set is included:** everything APL and SQL have in
   common, not only numeric arrays.
3. **Infix APL is included, inside delimited APL expressions**
   (`apl[[ ... ]]`), with APL's own rules and every relevant glyph,
   including glyphs that are Lua or Lub tokens outside the delimiters.

4. The reduction, table-key, cross-tier position, callback and bounded-output contracts in [Observable behaviour](#observable-behaviour) are accepted.

## Open questions

Each has a recommendation that Earnest has not yet confirmed.

- **Persistence.** *Recommendation: yes.* Store a table as a small manifest
  object listing one EidolonFS object per column, with element types and
  validity bitmaps. Generations version a table; deduplication shares every
  unchanged chunk of an appended-to column; columns can be mapped read-only
  without parsing once Eidolon's shared-mapping rules exist. This needs a
  canonical encoding (fixed byte order and layout), and tables below a size
  threshold are stored inline as one object.
- **Range and as-of joins.** *Recommendation: yes, right after equality
  joins.* They cost a sort and a search, using `grade` and
  `interval_index`. Eidolon's data is mostly ordered in time (logs,
  receipts, generations, accounting), and an as-of join answers "which
  generation was live at time t" for a whole column at once. General
  joins on arbitrary conditions are not added; `outer` followed by
  `compress` expresses them, with their cost visible.
- **Nested arrays.** *Recommendation: one level of list columns, not
  general boxing.* As in Apache Arrow, a list column is an offsets array
  plus one flat array of values. It covers tags and groups
  kept as values, without a pointer per element. APL's arbitrary nesting
  stays out.
- **Missing values in the systems tier.** *Recommendation: explicit only.*
  A plain view stays a pointer and a length with no hidden validity bits.
  Systems code that handles data with missing values uses an explicit
  masked type (a view paired with a validity bitmap), and kernels that
  accept missing values say so in their types. The ordinary tier's arrays
  convert to and from that pair at the boundary.
