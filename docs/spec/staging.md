# Compile-time staging

**Status: proposed P3 specification, 7 December 2026. Not implemented.**
The bootstrap subset does not need staging. P3 supplies systems constant
evaluation and specialization through the IR interpreter. Executing
ordinary Lub macros waits for Lub's own VM in P5. Neither path runs an
upstream Lua/Luau VM.

## Decisions for Earnest

The rules below use these recommendations. Approving the draft would
settle them for the first implementation only.

| Decide | Recommendation |
| --- | --- |
| Surface spelling and scope | Use contextual `quote(EXPR)` and `quote do ... end` with `[expression]` escapes, `comptime function` for stage-only helpers, and an explicit `specialize` request. Keep the forms in Lub chunks; do not reserve new words in Lua or Luau. |
| Hygiene and deliberate capture | Bind ordinary identifiers hygienically. Pass a resolved caller expression or binding as an explicit argument to a generator; do not offer a spelling-to-caller-lookup escape in P3. |
| Type reflection and generic interface | Pass an opaque checked type as `type(T)`, using this form only in staging contexts. Expose size, alignment and equality; defer field enumeration, textual type construction, and generic inference. Use explicit specialization requests, not overload resolution. |
| Compile-time capabilities | A fresh deterministic evaluator with the named pure library subset and a pinned read-by-name API. No runtime imports by default, native calls, dynamic evaluation, or writable/output handles. |
| Resource policy | One instruction and cumulative allocation budget per requested root specialization or constant, shared with nested expansions; a separate aggregate build budget. Count semantic operations, not optimized instructions or elapsed time. Use the proposed starting limits below, as versioned build inputs, and measure against the staged-array fixtures. |
| Reuse and recursion | Memoize successful specializations by exact inputs; diagnose an active-key cycle. Admit normal recursion inside a generated function once it has a checked signature; recursion between expansion requests must use distinct keys and remains bounded. |

## Front-end contract

The lossless [syntax tree](syntax-tree.md) keeps the whole quote, escapes
and original token spans. The resolved tree uses distinct staging and
runtime environments:

- In Lub contexts, a quote is a syntax value, never a runtime value. The
  statement form is a block splice, not a function and not a second scope;
  an explicit quoted `do ... end` still creates a block. An expression
  splice replaces exactly one expression. There is no implicit
  statement-to-expression conversion.
- In an ordinary expression-primary slot in a quote, `[e]` splices an
  expression. In a statement slot, a standalone `[e]` splices statements.
  In a type slot it splices a type. Existing brackets after a prefix
  expression (indexing), and the `[key] = value` table-field form, retain
  their usual grammar. At quote depth zero the ordinary grammar is
  unchanged. An escape expression is evaluated at the immediately
  enclosing stage; another nested quote introduces its own depth.
- Two lexical cases are still open and must be settled before the parser
  is written. First, a statement splice on the line after a statement
  that ends in an expression (`local y = x` then `[e]`) reads as indexing
  `x[e]` under the rule above, the same ambiguity Lua has with a line
  starting `(`; the draft needs either a required `;` or a diagnostic.
  Second, an escape whose expression itself starts with `[` (for example
  a nested escape, `[[e]]`) begins a Lua long bracket; the draft needs
  a spacing rule or a different escape spelling.
- A splice accepts a syntax value of the required kind. With an expression
  expected, a checked scalar value (`nil`, boolean, numeric scalar or byte
  string) may also become a literal. Quoting never reparses a string as
  Lub source. A table of syntax nodes is not implicitly a block, and a
  type is not a runtime literal.
- Resolve names in quote bodies in their definition's runtime lexical
  environment; introduce fresh binding identities for declarations in
  each emitted copy of a quote, including references to those declarations.
  Escape expressions resolve in the enclosing evaluator's environment.
  Spliced syntax retains its own resolved bindings. At the insertion
  site a binding that has gone out of scope or cannot legally be captured
  is an error, not a lookup by spelling. Compiler-generated names cannot
  be exported as user-visible names without an explicit declaration.
