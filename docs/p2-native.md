# Native P2 lowering and x86-64 emission

The frozen assembly seed builds the first compiler. For both S3 and
`--!lub` chunks, lub1 attempts whole-function lowering before
emitting its prologue. A successful lowering always goes through the
native verifier. Unsupported forms reset the parser to the start of the
function and use the direct compiler. In `--!lub` mode the direct path can
still lower individual expressions through the IR. Verification failure stops compilation.

## Reproduce locally

Run `python3 -B tests/p2/check.py` from the repository root. This
builds a seed, a native verifier harness, Linux scalar and AVX2 compilers
and the Eidolon compiler in a temporary directory. The Linux scalar fixtures and native verifier run on the host. The gate
requires deterministic IR and ELF output for the systems forms, L8 and
L9 programs and P2 fixtures. It compares dumps across all three builds.
The J7 scalar and AVX2 sources each use their matching hardware profile.
The J7 runtime suite checks output and vector register liveness.

The bootstrap gate builds a second compiler with the dump unit replaced
by `tests/p2/native/coverage.lub`. It refuses fallback and lists each
verified function in declaration order. It compiles the original Linux,
AVX2 and Eidolon source manifests and compares every name and the entire
output ELF with the ordinary build. These are builds of compiler variants
on Linux. Running the compiler inside Eidolon is a separate milestone.

To require whole-function coverage and inspect one systems program, put
`--!dump` immediately after the first line, using LF line endings.

```sh
set -eu
work=$(mktemp -d)
sh tools/build_lub1.sh "$work/lub"
sed '1a--!dump' tests/p2/errors.lub | "$work/lub" >"$work/image" 2>"$work/ir"
python3 tools/p2_ir.py <"$work/ir" >"$work/again"
cmp "$work/ir" "$work/again"
chmod +x "$work/image"
"$work/image"
```

Check the exit status before using either stream. A function requiring
the direct path fails dump mode with its name. A preceding function's
dump can already be on standard error.

## Canonical diagnostic modules

Use the same compiler to emit a module from an unmodified LF-terminated
`--!lub` source. The second invocation needs only the saved module.

```sh
python3 -B tools/p2_module.py --compiler "$work/lub" <tests/p2/unwind.lub >"$work/module"
python3 -B tools/p2_module.py <"$work/module" >"$work/verified"
cmp "$work/module" "$work/verified"
```

The driver requests whole-function lowering and a token table with
`--!dump` and `--!sites`. It checks the compiler exit status before
printing anything. The native platform unit supplies the target and
the hardware unit supplies the profile. The ordinary dump remains
target-independent. A scalar module cannot contain vector operations.

The `lines` row gives the original byte length and zero-based starting
offsets of lines. Each value and terminator ends with two half-open
ranges, `site line:column-line:column span line:column-line:column`.
Lines and UTF-8 byte columns start at one and exclude the inserted
directives. The site identifies the original diagnostic token. The span
covers the expression from its first token through its last, including
grouping parentheses. For `40 + 2` the site is `+` and the span is
`40 + 2`. Operations sharing a site can have different spans. In
`(a and b)` the guard covers `a and b` and the join includes the parentheses.

Checked assignment addresses cover the destination. Control terminators
and synthetic operations without an expression use their triggering token.
Emission checks lexer boundaries. The standalone reader checks the line
map, site containment and nesting of consumed operands. Checking exact
provenance requires the original source. The ordinary `--!dump` format
and runtime trap offsets are unchanged.

Within each function the printer visits successors in reverse edge-record
order, including handled errors, and prints the reverse of DFS finishing
order. Entry comes first. Unvisited components follow in native root
order, preserving unreachable code. The `layout` row maps printed block
numbers to native positions, which retain fallthrough, lexical scopes
and paired store constraints. Expression definitions, block arguments
and effects have separate dense numbering in printed definition order.
The reader restores native order, runs the ordinary verifier and requires
the canonical reprint to match every input byte.

### Module declarations

The compiler emits these tables with the lexer sites. The module printer
places them after the record layouts and before function bodies. The
standalone reader checks the tables and all references to them.

