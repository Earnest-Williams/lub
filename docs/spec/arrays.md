# Arrays and tables

**Status: draft, 5 December 2026. Nothing is implemented.** The direction
is agreed (see [Decisions recorded](#decisions-recorded)); the details below
are a first draft. Function names and the exact glyph list may change before
the ordinary-tier half is frozen (P7).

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

1. **They make the interpreter fast without a JIT.** The interpreter pays
   its overhead once per array operation, not once per element; the
   element loops run in compiled systems-tier code. Data work in the shell
   gets most of a JIT's benefit while the JIT stays gated on a workload
   (roadmap, P10).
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
  to `u64`), `f32`, `f64`, and **`bool`, stored one bit per element**. Exact
  64-bit integers are available in both tiers.
- **Rank:** 0 (a scalar) and up. Scalars, vectors (rank 1) and matrices
  (rank 2) are the common cases; nothing limits rank to 2.
- **Major cells:** the sub-arrays along the first axis. The rows of a matrix
  are its major cells. Operations such as `grade`, `unique` and `index_of`
  work on major cells, so a matrix of key columns sorts, deduplicates and
  joins on whole rows (composite keys).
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
  are missing, as SQL gives `NULL`. `tally` counts all elements.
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

A join on several columns is a join on the rows of the matrix those columns
form, using major cells. Joins that match one key to many rows use
`grade` and `interval_index`, so their cost is a sort, not a nested loop.

## Rules that keep results deterministic

Lub's builds and Eidolon's agents depend on the same input always giving
the same output, so these orders are part of the specification:

- **`grade` is stable:** equal cells keep their original order, as in APL.
  SQL leaves the order of ties unspecified; Lub does not.
- **`unique`, `union` and `key` keep first-appearance order.** Groups come
  out in the order their keys first appear. Sorting is always explicit.
- **Floating-point reductions use one specified order:** the array is split
  into fixed-size blocks, each block is reduced left to right, and the
  block results are combined in a fixed binary tree. The result is
  bit-identical whatever the SIMD width, core count or tier. Integer
  reductions are exact and need no such rule; they follow the tier's
  integer arithmetic rules on overflow (in the systems tier, a trap unless
  a wrapping function is used).
- **Comparisons of floats** in `grade`, `unique`, `index_of` and `key` use a
  total order: `-0` equals `+0`, and every NaN equals every other NaN and
  sorts after all numbers.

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
- **Infix use** in APL style (`a ⍴ b`, with right-to-left evaluation) is
  not part of this draft. It needs precedence rules that interact with Lua's
  grammar, and is an [open question](#open-questions).
- The formatter can convert between names and glyphs in either direction,
  so neither style is locked in by the source.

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

## The ordinary tier

- An array is a value of its own type, holding typed elements in one buffer.
  Each array operation is a single call into a systems-tier kernel, so the
  interpreter's cost is per operation, not per element.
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

## Open questions

- **Infix glyphs:** whether `a ⍴ b` style is ever wanted, and with what
  precedence.
- **Nested arrays:** whether APL's boxed arrays are needed beyond tables.
- **Missing values in the systems tier:** whether shaped views carry a
  validity bitmap, or only the ordinary tier does.
- **Joins beyond equality:** range and as-of joins (common in time series)
  could build on `interval_index`.
- **Persistence:** whether a table can be stored as EidolonFS objects (one
  object per column) and mapped back without parsing.