- Stage-only names are not runtime bindings. The evaluator can inspect
  an explicit checked type or opaque syntax argument, never the runtime
  value of a captured local. The resulting function can refer to a legal
  runtime binding; evaluation itself cannot read that binding.
- A specialization request supplies a generator, a declared systems
  signature and explicit stage arguments. The following are draft forms:
  `specialize(signature, generator, ...)` in a stage expression, and
  `type(T)` to supply a checked type. The signature may be assembled from
  stage-supplied types. The result is a reference to that checked runtime
  function, not to the generator closure. A generator returns a block
  whose parameter bindings are supplied to it as syntax arguments by the
  specialization request, in declaration order, before explicit arguments.
  Parameter expressions are not evaluated until the generated function
  is called.

For example, this is a block-producing sketch (the systems signature
supplies `arg`, which names its runtime argument):

```text
comptime function increment(arg, delta)
  return quote do
    local result = [arg] + [delta]
    return result
  end
end
```

Specializing an `(i32) -> i32` signature with integer `2` emits an
ordinary checked systems addition and return. A caller local also named
`result` does not collide. The same generator specialized with `"2"`
instead of integer `2` fails at specialization checking; it does not
coerce the string or emit a partly checked function.

## Evaluation and build inputs

1. Resolve declarations/imports and check the stage declarations needed
   for the request. The contextual `type(T)` form supplies a real
   checked type only in a type-argument position of a staging request;
   ordinary calls of the `type` function keep their meaning. Lower a systems constant to checked IR and interpret
   it with target semantics, not the host ABI. For an ordinary macro,
   compile the stage function through the normal checked ordinary path
   and run it in a restricted Lub VM profile. A user macro that needs
   the VM is diagnosed as unavailable until P5, not run with a substitute
   interpreter. Systems evaluation rejects unsafe operations, raw
   addresses, volatile/MMIO, runtime storage and external calls even
   when the same IR can emit them at runtime. P3 can run built-in
   generators over checked IR and type data; use the same type-argument
   interface and checker for the P3 generic-container and array cases.
2. Freeze the declared input manifest before executing anything. The
   only file interface is `input.read(name)`: exact case-sensitive
   logical name to immutable bytes, after verifying the manifest's
   SHA-256 pin. Names are exact manifest keys, not OS paths to resolve.
   No path traversal, enumeration, environment access or filesystem
   fallback. Missing names and digest mismatches are errors. Includes
   and imported generator definitions resolve through the same pinned
   build inputs, not a mutable search path.
3. Run the generator, splice its result into the resolved tree, resolve
   new staging requests in stable declaration/source order, and check
   the complete generated function against the signature, capture rules,
   types, effects, target and ABI before IR emission. P3 does not invent
   P6's effect types: enforce effect restrictions already defined for
   the target and stage profile; no function whose effects are unknown
   may run at compile time.
4. Only after success publish the checked specialization and build
   artifacts. A trap, budget error or invalid generated body cannot
   publish a cached function or replace the prior build output.

The initial ordinary stage library consists of basic string operations
(length, byte/char, sub, literal find, concatenation), array-table
operations (insert, remove, concat, stable sort with a checked
deterministic comparator), checked integer math and binary64
arithmetic, comparisons, floor and ceil. These operations are defined
on byte strings and numeric values; no locale-sensitive conversion,
transcendentals without a deterministic implementation, entropy,
wall clock, FFI, coroutine, general iterator over host state, outgoing
I/O, or ambient runtime capability. The evaluator admits pure code
and its own local mutation; it never mutates a runtime object. Stage
evaluation rejects weak tables and finalizers. Use strict binary64
semantics at the defined operation points (no host extended precision,
implicit reassociation, or implicit multiply-add); canonicalize NaN
when encoding stage values or constants and preserve signed zero.

Array traversal is increasing index. General map traversal in the
stage profile uses only scalar keys: booleans in `false,true` order,
then numbers in numeric order (numerically equal keys compare the
same), then strings in unsigned byte order. Reject NaN keys and
reference-keyed map iteration. Sorting, concatenation, and other
library walks are metered; they cannot be single unbounded evaluator
steps. Pointer identity, hash layout and host allocator addresses
do not order outputs. This profile does not change ordinary runtime
`pairs` semantics.

