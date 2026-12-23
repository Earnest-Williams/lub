# Systems-tier errors

**Status: draft for M1, 5 December 2026.** `lub1` implements error
unions, `try`, `return error(...)`, `catch`, error-value types, `defer`
and `errdefer` (23 December 2026). The ordinary-tier crossing is not
implemented. This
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
2. **Systems error values are returned normally.** Returning or propagating
   an error does not unwind unrelated caller frames. Cleanup runs only
   where explicitly registered with `defer` or `errdefer`.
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

## Catching errors

```lua
systems function port(s: []const u8): !ParseError ( u16 )
  local n = parse(s) catch e
    if e == ParseError.Empty then
      n = 80
    else
      return error(e)
    end
  end
  return n
end

close(f) catch e
  log_failure()
end
```

- `local name = expr catch e ... end` evaluates `expr`, which must have an
  error-union type with a payload. On success `name` holds the payload and
  the block does not run. On an error, `name` is first set to the payload
  type's zero value, then the block runs with `e` bound to the error. The
  block may assign `name`, return, re-raise, or `break` out of an enclosing
  loop; when it falls through, execution continues after `end` with
  whatever `name` then holds.
- `name` may carry a type annotation, which must be the payload type.
- `call(args) catch e ... end` is the statement form, for a direct call
  whose result is an error union (with or without a payload). The payload,
  if any, is discarded.
- `e` is a local of the block only. Its type is the error value of the
  union's sets. Error values support only `==` and `~=`, against another
  error value or a tag written `Set.Tag`; the tag must belong to one of the
  sets. They have no order, no arithmetic and no conversions.
- `return error(e)` re-raises a caught error. The function's result sets
  must include every set of `e`'s type, even if the block has already
  ruled some tags out.
- `local f = e` copies an error value.

## Error values

`error(A, B)` is the type of an error value from sets `A` and `B`; the
sets are named once each, in any order. It can be a local, parameter,
result, field, array element or static:

```lua
systems function describe(e: error(ParseError, IoError)): []const u8
  if e == IoError.Closed then return "closed" end
  return "bad input"
end
```

- The `e` of a `catch` has the type of its union's sets, so it can be
  passed on as it is.
- A value of `error(A)` converts implicitly to `error(A, B)`. The reverse
  is refused, even after a comparison has ruled tags out.
- A tag `Set.Tag` takes its type from its context; with none, it has the
  type of its own set alone.
- Error values have no zero value: `zero(error(A))`, `{..zero}` arrays of
  them and `..zero` over an error field are refused. Integers do not
  convert to them.
- In the ABI an error value is passed and stored as a `u64` holding the
  tag's number, which is not otherwise specified and must not be relied
  on outside one image.

## `defer` and `errdefer`

```lua
systems function process(path: []const u8): !IoError ( i32 )
  local f = try open(path)
  defer f:close()               -- runs on successful and error returns

  local buf = try alloc(4096)
  errdefer free(buf)            -- runs only if this function returns an error

  -- ...
  return 0
end
```

- `defer stmt` schedules one statement to run when the enclosing block
  is left: by falling off its end, by `return` (which leaves every
  enclosing block of the function), or by `break` (which leaves every
  block inside the loop). Defers run in reverse registration order
  (last-in, first-out), innermost block first. A defer inside a loop body
  runs at the end of every iteration that reached it. *(Block scope, as
  in Zig; Earnest chose it on 23 December 2026.)*
- `errdefer stmt` is the same, but runs only when the block is left by
  an error return: `return error(...)`, `try` propagating, or returning
  an error union whose value is an error. Falling off a block or `break`
  never runs an `errdefer`. It is refused in a function whose result is
  not an error union.
- The statement is evaluated when it runs, not when it is registered:
  `defer mark(i)` uses `i` as it is at the exit.
- A `return` value is evaluated before any defer runs, and a defer
  cannot change it: after `local x = 5; defer x = 100; return x` the
  result is `5`.
- The deferred statement may be any single statement except `local`,
  `defer`, `errdefer` and `return`. It may contain blocks (`if`, `while`,
  a `catch` statement) and a `break` of a loop inside it, but not a
  `break` out of it, a `return` or a `try` anywhere: cleanup cannot leave
  the cleanup. A deferred call whose result is an error union must catch
  it.
- Both may appear anywhere a statement may appear. They do not affect the
  control-flow graph for the purpose of "every path returns a value".
- When an ordinary-tier error (Lua `error`) crosses systems frames, every
  systems frame on the stack runs its `defer`s (but not its `errdefer`s)
  before the ordinary error continues to unwind. This uses the stack maps
  and unwind information from roadmap decision 4.

## Recoverable errors and traps

A recoverable error is an ordinary return. A trap is not a return, cannot
be caught by systems code, and does not run `defer` or `errdefer`. If a
cleanup action itself traps, subsequent cleanup actions do not run.

| Event | Result | Effect on writes |
| --- | --- | --- |
| An operation promises not to modify its output on insufficient capacity, and the buffer is one slot too small | The operation's documented shortage result | The promised output span is unchanged |
| A checked store attempts an out-of-bounds index or fails its checked null test | Trap, reported by the platform | That store does not write; earlier writes and other effects are not undone |
| A call performs I/O and then returns an error, directly or via `try` | Ordinary error return, with declared cleanup | Earlier effects are not automatically undone; the I/O API defines how to learn what completed |

The first row is an operation contract, not a feature of all error unions
or all checked code. For a bounded buffer fill that specifies unchanged
output on shortage, check capacity before modifying that output; its API
defines whether to return an error, the required count (as with bitmap
`where`), or another shortage result. It does not imply transactional
memory, rollback of completed calls, or reversal of external effects.

A run-time trap supplies a source location and the failed check to its
platform reporter. Linux M1 attempts stderr output and terminates with
`exit_group(134)` (see [ABI trap reporting](abi-x86-64.md#trap-reporting)).
Eidolon reports a sandbox failure. A trap does not authorize the failed
sandbox to publish a draft.

## Ordinary tier

Ordinary Lub/Luau/Lua code continues to use Lua's `error` and `pcall`. There
is no automatic conversion between systems error unions and ordinary errors
in M1. Crossing the boundary in either direction is an explicit library
function (to be specified with the minimal systems library).

## Not in M1

- Payload-carrying errors.
- Pattern-matching on error sets (`catch` compares tags one at a time).
- Inferring error sets (every error union is written out).
- Error sets as first-class values.

## Decisions to confirm

1. **Error unions modelled on Zig** (`!E (T)`, `try`, `errdefer`). *(resolved for M1)*
2. **Systems errors are normal returns**, with explicitly registered cleanup.
3. **`defer` runs when its block is left; `errdefer` only when it is left by an
   error return.** Neither runs on a trap. *(block scope decided 23 December 2026)*
4. **Ordinary errors run systems `defer`s** when crossing the boundary, using
   unwind information.
5. **Errors are tags only** in M1; payloads later.
6. **Syntax** (`error Name ... end`, `!E (T)`, `try`, `errdefer`, `error(Tag)`, `catch e ... end`) is provisional.
7. **`catch` binds a block, not an expression.** The block runs only on an
   error, after the bound local is zeroed; Earnest chose this Lua-shaped form
   on 22 December 2026. *(decided)*
8. **Error-value types are written `error(A, B)`**, mirroring the value
   form `error(A.Tag)`. *(decided 23 December 2026)*