| Row | Fields |
| --- | --- |
| `names` | Record type ID, record name and field names in layout order |
| `errors` | Zero-based error group ID, group name and tags in declaration order |
| `global` | Static index, name, type ID, element count and byte offset in static storage |
| `init` | Absolute byte offset, leaf type ID and nonzero initializer bits as a signed decimal integer |
| `literal` | Lexer token index, byte offset in the literal pool and decoded bytes in lowercase hex, with `-` for an empty string |

A positive element count identifies a scalar array. Otherwise the type
describes the entire object, including nested arrays and records.
Initialization starts with zeroed storage. Sparse writes are sorted by
offset. They must land at the beginning of a leaf of the declared type,
including inside packed records. Padding cannot receive an initializer.
A tag is numbered from one across groups in declaration order. Every
error-valued leaf requires an explicit tag in its allowed group mask.

String loads select a complete pool entry by offset and length.
`write.literal` selects a literal by token index. Empty strings may
share their starting offset with the next entry. Float constants use
eight or sixteen hexadecimal digits after `0x` for the exact binary32
or binary64 representation, including the sign of zero.

### Calling conventions and effects

Canonical function headers, callback types, function addresses and calls
carry `abi=sysv`, a logical signature ID and an effect set. The signature
ID selects the result and argument types. Functions with different
effects can share this type list. A direct call takes its effects from
the named function. Calls through parameters and computed values use
the function value's contract. The reserved `lub` convention is rejected.

The native diagnostic pass tracks direct callers in a bitmap and propagates
each effect backwards until no new caller acquires it. This handles forward
references and recursive groups. The module tool independently reconstructs
the graph and checks the native summaries. The standalone reader derives
the annotations again and requires exact agreement on every row.

| Operation | Printed effect |
| --- | --- |
| `sys_read` | `{read}` |
| `sys_write` or `write.literal` | `{write}` |
| `sys_exit` | `{unknown}` because the profile has no termination effect |
| In-memory mutation alone | `{}` |

`unknown` subsumes all other effects. Every function can trap. The printed
set omits this implicit effect. An empty set still requires ordered call
tokens and stack checks. The analysis includes all lowered operations,
including those in unreachable blocks.

The current source syntax provides unannotated callback types. A call
through one has effect `{unknown}`, including in its callers' summaries.
Taking a known function's address records the function's actual effect
set. The callback type conservatively accepts every effect set.
Source-level effect checking belongs to P6.

## Current representation

- `ir.lub` stores typed expression trees in evaluation order. Numbers
  identify definitions. Each value has a single use, with earlier
  definitions consumed in postorder. Calls and constructors take their
  arguments from the preceding live values in source order. Verification
  builds their operand lists and records last uses.
- `flow.lub` lowers statements and short-circuit conditions into blocks.
  Each block takes an effect parameter. The verifier checks the token
  consumed by every ordered instruction and the token sent on each
  edge. Both arms of a conditional pass the same token. A local must
  have been introduced before a load. Branches cannot skip local
  initialization or enter a polling loop at its unguarded jump.
- `fast.lub` uses a linear scan within each expression. RAX holds the
  latest result. R8 through R11 hold pending left operands. Excess
  operands and values spanning a call spill in nesting order. Arguments
  are staged in frame slots before System V assignment. Records and
  error unions are addresses of memory temporaries.
- After saving RBP, the prologue compares the prospective low address
  against the guard before subtracting the frame size. The displacement
  includes aligned locals, argument temporaries, maximum simultaneous
  pushes, outgoing stack arguments and alignment. The incoming call
  and saved RBP consume 16 bytes before that comparison. The existing
  platform guard must leave headroom for these and trap reporting.
- M1 entry and continuing back edges decrement a counter in the image's
  writable runtime area. Every 1,024 polls the slow path reloads the
  allowance and checks a pending word. This is single-context plumbing.
  No signal handler, scheduler or Eidolon yield service is installed.
  `@nopoll systems function` retains the stack check. Calls from it to
  polling functions, unknown indirect targets or raw I/O are rejected.

## S3 emission