## Budgets and repeatability

The metering unit is one executed instruction in the versioned canonical
stage evaluator, before optimization. Use the canonical non-fused IR
form for systems constants and canonical VM instructions for ordinary
stage code. The meter version is part of the compiler revision.
Parsing of declared input by a built-in (including APL),
splicing, and other work outside the evaluator's instruction stream
must charge an explicit deterministic rule. The first schedule charges
at least one unit per node visited, element visited/comparison, or
input/output byte examined or copied, including slices and concatenation.
Do not charge an implementation-dependent count of host allocations or
garbage collection passes. The canonical stage allocator charges each
logical allocation in bytes (including evaluator objects, scratch and
stack growth, syntax and output storage) before making it. Freeing or
collecting does not refund cumulative bytes. Reuse of buffers and reuse
of cached results must not reduce the logical charge. Checked
subtraction before an operation avoids budget-counter wrap; reaching
zero succeeds only if there is no next charge.

Proposed defaults: per requested root 1,000,000 work units and 16 MiB
of allocation; build total 10,000,000 units and 128 MiB; at most 128
nested calls/expansions, independently limited before using the host
stack. A per-root charge also consumes the build allowance. Root order
and charge schedule must be fixed across threads; first implementation
is single-threaded. Stage budgets are compiler inputs. The runtime
[countdown poll](../decisions/0003-polls-count-down.md) is a separate
protocol and never supplies elapsed time as stage budget.

A specialization's identity names the generator and its specialization
arguments; its revision binds checked source, dependent revisions and
canonical arguments. Its cache key adds the compiler/meter revisions,
dialect/edition, target and hardware profile, settings (including
budgets), declared manifest and optional PGO inputs. Start with the
whole manifest, not an observed-read dependency trace. Canonicalize
argument types by checked identity and revision, and syntax by
structure and resolved bindings, not addresses. Retain origin spans
separately; cache hits must compose the current request site with
the template spans. A hit replays the recorded deterministic charges
in logical order, or is recomputed when it cannot replay them (for
example, to locate the exact point a reduced remaining budget is
exhausted). A cold or warm cache cannot change pass/fail or the reported
failure site. A request for a key already on the current expansion
stack is a cycle even if the cache contains a prior build's result.

## Diagnostics and phase checks

Use half-open byte ranges as in the [syntax tree](syntax-tree.md).
Keep the most specific original or generated span, the quote/splice
that supplied it, and the ordered specialization chain to the user
call site. An error in spliced input retains that input's original
span and names the splice site. Proposed stable codes:
`stage_wrong_kind`, `stage_runtime_capture`, `stage_input_undeclared`,
`stage_input_hash`, `stage_effect_denied`, `stage_unavailable`,
`stage_cycle`, `stage_work_limit`, `stage_allocation_limit`, and
`stage_depth_limit`; type/ABI errors keep their ordinary diagnostic
code plus origin notes. Do not emit source merely to reparse it and
lose binding and origin information.

P3 checks must independently demonstrate:

- one generic container with three distinct checked element types;
  an incorrect fourth instantiation names both the quote and request;
- same-spelling locals in caller and quote, copied/nested quotes,
  deliberate capture via a syntax argument, and an out-of-scope splice;
- constant layout and trap results matching the named target; a
  specialization rechecked when its type, profile or declared input changes;
- undeclared read, wrong digest, attempted side effect, exact work and
  allocation boundaries, a cycle and deep expanding keys; no output
  publication on any failure;
- byte-identical outputs across distinct workdirs and environment/ASLR
  layouts and the same diagnostic and pass/fail with warm and cold
  caches; compare budgets at unit and byte boundaries;
- the systems examples in [arrays](arrays.md), including checked traps,
  stable operation order and the no-allocation kernel profile. A fused
  implementation obeys those observable rules. Test with hand-written
  expected values independently of the shared compiler.
