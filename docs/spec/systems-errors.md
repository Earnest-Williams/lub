# Systems-tier errors

**Status: draft for M1, 5 December 2026. Nothing is implemented.** This
specification covers the error model for the systems tier that milestone M1
needs: error unions, `try`, `errdefer`, and the interaction with ordinary-tier
errors. The semantics are meant to be exact. The **syntax is provisional** and
may change before P1 freezes the grammar.

Related specifications: [systems-types.md](systems-types.md) (scalars, views,
structs) and [abi-x86-64.md](abi-x86-64.md) (how error unions are passed
under the System V calling convention).

## Principles

1. **Failures that callers are expected to handle are error values, not traps.**
   Traps (overflow, bounds, null) stop the program deterministically and cannot
   be caught. Errors can be inspected, propagated or recovered from. See
   [Traps](systems-types.md#traps).
2. **No implicit unwinding in systems code.** A systems function does not
   automatically run cleanup when an error is returned. Cleanup is explicit via
   `defer` or `errdefer`.
3. **Error sets are part of the type.** A function that may return an error
   declares the set of error values it can produce. The compiler checks that
   every possible error is handled or declared.
4. **Ordinary-tier errors remain Lua's `error`/`pcall`.** When an ordinary
   error crosses a systems frame, the systems frames run their `defer`s using
   the unwind information emitted by every code generator (roadmap decision 4).
5. **Deterministic.** The set of errors a function can return is fixed by its
   source; it does not depend on the target or optimisation level.

## Error unions

An error union is a type that is either a successful value or one of a declared
set of error values.

```lua
-- Provisional syntax
error IoError
  NotFound
  PermissionDenied
  Interrupted
end

systems function open(path: []const u8): !IoError ( *File )
  -- ...
end
```

- `!E ( T )` is the type "`T` or an error from set `E`".
- `!E` alone is the type "nothing or an error from set `E`" (a function that
  returns no value on success).
- Error values are a distinct kind of value. They are not integers and cannot
  be converted to or from other types except by the operations below.
- An error set may be empty (`!void` is not useful; a function that never
  fails simply returns `T`).
- Error sets may be combined: `!A !B ( T )` means an error from either set.
  The order of sets does not matter.

In M1 an error is a simple tag. The ABI specification lays it out as a
`u32` discriminant at offset 0 of the error-union aggregate.
Payload-carrying errors (error structs) are deferred.

## Returning and propagating errors

```lua
systems function read(f: *File, buf: []u8): !IoError ( usize )
  local n = try f:read_impl(buf)   -- propagates IoError
  return n
end

systems function process_config(): !IoError ( i32 )
  local f = try open("config")
  defer f:close()
  -- ...
  return 0
end
```

- `return error(E.Tag)` returns an error. `error` is a keyword that constructs
  an error value of the named tag.
- `try expr` evaluates `expr` (which must have an error-union type). If it is
  an error, the function returns that error immediately. If it is a success
  value, `try` yields that value.
- A function whose return type is an error union must either handle every
  error it can produce or declare it in its return type. The compiler rejects
  unhandled errors.
- `try` may only appear in a systems function whose return type includes the
  error sets of the expression being tried.

## `defer` and `errdefer`

```lua
systems function process(path: []const u8): !IoError ( i32 )
  local f = try open(path)
  defer f:close()               -- always runs on any exit

  local buf = try alloc(4096)
  errdefer free(buf)            -- runs only if this function returns an error

  -- ...
  return 0
end
```

- `defer stmt` schedules `stmt` to run when the current function returns,
  whether by a normal `return` or by an error return. Defers run in reverse
  order of declaration (last-in, first-out).
- `errdefer stmt` is the same, but runs only when the function returns an
  error. It does not run on a successful return.
- Both may appear anywhere a statement may appear. They do not affect the
  control-flow graph for the purpose of "every path returns a value".
- A `defer` or `errdefer` that itself returns an error is a compile-time
  error in M1. Cleanup must not fail, or the failure must be a trap.
- When an ordinary-tier error (Lua `error`) crosses systems frames, every
  systems frame on the stack runs its `defer`s (but not its `errdefer`s)
  before the ordinary error continues to unwind. This uses the stack maps
  and unwind information from roadmap decision 4.

## Interaction with traps

A trap never runs `defer` or `errdefer`. It stops the program immediately
(or enters the kernel trap handler). This is intentional: a trap means a
programming error, not a recoverable failure.

## Ordinary tier

Ordinary Lub/Luau/Lua code continues to use Lua's `error` and `pcall`. There
is no automatic conversion between systems error unions and ordinary errors
in M1. Crossing the boundary in either direction is an explicit library
function (to be specified with the minimal systems library).


## Recoverable errors and traps (resolved)

An output buffer that is one slot too small and an out-of-bounds write are different events.

| Event | What the caller receives | Writes visible | Platform report |
| --- | --- | --- | --- |
| Buffer one slot too small (e.g. `write` into a view of length *n* when *n+1* bytes are required) | a dedicated short-buffer error | none of the attempted write | none (ordinary error return) |
| Out-of-bounds view index or checked null dereference | trap | the failing checked store writes nothing; earlier completed writes remain visible | trap diagnostic to stderr, exit 134 (Linux) or sandbox failure (Eidolon) |

The no-write guarantee applies to operations that explicitly promise it, such as a bounded buffer fill on insufficient capacity. Such an operation must preflight capacity before writing. Its API defines how a shortage is reported (the bitmap `where` kernel returns the required count). Returning or propagating an error does not roll back earlier stores, completed calls or external I/O. APIs permitting partial I/O specify how callers learn the amount completed. A trap never returns to the caller and never runs `defer`/`errdefer`. The platform is required only to surface the trap report; it is not required to distinguish trap causes beyond the diagnostic text.

## Not in M1

- Payload-carrying errors.
- `catch` or pattern-matching on error sets (use explicit checks or separate
  functions).
- Inferring error sets (every error union is written out).
- Error sets as first-class values.

## Decisions to confirm

1. **Error unions modelled on Zig** (`!E (T)`, `try`, `errdefer`). *(resolved for M1)*
2. **No implicit unwinding** in systems code; cleanup is always explicit.
3. **`defer` always runs, `errdefer` only on error.**
4. **Ordinary errors run systems `defer`s** when crossing the boundary, using
   unwind information.
5. **Errors are tags only** in M1; payloads later.
6. **Syntax** (`error Name ... end`, `!E (T)`, `try`, `errdefer`, `error(Tag)`) is provisional.