S3 keeps the bootstrap ABI. Calls evaluate arguments left to right, push
one word per scalar and two per byte view, then pop them into up to six
registers. The same helpers handle call alignment, platform I/O stubs,
incoming arguments and conversion traps on both emission paths. S3 uses
its existing stack guard and has no M1 poll counter. The native verifier
checks S3 read, write and exit signatures. A read needs a mutable buffer.
The text dump remains specific to `--!lub` chunks.

## Dump fields

The compact development format uses decimal identifiers and byte
offsets. A token field of -1 means absent. The Python tool parses,
checks and prints these records. It never executes imported IR.

| Record | Fields in order |
| --- | --- |
| array | Static index, scalar element type number and element count |
| record | Type number, size, alignment, packed flag, first field number, then type number, offset, width and alignment per field |
| fixed | Static index and fixed array type number |
| shape | Type number, kind, element or payload type, length or error mask, flags |
| callback | Signature number, result type number and parameter type numbers |
| func | Name, declaration number, result, parameter count, then parameter and local slot types. An optional nopoll precedes func |
| block | Block number and incoming effect parameter |
| param | Value ID, type number and frame home (−1 for no local) |
| use | Definition number and incoming local version used by a load, index, slice or indirect call |
| base | Incoming destination view version used by index.addr |
| bind | Result ID defined by the block's assignment |
| address | Destination ID and address type after a successful address check |
| error | Try definition number and error ID available only on its unwind edge |
| fall, taken | Target block and argument IDs in target parameter order |
| unwind | Try definition number, handler block, outgoing effect token and argument IDs in handler parameter order |
| value | Definition number, opcode, type, two operands, input effect, source byte |
| endblock | Operation, argument, input effect, fallthrough token, taken token, source byte |
| end | Ends one function |

Scalars, pointers, callbacks and views have block-local SSA versions
when the address of the local or parameter is never taken. A view's
pointer and length travel together. Taking the address of the variable
itself keeps the variable in memory. Taking a pointer to an element
does not by itself expose the view descriptor.

The checked destination of an indexed write reads its view in
`index.addr`. The following `index.store` uses the saved address.
The `base` record names the view version at the address check, even
when the right hand side calls another function. Fixed arrays and
static storage have no such version.

Block parameters and outgoing definitions have dense function-wide IDs,
separate from expression and effect numbering. Allocation proceeds in
block order, parameters first, then any error results in expression
order, then the terminator result. A home is optional placement metadata.
The backend reads the successor parameter's home to materialize an
assignment. It never decodes a slot number from a value ID.

The native compiler stores a separate argument list for every fallthrough,
taken branch and handled try. Arguments match parameters by position.
The edge verifier checks arity, types and availability independently of
local slots. Only the sender's parameters and the result available on
that edge may be passed. The lowering verifier additionally checks that
each source binding reaches the intended destination. The text verifier
rebuilds the expected lists from the expression and control flow records.

Positive type numbers use the layout IDs from the function header.
A negative number denotes a destination address for the corresponding
positive type. Zero identifies the error code carried in EAX. Neither
kind needs a local. The backend saves a checked destination on the
machine stack across the right hand side and uses the receiving
parameter's pointee type for the store. An unwind bypasses this store
and sends its own error ID with the pre-assignment values.

The entry includes every eligible argument. Backwards liveness determines
which local values other blocks need. The current lowering emits these
in home order, followed by the destination address or handler code when
present. Each edge has capacity for 129 data arguments alongside its
effect token. The 128-local limit is unchanged.

The fast backend coalesces all versions of a local into one frame home.
It skips the write when the successor does not need the result. The
expression still runs, including its calls, traps and effect tokens.
The dump retains the original load and store records for these effects.
Address-taken locals remain in memory throughout the function.

An ordered operation defines the next effect number. Each new block
starts with a fresh parameter. The fallthrough target is the next
block. Branch arguments name the other target. A return consumes the
last token and has no successors. Literal and static references are
relative to the compiler's current module.

A function with no result has result type `void`. Its `ret` consumes
only the effect token, whether the source has a bare `return` or reaches
the closing `end`. A direct `call void` takes a number in the instruction
sequence but produces no operand. It consumes its arguments and advances
the effect token. The following `endblock next` passes that token to the
next block unchanged. Neither slots nor expressions can have type `void`.

