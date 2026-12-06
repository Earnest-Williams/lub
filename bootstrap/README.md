# Linux x86-64 bootstrap compiler

`lub0` is a freestanding native compiler for the bootstrap subset of Lub's
systems tier, specified in
[docs/spec/bootstrap-subset.md](../docs/spec/bootstrap-subset.md). It
reads one chunk on standard input and writes a runnable static x86-64 ELF
to standard output. It parses, type-checks and emits instruction bytes
in one pass after a quick scan for function signatures and statics, and
it lays out the ELF file itself. GNU as and ld build the development seed from
original assembly; producing and running its output requires neither
tool, nor any C library.

It implements subset level **S3**, the last: several functions with up
to six parameters, calls (forward and recursive), `i32`, `i64`, `bool`,
`u8` and `usize`, the integer operators including floor division,
truncating `quot` and `rem`, wrapping arithmetic, bitwise operators and
shifts, short-circuit `and` and `or`, checked conversions among all
integer types, `if`/`elseif`/`else`, `while` and `break`; chunk-level
statics and arrays, bounds-checked indexing, `[]u8` and `[]const u8`
views with `#`, `view()` and `sub`, string literals, and the system calls
`sys_read`, `sys_write` and `sys_exit`.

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

A filter that copies standard input to standard output:

```lub
systems static buffer: [4096]u8 = {..zero}

systems function main(): i32
    while true do
        local n = sys_read(0, buffer:view())
        if n < 0 then return 1 end
        if n == 0 then break end
        local done: i64 = 0
        while done < n do
            local wrote = sys_write(1, buffer:sub(done, n))
            if wrote <= 0 then return 2 end
            done = done + wrote
        end
    end
    return 0
end
```

## Behaviour

- A program's exit status is the low byte of `main`'s `i32` result.
- A failed check (overflow, zero divisor, shift count, conversion range,
  index out of bounds, stack exhausted) traps: the program writes one line such as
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
- Limits: 1,048,575 bytes of source, 4,096 functions, 4,096 statics
  holding at most 1 GiB, 128 parameters and locals in scope per function,
  64 nested blocks and 128 nested unary operators, parentheses or calls.
- Output depends only on the input bytes. The executable has a read and
  execute segment at `0x400000` for code and string bytes and, if the
  chunk has statics, a zero-filled read and write segment at
  `0x10000000`. Functions follow System V AMD64 with a frame pointer (a
  view is passed and returned as pointer and length); no debug
  information is emitted.

## Tests

Run these on Linux x86-64 with Python 3, GNU binutils and gdb:

- `python3 tests/bootstrap/native.py` rebuilds the seed in two
  directories and compares its bytes; checks the ELF contract, the static
  data segment and that outputs are reproducible; runs the hand-checked
  reference outcomes of
  [systems-types.md](../docs/spec/systems-types.md#reference-outcomes);
  checks trap reports, including through a broken pipe, the system calls
  on real pipes with short reads, and the compiler's I/O failures; and
  uses gdb to check that `%rsp` is correctly
  aligned at every function entry; and that unbounded recursion traps
  under several stack limits while deep bounded recursion completes.
- `python3 tests/bootstrap/differential.py [COUNT] [SEED]` compares the
  seed with an independent Python parser, type checker and interpreter of
  the subset (`tests/bootstrap/lub0_model.py`) on 388 hand-written edge
  cases and on generated and mutated programs that use every S3
  construct, each given its own standard input: acceptance, diagnostics,
  exit status, standard output and trap reports must all match.
