# Linux x86-64 bootstrap compiler

`lub0` is a freestanding native compiler for the bootstrap subset of Lub's
systems tier, specified in
[docs/spec/bootstrap-subset.md](../docs/spec/bootstrap-subset.md). It
reads one chunk on standard input and writes a runnable static x86-64 ELF
to standard output. It parses, type-checks and emits instruction bytes
in one pass after a quick scan for function signatures, and it lays out
the ELF file itself. GNU as and ld build the development seed from
original assembly; producing and running its output requires neither
tool, nor any C library.

It implements subset level **S2**: several functions with up to six
parameters, calls (forward and recursive), `i32`, `i64` and `bool`, the
integer operators including floor division, truncating `quot` and `rem`,
wrapping arithmetic, bitwise operators and shifts, short-circuit `and`
and `or`, checked conversions, `if`/`elseif`/`else`, `while` and `break`.
S3 (static storage, bytes, views, strings and raw I/O) is specified but
not yet implemented.

From the repository root:

```sh
as --64 -o lub0.o bootstrap/x86_64/lub0.s
ld -o lub0 lub0.o
./lub0 > answer <<'LUB'
systems function fib(n: i64): i64
    if n < 2 then return n end
    return fib(n - 1) + fib(n - 2)
end

systems function main(): i32
    return i32(fib(10) - 13)    -- 42
end
LUB
chmod +x answer
./answer
echo "$?"  # 42
```

## Behaviour

- A program's exit status is the low byte of `main`'s `i32` result.
- A failed check (overflow, zero divisor, shift count, conversion range,
  stack exhausted) traps: the program writes one line such as
  `lub0: i32 overflow '+' at byte 47` to standard error, naming the
  operator and its zero-based byte offset in the source, and exits with
  status 134 through `exit_group`. It ignores `SIGPIPE` first, so a broken
  standard error cannot change that status. An ordinary return of 134 (or
  390) leaves standard error empty; a test identifies a trap by both.
- A rejected chunk produces
  `lub0: invalid or unsupported source at byte N` (or
  `lub0: bootstrap limit exceeded at byte N`), exit status 1 and no ELF
  bytes. The offset says where the seed stopped and is advisory. An I/O
  failure exits with status 2.
- Limits: 1,048,575 bytes of source, 4,096 functions, 128 parameters and
  locals in scope per function, 64 nested blocks and 128 nested unary
  operators, parentheses or calls.
- Output depends only on the input bytes. Functions follow System V AMD64
  with a frame pointer; no debug information is emitted.

## Tests

Run these on Linux x86-64 with Python 3, GNU binutils and gdb:

- `python3 tests/bootstrap/native.py` rebuilds the seed in two
  directories and compares its bytes; checks the ELF contract and that
  outputs are reproducible; runs the hand-checked reference outcomes of
  [systems-types.md](../docs/spec/systems-types.md#reference-outcomes);
  checks trap reports, including through a broken pipe, and the
  compiler's I/O failures; and uses gdb to check that `%rsp` is correctly
  aligned at every function entry; and that unbounded recursion traps
  under several stack limits while deep bounded recursion completes.
- `python3 tests/bootstrap/differential.py [COUNT] [SEED]` compares the
  seed with an independent Python parser, type checker and interpreter of
  the subset (`tests/bootstrap/lub0_model.py`) on 164 hand-written edge
  cases and on generated and mutated multi-function programs: acceptance,
  diagnostics, exit status and trap reports must all match.