A result of type `!E` has a tag even when success carries no payload.
The dump names this type `result.void.N`. A bare return constructs a
zero tag with `ok.void`. A statement-level `try void` consumes a result,
propagates a nonzero tag through the caller’s return ABI and continues
with `next` on success. The native verifier checks error-set inclusion.

A non-void call used as a statement ends in `drop`. Its result is discarded
after the call consumes its arguments and advances the effect token.
An error union cannot be discarded this way. A systems I/O call uses
`system` with a negative stub number and a checked argument list.

Grouped Boolean conditions preserve short-circuit evaluation. During
lowering, a pending false edge uses 0 and a pending true edge uses -1.
An `and` connects true edges to the next operand. An `or` connects false
edges there. Negation swaps pending destinations. The verifier sees
only resolved edges. Boolean returns and stores select between the two
literal results. A new local gets a slot before branching but its name
stays out of scope until the initializer is complete. In value contexts
`bool.and` and `bool.or` guard the right operand. Each guard names the
matching `bool.join`, which consumes the same guard and the right result.

An `elseif` starts another condition at the same nesting depth. A false
condition enters the next arm. Normal exits from taken arms branch to
the shared continuation. A `break` still targets the enclosing loop.

Each declaration has a distinct slot. An `endblock leave` names the first
local leaving scope and retires it and all later active slots. It passes
the effect token through and emits no instructions. Conditional branches
and loop back edges require identical active slots at both ends. A forward
jump can also drop a suffix of active slots when breaking out of a loop.
Functions needing more than 128 total slots, including parameters and
disjoint declarations, fall back to the direct compiler in normal mode.

Integer negation uses `neg.chk` and consumes an effect token because it can
overflow. Bitwise complement (`bnot`) and floating negation (`fneg`) are
pure. All three preserve the operand type. The integer-only `as` operator
lowers to a pure `cast.wrap`. The checked conversion `conv.chk` retains
its effect token and range trap.

## Arrays and views

The verified path accepts scalar views, including read-only arguments,
and `:view()` on static scalar arrays. The dump keeps `bytes` and
`const.bytes` for byte views. For other elements, `view.N` and
`const.view.N` use the scalar type number N. In record layout rows the
corresponding type numbers are 4096 + N and 4128 + N.

`static.view` names the static and its length. For checked indexing,
slicing and indexed stores, nonnegative operands name local view slots.
A negative operand denotes static array number `-1 - operand`. The
verifiers check the element type against the declaration. `slice.chk` names the view
slot and the upper bound. It consumes the last two operands in source
order and checks the half-open interval before scaling by the element
width. `index.chk` checks and reads an element. The ordered terminators
`index.addr` and `index.store` form a pair. The destination is checked
before evaluating the right-hand side. Its address stays on the stack
until the store, including across calls. Both verifiers reject an edge
that enters the store directly or a pair that targets a read-only view.

## Record pointers and callbacks

A non-null record pointer parameter uses `ptr.N` or `const.ptr.N` where
N identifies the record. A direct call can forward a parameter or take
a record address with `record.addr`. Taking the address of a by-value
parameter produces a read-only pointer. A scalar field write through a
writable pointer uses consecutive `field.addr` and `field.store` blocks
with the same field number. The first saves the destination across calls
in the right-hand side. Branches cannot enter the second block.

A non-null function value uses `callback.N`. A direct call can pass a named function with `func.addr`
or forward a callback parameter. `call.indirect` identifies an immutable
parameter slot and argument count. For a computed callee, `call.value`
takes the callee definition followed by its arguments. Both verifiers check the signature
and forbid indirect calls in `@nopoll` functions.

The P2 gate appends its driver to all of `systems/array.lub` and requires
a complete dump for the combined program on all three targets. It runs
the scalar driver. The separate array oracle can still use the direct
compiler for its generated callers.

## Systems values and cleanup

A `shape` precedes the first function needing that type. Kind 0 describes
a result with its payload and accepted error mask. Kinds 1 through 5
describe pointers, views, fixed arrays, nullable callbacks and error
values. Flag bit 0 denotes nullable and bit 1 denotes read-only.
`data.N` has numeric ID 24576 + N. Record fields and signatures use the
same numeric IDs as the corresponding values.

