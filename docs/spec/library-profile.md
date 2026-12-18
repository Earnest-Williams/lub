# Library profile

**Status: proposed P2/P6 specification, 18 December 2026. Not
implemented.** design.md promises a *capability-scoped* library profile:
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

## Decisions for Earnest

The rest of this document follows these recommendations. Approving it
settles them for the first implementation only.

| Decide | Recommendation |
| --- | --- |
| Where authority comes from | **Only from the entry point's parameters.** `main` receives a `Grants` value from the platform; there is no global from which a program can obtain a handle, in either tier. Library functions that need authority take a handle argument. |
| What a handle is | An **opaque comparable value** (roadmap: P6 capability handles): a platform-assigned reference with stable equality and order whose contents cannot be read, forged, serialized or converted to an integer in checked code. In the systems tier it is a distinct nominal type per kind (`fs.Dir`, `fs.File`, `net.Socket` …), represented as a `u64` slot only the platform layer interprets. |
| Attenuation | **Narrowing only, and always local.** A holder may derive a handle with fewer rights or a smaller scope (a subdirectory, read-only, a byte budget) without asking anyone. Widening is impossible; a holder asks the platform, which may refuse. On Eidolon, attenuation maps to deriving a narrower grant, and a derived handle names its parent so revoking the parent revokes it. |
| Revocation | **The platform revokes; the language reports.** An operation on a revoked handle returns `error.Revoked` (systems tier) or raises a structured error with that code (ordinary tier). No handle becomes silently invalid as another handle. |
| Ordinary tier | `io.open`, `os.getenv`, `os.time` and the rest keep Lua's names but are **bound to the chunk's grants at load time**: a chunk loaded without a file grant has an `io` table whose functions fail with a structured `permission` error. Code cannot reach an unbound `io`. `os.exit` ends the isolate, not the process. |
| `debug` | Keep `traceback`, `getinfo` (source, line, name, what) and `sethook` with counted hooks only. Drop `getlocal`/`setlocal` on frames of other functions, `getupvalue`/`setupvalue`, `getregistry` and `setmetatable` on non-tables: they read or write state the caller was not given. |
| Effects | **Effects are part of a function's type and its revision,** inferred inside a function and declared at boundaries (exported functions, function types, native bindings). The initial effect vocabulary is the closed list [below](#effects); unknown is the top of the lattice. Checked from P6 (roadmap); recorded in IR from P2. |
| Effect polymorphism | A higher-order function's effect may name its parameters' effects (`fn(f: fn(T): U ! e): U ! e`). No other effect variables in version 1. |
| Minimal systems library | Exactly the list in [The minimal systems library](#the-minimal-systems-library): memory, views, formatting, a fixed arena, standard output and error. Nothing else is promised in P2. |
| Allocation | **Allocators are values passed explicitly,** as in Zig. The P2 library provides one arena allocator over a caller-supplied view; there is no global heap. Allocation failure is an error (`error.OutOfMemory`), never a trap. |
| Clocks and entropy | **Both are capabilities**, never ambient: `clock.Monotonic`, `clock.Wall` and `random.Source` handles. Under Eidolon's replay they are recorded platform calls. Compile-time code receives neither (staging.md). |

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
  `<` gives a stable order within one run, for use as a table key. No
  operation reveals the underlying number.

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
   is still the handles; an effect is not a permission.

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

## The ordinary-tier library (P6)

`string` (Lua patterns), `table`, `math`, `utf8` and `coroutine` are
pure apart from allocation and have no handles. `math.random` without an
explicit source raises a `permission` error unless the chunk was given a
`random.Source`; seeding is deterministic per source. `io` and `os` are
bound as above. Errors raised by library functions are **structured**:
a table with a stable `code` (`permission`, `invalid-argument`,
`budget`, `unavailable-version`, `revoked`, `not-granted`, `io`) and a
message, so a program can classify a failure without reading English.

## Not in this specification

Networking semantics, the shell's command-mode library (P7), the
discovery library itself, and any platform's full grant schema.
