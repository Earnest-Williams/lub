# Library profile

**Status: P2/P6 specification, decided 20 December 2026.** The minimal
systems library is available for the native bootstrap. Capability
handles and source-level effect enforcement are P6 work. design.md promises a *capability-scoped* library profile:
`io` and `os` are backed by grants, `debug` is limited, and nothing grants
ambient authority. This specification says what that means. It covers
three things the roadmap assigns here: the capability mechanism Lub
defines (handles, attenuation, how a program receives grants), the
minimal systems library P2 needs, and effect classification (roadmap,
"Forced by Eidolon's discovery facility"). Platforms define the
vocabulary of authority; Lub defines how authority is carried.

Related specifications: [systems-types.md](systems-types.md),
[systems-errors.md](systems-errors.md), [ir.md](ir.md) (which records
effects on calls), [staging.md](staging.md) (the compile-time evaluator's
read-by-name API) and [bytecode.md](bytecode.md).

## Decisions

Earnest settled these on 20 December 2026, each as recommended
([decision 0004](../decisions/0004-ir-and-library-profile.md)). They bind
the first implementation. The clarifications he added are written into
the sections below; where a section says **intent**, it records a
direction to keep possible, not a version 1 requirement.

| # | Decision | Settled |
| --- | --- | --- |
| LP1 | Where authority comes from | **Only from the entry point's parameters.** `main` receives a `Grants` value from the platform; there is no global from which a program can obtain a handle, in either tier. Library functions that need authority take a handle argument. A function gains no authority by being able to name a service. |
| LP2 | What a handle is | An **opaque comparable value** (roadmap: P6 capability handles): a platform-assigned reference with stable equality and order whose contents cannot be read, forged, serialized or converted to an integer in checked code. In the systems tier it is a distinct nominal type per kind (`fs.Dir`, `fs.File`, `net.Socket` …). Its `u64` representation is an implementation detail only the platform layer interprets. |
| LP3 | Attenuation | **Narrowing only.** A holder may derive a handle with fewer rights or a smaller scope (a subdirectory, read-only, a byte budget) without asking anyone, provided the restriction is [enforced](#attenuation), not advisory; a platform that cannot enforce a local derivation cheaply implements it as a platform call. Widening is impossible; a holder asks the platform, which may refuse. A derived handle names its parent, so revoking the parent revokes it. |
| LP4 | Revocation | **The platform revokes; the language reports.** An operation on a revoked handle returns `error.Revoked` (systems tier) or raises a structured error with that code (ordinary tier). No handle becomes silently valid as another handle. When an operation is in progress, see [Revocation](#revocation). |
| LP5 | Ordinary tier | `io.open`, `os.getenv`, `os.time` and the rest keep Lua's names but are **bound to the chunk's grants at load time**: a chunk loaded without a file grant has an `io` table whose functions fail with a structured `permission` error naming the missing grant. Code cannot reach an unbound `io`, and no binding recovers wider authority. `os.exit` ends the isolate, not the process. |
| LP6 | `debug` | Keep `traceback`, `getinfo` (source, line, name, what) and `sethook` with counted hooks only, all within the caller's own execution domain. Drop `getlocal`/`setlocal` on frames of other functions, `getupvalue`/`setupvalue`, `getregistry` and `setmetatable` on non-tables: they read or write state the caller was not given. |
| LP7 | Effects | **Effects are part of a function's type and its revision,** inferred inside a function and declared at boundaries (exported functions, function types, native bindings). The initial effect vocabulary is the closed list [below](#effects); unknown is the top of the lattice. Checked from P6 (roadmap); recorded in IR from P2. Effects are not capabilities. |
| LP8 | Effect polymorphism | A higher-order function's effect may name its parameters' effects (`fn(f: fn(T): U ! e): U ! e`). No other effect variables in version 1. |
| LP9 | Minimal systems library | Exactly the list in [The minimal systems library](#the-minimal-systems-library): memory, views, formatting, a fixed arena, standard output and error. Nothing else is promised in P2. |
| LP10 | Allocation | **Allocators are values passed explicitly,** as in Zig. The P2 library provides one arena allocator over a caller-supplied view; there is no global heap. Allocation failure is an error (`error.OutOfMemory`), never a trap. |
| LP11 | Clocks and entropy | **Both are capabilities**, never ambient: `clock.Monotonic`, `clock.Wall` and `random.Source` handles. Under Eidolon's replay they are recorded platform calls. Compile-time code receives neither (staging.md). Deterministic pseudorandom generators are ordinary computation and need no grant ([below](#time-and-entropy)). |

## Grants and handles

```lua
--!lub
systems function main(g: Grants): i32
  local out = try g.stdout()          -- fs.Stream, write only
  local cfg = try g.dir("config")     -- fs.Dir named by the launch manifest
  local ro = cfg:attenuate{write = false}
  ...
end
```

- `Grants` is a platform-defined record of named handles. A platform's
  launch manifest names each grant and its kind; the compiler checks
  accesses by name against the platform's declared grant schema for the
  target, so `g.dir("config")` on a target with no such grant name is a
  build error where the manifest is known, and an `error.NotGranted`
  result otherwise.
- A `main` with no parameter receives no authority except standard output
  and standard error, and on Linux the exit status.
- Handles are values: they may be stored, passed and copied. Copying a
  handle does not create authority; both copies name the same grant.
- **Handles are not data.** A handle cannot appear in a static
  initializer, be bitcast, be written to a file or sent to another isolate
  except through the platform's transfer call, which the receiving side
  sees as a new grant.
- Comparing two handles with `==` tells whether they name the same grant;
  `<` gives a stable order within one run, for use as a table key and for
  deterministic traversal. The order promises nothing across runs and
  reveals nothing about how the platform allocated the handles. No
  operation reveals the underlying number.
- Checked code cannot make a valid handle from an integer, do arithmetic
  on one, recover its representation or gain authority by serializing
  it. A handle the platform has reused for a new grant is not the old
  handle: the platform keeps validity authoritative, so an old copy
  reports `error.Revoked` rather than reaching the new grant. This holds
  even when the program contains `unsafe` or foreign code, because the
  platform, not the program, checks every operation.

### Attenuation

A derived handle carries its restrictions where the holder cannot remove
them: in the platform's record of the grant, or in a representation the
platform validates on every use. It is never the parent plus advisory
flags the receiver could drop. Derivation guarantees:

1. Delegation never increases authority.
2. Restrictions compose: a handle derived from a derived handle has at
   most the rights of both.
3. Revoking a handle revokes everything derived from it.
4. A child cannot recover its parent.
5. Two children of one parent may carry different restrictions.
6. Copying an older representation does not restore authority.

On a platform that cannot do this locally at low cost, `attenuate` is a
platform call. The guarantees come first, the cost second.

### Revocation

Revocation is an ordinary event: a task ends, its parent ends, the person
withdraws permission, a budget expires, or the environment is restored or
replaced. Programs are expected to handle `error.Revoked`.

Each platform defines, per operation, the point at which authority is
checked and the point at which the operation **commits**. An operation
revoked before its authority check fails with `error.Revoked`. One revoked
after it commits has happened, and revocation does not undo it; its
result is returned. Between the two, the platform either completes the
operation or fails it with `error.Revoked` with no external effect. It
never leaves it half done. Revocation cannot undo an external effect that
has already occurred.

### Platform vocabulary

Lub fixes only these handle kinds' **names and the shape of their
operations**; each platform says which it supports and what each right
means:

| Kind | Operations (shape only) |
| --- | --- |
| `fs.Dir` | open, create, list, remove, attenuate |
| `fs.File` | read at offset, write at offset, length, flush |
| `fs.Stream` | read, write (standard streams, pipes) |
| `net.Socket` | reserved |
| `proc.Launcher` | launch a component with a subset of the caller's grants |
| `clock.Monotonic`, `clock.Wall` | now |
| `random.Source` | fill a view |

On Linux the runtime builds `Grants` from the process's standard streams
and the directories named on its command line by the launcher; the
process's own ambient authority stays inside the platform layer. On
Eidolon each kind maps to an existing grant type (`GU_CAP_*`), and the
mapping is part of the Eidolon platform unit, not the language.

## Effects

An effect set is a subset of:

| Effect | Meaning |
| --- | --- |
| `alloc` | may allocate through an allocator it was given |
| `read` | may read through a handle it was given (files, directories, streams, clocks, entropy) |
| `write` | may write through a handle it was given |
| `launch` | may start a component |
| `send` | may send a message to another isolate |
| `acquire` | may ask the platform for new or wider grants |
| `trap` | may trap; every function has it unless proved otherwise, and it is not shown |
| `unknown` | anything; the top of the lattice |

Rules:

1. A function's effect is the union of its own operations' effects and its
   callees' effects.
2. **Callbacks:** calling a parameter of function type contributes that
   parameter's declared effect. A function type written without `!` is
   pure apart from `trap`.
3. **Indirect calls** through a value whose type carries an effect
   contribute that effect. A value of a function type may hold any
   function whose effect is a subset.
4. **Dynamic dispatch in the ordinary tier** (metamethods, table lookups
   of functions) contributes `unknown` unless the receiver's type is
   known. Discovery certifies read-only queries only through code whose
   effect is computed as `{read}` or smaller.
5. **Native bindings** must declare their effect. A binding without a
   declaration is `unknown`, and a platform may refuse to load it.
6. The effect is part of the function's revision hash (decision 7), so a
   pinned dependency cannot gain an effect without changing revision.
7. Effects describe what code *may* do with what it was given. Authority
   is still the handles; an effect is not a permission. A function may
   have the `read` effect and hold no handle to read through, and holding
   a handle does not mean a function uses it.
8. **Polymorphism keeps purity.** `map(xs, f)` with a pure `f` has no
   effect beyond `map`'s own; a higher-order function does not take every
   effect a callback might have.
9. Effect sets are not the IR's [effect tokens](ir.md#effect-tokens):
   sets say what a function may do, and tokens order the operations
   inside it.

Uses: static analysis, optimization, deciding what may run at compile
time, letting agents inspect and plan, and reviewing generated programs.

**Intent.** The list may grow. A new effect must not make code whose
effect was `unknown` look more trustworthy than it is. The compiler keeps
enough internal detail to tell apart memory mutation, allocation,
external I/O, nondeterminism, suspension, blocking, runtime interaction
and failure where an analysis needs it, even though version 1 shows fewer
effects to users. General effect variables and constraint solving wait
until programs need them.

## The minimal systems library

The library is systems-tier Lub, built by the same compiler, with no libc.
Every function here is `trap`-only unless stated.

| Module | Functions |
| --- | --- |
| `mem` | `copy(dst: []u8, src: []const u8)` (traps unless lengths match; overlap allowed), `fill(dst: []u8, b: u8)`, `compare(a, b: []const u8): i32` (−1, 0, 1, bytewise, shorter first), `equal(a, b): bool` |
| `view` | `of(T)` helpers generated per element type by staging from P3; before P3, `u8` views only |
| `fmt` | `int(buf: []u8, v: i64, base: u8): ![]u8`, `uint(...)`, `hex(...)`, `str(buf, s)`; each returns the written subview or `error.NoSpace`; no allocation |
| `arena` | `Arena.init(backing: []u8): Arena`, `alloc(a: *Arena, n: usize, align: usize): ![]u8` (`alloc` effect), `reset(a: *Arena)`; `error.OutOfMemory` when full |
| `io` | `write(s: fs.Stream, bytes: []const u8): !usize`, `write_all(...)`: `write` effect |
| `proc` | `exit(status: i32)`: does not return |

Formatting is locale-free and byte-exact; `fmt.int` of `i64` minimum
writes `-9223372036854775808`.

Before modules, append the caller to [systems/minimal.lub](../../systems/minimal.lub)
with only the library's leading `--!lub` directive. The flat names are
`mem_copy`, `mem_fill`, `mem_compare`, `mem_equal`, `fmt_int`,
`fmt_uint`, `fmt_hex`, `fmt_str`, `arena_init`, `arena_alloc`,
`arena_reset`, `io_write`, `io_write_all`, and `proc_exit`. The two
I/O routines take a Boolean stream selector, with `false` for standard
output and `true` for standard error, until the grants API is available.
They follow the platform's stream and signal behavior and report failed
writes returned by the platform as `WriteError.WriteFailed`.

Integer formatting accepts bases 2 through 36, with lowercase digits
above 9. Invalid bases return `FormatError.InvalidBase`. The arena
accepts nonzero power-of-two alignments, measured at the returned address
even with a sliced backing view. Invalid alignments return
`ArenaError.InvalidAlignment`. Failed formatting and allocation leave
the buffer and arena position intact. Reset permits the same backing
storage to be reused, invalidating earlier allocations.

The library sets the conventions later systems libraries follow:

- ownership is stated: a function that keeps a view says so;
- allocation is explicit, and nothing allocates without being given an
  allocator; formatting, error construction and diagnostics in the
  systems tier never allocate behind the caller's back;
- errors are error unions, never traps, for failures a caller can handle;
- formatting is predictable;
- there is no dependence on a hosted C environment and no hidden runtime
  initialization; a freestanding target is first-class;
- language facilities and platform facilities are kept apart: standard
  output and error are handles from `Grants`, like any other authority.

**Intent for allocators.** The allocator interface must admit general
heaps, per-task and per-agent allocators, budgeted, scratch,
shared-memory, persistent and instrumented ones, without changing the
code that uses an allocator. Accounting and restriction layers can wrap an
existing allocator (platform, then isolate, then an application or agent,
then its arenas), and an agent exceeding its own budget gets
`error.OutOfMemory` without exhausting its parent. Only the fixed arena is
in P2.

## The ordinary-tier library (P6)

`string` (Lua patterns), `table`, `math`, `utf8` and `coroutine` are
pure apart from allocation and have no handles. `math.random` without an
explicit source raises a `permission` error unless the chunk was given a
`random.Source`; seeding is deterministic per source. `io` and `os` are
bound as above.

The binding needs particular care where Lua reaches outside the program:
module loading and package search paths, environment variables, process
creation, temporary files, dynamic library loading, standard streams and
the working directory. None of them may become a route around the grants.
Each refusal names the grant that is missing.

`debug` acts only within the caller's own execution domain. Hooks do not
disable runtime enforcement (budgets, polls, checks), user hooks run
alongside the runtime's own, introspection does not show frames across an
isolation boundary or handles the caller does not hold, and hook work
counts against the caller's budgets. **Intent:** a far stronger debugger
run by the platform, with its own separately granted authority, is a
different facility from program introspection and is not limited by this
list.

### Time and entropy

Physical time (`clock.Monotonic`, `clock.Wall`) and external entropy
(`random.Source`) are handles. Under replay, and under virtual or
simulated time, the platform answers the same calls with recorded,
virtual or simulated values; the program cannot tell, and needs no
different code.

A **deterministic pseudorandom generator** is ordinary computation on
explicit state, `local rng = prng.new(12345)`. It needs no grant and may
run at compile time under the usual staging rules. Only an unpredictable
seed, taken from a `random.Source`, needs authority. This is the P6
ordinary-tier library; it adds nothing to P2. Errors raised by library functions are **structured**:
a table with a stable `code` (`permission`, `invalid-argument`,
`budget`, `unavailable-version`, `revoked`, `not-granted`, `io`) and a
message, so a program can classify a failure without reading English.

## Not in this specification

Networking semantics, the shell's command-mode library (P7), the
discovery library itself, and any platform's full grant schema.