`array.make` consumes the initializer values or zero-fills a zeroable
element type. `field.init` identifies a record field in evaluation order.
The verifier requires each field exactly once, including explicit zero
values for omitted fields. The operand table is bounded by the expression
arena. The 32-argument call limit does not apply to aggregate literals.
`ptr.addr` and `ptr.store` preserve a checked destination across the
right-hand side, including nested field, element and dereference paths.
`must.chk` checks nullable values. Narrowing uses the same operation.

A catch evaluates the result once into a hidden slot. The result ABI
zeroes the payload on failure. `result.payload` initializes the binding,
`result.failed` guards the handler and `result.tag` supplies its scoped
error value. `widen` preserves bits while checking type compatibility.
`raise` checks that all possible tags belong to the caller's error set.

Deferred statements run in reverse registration order on the exits
that cross their scopes. Returns save the complete value first.
Error-only statements test the saved result. A whole-function `try`
loads the `u32` discriminant explicitly with `result.tag.load`. In the
shared module, `switch.u32` terminates the current block segment.
Its zero edge enters a `continuation` block and passes the result
slot when there is a payload. A separate `result.payload` operation
reads the slot there. The nonzero edge transfers the narrowed tag
and the earlier local versions to the cleanup or shared error return
block. Both edges pass the token produced by the tag load. The
continuation binds that incoming token to its own parameter.

A module block N has entry label `N.0` and consecutive continuation
labels `N.1`, `N.2`, and so on. The switch carries its value ID, tag
operand and input token, then the zero and nonzero labels, edge tokens
and operands. The continuation row defines its label, effect parameter
and optional typed result parameter. Ordinary block edges still name
block numbers, meaning their entry labels. The standalone reader
verifies the branches by reconstructing the native IR and requiring
a canonical reprint, including both labels and edge arguments.

The compact dump pairs the tag load with `result.switch`; the native
emitter keeps the result slot on success and discards outstanding
expression pushes before transferring to the error destination. Ordinary
branches skip the error entry. Expression-only fallback propagates
errors through its direct path.

### Foreign call stack capacity

Both callback opcodes require an immediately preceding
`stack.check.foreign 4096` in verified IR. The x86-64 emitter checks
the active stack limit against the projected pre-call stack pointer
including outgoing arguments and alignment. The direct compilation
path uses the same call emitter. The P2 gate rejects missing and
forged reserve records and checks that a direct call completes under
a stack limit where the indirect call produces an exact stack trap.
The L8 and L9 ABI gates exercise calls to C function values.

The AVX2 profile keeps `v256` local. Loads and stores check a 32-byte
range before accessing memory. An ordered `avx.addr.chk` checks a
writable destination before the store value is evaluated. Both emitters
use the same YMM allocator and post-emission liveness check.

## Verified bounds checks and the check log

After whole-function IR and SSA verification, the native emitter can
omit the unsigned bounds comparison and its trap path for a fixed-size
array. The `fixed-index-v1` pass handles `index.chk`, `index.addr`,
`array.index.chk` and `ptr.index.chk`. It reads the extent from the
declaration or array type. For index `k` or `x & k` it requires a direct
integer constant `k` with `0 <= k < extent`. The latter expression can
set only bits present in the nonnegative mask, so its value is at most
`k`. Calls and other effects in `x` still execute. A write still computes
its destination before evaluating its right-hand side.

The `bounds-v2` pass handles two more cases for `index.chk` and
`index.addr` after verification of the SSA bindings and edges.

- A true fallthrough from `i < #v` proves that a `usize` local `i` is
  within the same view `v`. A positive constant or fixed array length
  on the right can also prove an access to a fixed array at least that
  long. Updating the index invalidates this fact. The next iteration
  gets a fresh proof from the loop test.
- A successful read or destination check proves a subsequent access
  to the same collection at the same local index or nonnegative view
  constant. The first check remains in place. Only the comparison and
  trap path disappear. Loads, stores and index evaluation still run.

The `bounds-v3` pass combines facts across forward edges. Each block
tracks up to 16 simultaneous comparisons, stride signs and prior
accesses in total. When all slots are occupied, new facts are ignored
and accesses without a proof keep their checks. A guard survives a
join only when every incoming edge carries the same comparison. A
prior access can come from different instructions on different paths,
provided every edge proves the same collection and local index or
constant. A missing proof on any edge discards the fact. The join
record covers the source range from the earliest supporting access
through the latest. The verifier reconstructs each predecessor's
contribution before accepting that range.

When an arm of a conditional jumps straight to the loop poll and
has the same live slots, lowering gives that arm its own poll and
back edge. In a function marked `@nopoll` the arm returns directly
to the header. The compiler remaps branch and unwind destinations,
renumbers effects and verifies the graph again before constructing
SSA. If the extra blocks would exceed the arena, the original graph
remains in use. Native emission shares the final poll for a header,
so each continuing path still polls exactly once in a polled loop.

At a loop header the compiler scans through the last back edge and
discards incoming facts that depend on any local written in that
region. This includes every returning arm and nested loop. An outer
index can retain its range throughout an inner loop that leaves it
unchanged. Unwind entries, crossing edges and jumps from outside
into the body invalidate incoming facts.

The header compares an integer local on the left with an endpoint
using `<`, `<=`, `>` or `>=`. Either endpoint
can depend on runtime inputs. The pass learns one-sided bounds from
comparisons on both outgoing edges. For an ascending loop it needs a
lower bound on the initializer and an upper bound on the endpoint.
For a descending loop it needs the opposite pair. It evaluates checked
sums, differences, products and quotients of bounded terms.

The general interval pass tracks validity separately from the endpoint
bits. A signed interval can include −2⁶³ and 2⁶³−1. An unsigned interval
can include 0 and 2⁶⁴−1. An unconstrained input starts with the entire
corresponding 64-bit range. Guard comparisons narrow it using the
operand's signedness. The compiler checks the boundary before adjusting
a strict comparison and uses an unsigned distance to bisect an interval,
including one that crosses the sign bit.

For checked addition and subtraction the pass intersects the interval
of mathematical results with the representable range. An empty
intersection supplies no proof. For multiplication and division it
rejects unrepresentable corners. The generated program still executes
the checked operation before using its result. The module reader uses
Python integers to reconstruct these decisions. The final index bounds
in the native check log still have to fit signed 32-bit words.

Every assignment to the index must preserve the bound opposite the
guard, including assignments before an early back edge or after it on
a different path. A path may also leave the index unchanged. Assigning
to the index invalidates the current fact immediately. The next header
test can establish a new one. Alternate entries, wrapping updates and
unrecognized assignments prevent this induction proof.

For ascending loops with a nonnegative initial lower bound, a checked
polynomial such as `i*i+1` or `i+i*i` preserves that bound. The expression
may contain the index, nonnegative integer constants, checked addition
and checked multiplication. It must include multiplication and retain
a positive-degree term. For any integer `i >= 1` that term alone is
at least `i`, and the result at zero is nonnegative. Native analysis
tracks degree, treating the zero polynomial separately. The module
reader independently tracks positive constant and variable terms.
Multiplication by zero erases both kinds of terms.

For descending loops with a nonnegative guard bound, `i//k` and
`quot(i, k)` with a positive integer constant divisor preserve the
upper bound. Neither rule assumes progress. Both use unit spacing
and leave arithmetic traps intact. They can mix with checked additions
and subtractions in the same direction.

For other recurrences the compiler can prove the whole interval
directly when the simpler rules fail. The candidate range runs from
the initial bound to the last integer allowed by the guard. On each
path the final update must preserve the bound opposite the guard.
If another assignment can follow before the next test, the earlier
update must preserve both ends. A backward scan marks those paths
and treats a nested back edge as a possible further update. The
analysis accepts checked negation, addition, subtraction, multiplication
and integer division. Other operands must be constants or promoted
locals that the loop never writes. This proof uses unit spacing.

The compiler bisects an inconclusive interval and tries both halves.
For example, over `[-1,4]` the update `i*i-i+1` preserves the lower
bound even though the product and subtraction depend on the same
unknown. The same method applies to fixed-array indices. Over this
range `i*i-2*i+1` fits `[0,9]`. The native pass reads the expression
backwards from its result. The module reader walks operand references
and reconstructs the interval using a work list.

During refinement the compiler records the values of affine expressions
at the left and right endpoints of the same input interval. Addition,
subtraction, negation and multiplication by a constant preserve this
relationship. The compiler pairs endpoints before ordering the results,
so `(2*k+3)-(k+k)` yields `[3,3]` even when `k` spans thousands of values.
A product of two varying factors still uses the interval product.
These identities apply only to successful checked operations. Generated
arithmetic and its overflow traps remain in the program.

Each loop proof and each index refinement gets 8,192 value evaluations.
The first interval pays for every value. Subsequent splits reevaluate
only values that depend on the selected input. Cached terms belong to
one expression and one proof. For example, the check for
`a[(j//2)*2-j+(1+1-1)]` with a four-element array and `0 <= j < 1024`
takes seven invariant evaluations and six evaluations per interval
across 1,023 intervals, for a total of 6,145. A failed subinterval or
exhausted budget leaves the runtime check in place.

A divisor can be a runtime expression. Its negative and positive
parts are considered separately. For each part the extrema occur at
the numerator and denominator endpoints, including −1 or 1 where
present. Zero never contributes a successful quotient. A zero-only
range supplies no proof. Floor division rounds toward negative infinity
and `quot` truncates toward zero. For instance, with `i` in `[-15,-1]`
and `d >= 2`, `i//d` falls in `[-8,-1]` and `quot(i,d)` in `[-7,0]`.
Division by zero and signed minimum divided by −1 still trap at the
operator.

The initializer can be a runtime expression. Its interval at the
preheader store supplies the starting bounds. A stride can be a checked
expression over constants and promoted inputs that the loop never
writes. For example, after `if step < 1 then return 0 end`, the pass
can prove the direction of `i = i+(step+1)`. The sign must hold on
every incoming path. Zero can be included because the proof needs no
progress guarantee. The emitted step and loop poll are unchanged.

With a single known initial value, the greatest common divisor of
the constant step magnitudes determines the spacing used in the proof.
For example, increments of two and four from zero while `i <= 7` can
only reach even indices through six. An unknown starting residue or a
nonconstant step reduces the spacing to one. The native pass rounds the
last value toward the initializer. The independent reader reconstructs
the interval with Python's `range`.

### Full-width counters and correlated indices

When ordinary intervals leave a fixed-array check unresolved, the
compiler can express several counters in terms of one iteration number.
For instance, starting at `i = 0`, `j = 7` and `k = 2` with respective
steps +1, −1 and +2, the expression `i+j` stays at 7 and `k+j-i-9`
stays at 0. Treating the three ranges independently would lose both
relationships. The fixture in `tests/p2/correlated.lub` exercises both.

The loop test compares a counter against a literal or integer local.
The pass uses a known bound on a runtime limit when available and
otherwise uses a conservative type bound. Each participating counter
needs a starting interval established on every entry. The controlling
counter must move in the direction of the test. Each other counter can
stay constant or have one checked update. No returning path may skip
an update. A break can exit early. Address-taken counters, wrapping
updates, alternate entries, unwind targets and inner cycles preclude
this proof.

For constant steps the pass divides the unsigned distance to the
inclusive limit by the step magnitude to obtain the last possible
iteration number. This avoids forming a trip count of 2⁶⁴. When the
moving counters use the same invariant runtime stride, the pass
instead tracks total displacement. For example, `i = i+step` and
`j = j-step` preserve `i+j` after both updates. Between updates the
pass accounts for one extra stride on the counter that moved first.
The stride must have a known direction. It may include zero.

The pass considers the endpoints of each starting interval and any
extra stride. For multiple choices it accepts only affine expressions
using checked addition, subtraction, negation and multiplication by
a literal. It checks at most 64 combinations and 8,192 expression
values per correlated proof. For example, in `tests/p2/general64.lub`
the starts are in [0,1] and [5,6] and the stride is in [1,3]. The
index `i+j` is in [5,7] at entry and [2,6] after decrementing `j`.
If the proof exceeds its budget or cannot establish representable
endpoints, the compiler keeps the check unless another proof applies.

For affine expressions the pass evaluates the first and last iteration
in the same order for every counter. For products of varying terms and
for division it bounds the four corner combinations. This avoids
assuming that a product such as `i*(4-i)` reaches its maximum at an
endpoint. An unrepresentable result or a divisor interval containing
zero stops this proof. The module reader reconstructs the calculation
using Python integers and checks representability at each operation.
Only the final nonnegative array index interval goes into the existing
`bounds-v3` record. Arithmetic, division and poll checks remain intact.

### Runtime pitch and check records

A runtime pitch can be bounded numerically or related to a view length.

- For fixed arrays the compiler takes the smallest and largest of the
  four endpoint products for `row*pitch`, then adds the column interval.
  With rows in [0, 3], pitch in [0, 6] and columns in [0, 5], the resulting
  interval [0, 23] fits a 24-element array.
- For a view, `rows*pitch <= #v`, `row < rows` and `col < pitch`
  together prove `v[row*pitch+col]` safe for promoted `usize` inputs.
  Likewise, `last <= #v` and `i < last` prove `v[i]` safe even when the
  endpoint came from an arbitrary runtime calculation. The check log
  records the area comparison or strict index guard. The reader verifies
  the supporting relations on the incoming paths. The original checked
  arithmetic, including the area multiplication, still executes.

Assigning the index or rebinding the view invalidates dependent facts.
Dynamic indices and view descriptors must be promoted locals, so an
address taken anywhere in the function prevents those proofs. After a
short-circuit guard, the rest of the block cannot establish or use
dynamic proofs.

Stack checks, polls, arithmetic traps, effect links, S3 and expression-only
fallback are unchanged.
The ordinary dump describes the verified input to emission. The
canonical module adds a record immediately after each affected row.

```text
check-log index.chk span 9:12-9:25 pass fixed-index-v1 reason mask 3 < extent 4
check-log index.chk span 7:25-7:29 pass bounds-v2 reason guard 6:11-6:17
check-log index.addr span 8:9-8:13 pass bounds-v2 reason guard 6:11-6:17
check-log index.chk span 7:14-7:18 pass bounds-v3 reason join 6:22-6:42
check-log index.chk span 14:28-14:32 pass bounds-v3 reason induction [0,6]
```

The reader reconstructs proofs in native control-flow order before
reordering records for display. It requires an exact match, including
the span of the comparison or earlier access supporting each removal.
Module emission also compares those facts with the compiler's ELF log,
accounting for the inserted directives. To check a separately compiled
image against the original source, run

```sh
"$work/lub" <tests/p2/places.lub >"$work/image"
python3 -B tools/p2_module.py --compiler "$work/lub" --check-elf "$work/image" <tests/p2/places.lub
```

This comparison checks the log only. The P2 gate also builds a test
compiler that retains every comparison, counts the changed bounds
branches in the two text sections and compares execution and trap bytes.

When any checks were removed, `.debug_lub_checks` contains the NUL-terminated
ASCII tag for the newest proof used in the image (`bounds-v3`,
`bounds-v2` or `fixed-index-v1`), followed by six little-endian 32-bit
unsigned words per removal, in native emission order. The words are the
function number, operation code, original half-open byte start and end,
upper bound and extent. The codes are 14, 21, 32 and 72 respectively in
the order listed above. The high byte of the code is 0 for a constant,
1 for a mask, 2 for a guard, 3 for a prior access, 4 for a join and 5
for induction. For 2 through 4 the last two words give the half-open
byte range of the supporting expressions. For 5 they hold the inclusive
lower and upper index bounds. The compiler reserves
262,144 records and reports a capacity error on overflow.

## Remaining work against the IR specification

The gate measures whole-function coverage for its input corpus. The
direct compiler remains available outside dump mode, including when
the fixed arenas run out of slots, values or blocks. A passing corpus
does not prove coverage of every valid combination of source forms.

The induction analysis does not prove termination. It can miss safe
indices when correlations depend on path-specific updates or an
intermediate range exceeds the applicable proof limits. M1 foreign
calls enter through SysV function values. Named foreign symbol imports
depend on the separate linking facility.
