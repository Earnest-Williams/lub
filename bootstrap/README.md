# Linux x86-64 bootstrap compiler

`lub0` is a freestanding native compiler for a small systems-tier subset.
It reads a chunk on standard input and writes a runnable x86-64 ELF to
standard output. It parses the source and emits instruction bytes and a
single read/execute ELF segment directly. The generated program ends with
the Linux `exit_group` syscall. GNU as and ld build the development seed from original
assembly; producing and running its output requires neither tool.

From the repository root:

```sh
as --64 -o lub0.o bootstrap/x86_64/lub0.s
ld -o lub0 lub0.o
./lub0 > answer <<'LUB'
systems function main(): i32
    local base: i32 = 8
    return (base + 2) * 5 - base
end
LUB
chmod +x answer
./answer
echo "$?"  # 42
```

A chunk contains one parameterless `systems function main(): i32`.
Declare locals with `local name: i32 = expression`, then return an
expression. Locals can be reassigned. Nested `if ... then ... [else ...] end`
and `while ... do ... end` accept signed i32 comparisons (`==`, `~=`,
`<`, `<=`, `>`, `>=`). Branch and loop bodies have lexical scope and
can return early. A final top-level return is required. Expressions support signed decimal i32 literals, references
to earlier locals, parentheses, unary negation and binary `+`, `-`, `*`.
Multiplication binds tighter than addition and subtraction. Binary
operators at equal precedence associate left. ASCII whitespace and
single-line comments are accepted. This subset rejects shadowing.

Source is limited to 65,535 bytes, 64 local slots, 64 nested control-flow blocks and 128 nested factor
calls. Invalid input and limit failures write a diagnostic to stderr,
exit with status 1 and emit zero ELF bytes. An I/O failure exits with
status 2. A successful program exposes the low byte of its return value
as its Linux exit status. Checked arithmetic overflow terminates the
program with status 134, the M1 trap status in
[the ABI](../docs/spec/abi-x86-64.md#trap-reporting), after writing the
operator and its zero-based byte offset in the original input to stderr,
e.g. `lub0: i32 overflow '+' at byte 47`. A closed or broken stderr does not
change that status: the program ignores `SIGPIPE` before reporting. An
ordinary return of 134 (or 390, whose low byte is 134) leaves stderr
empty, so a test identifies a trap by its status and its diagnostic. Structs, calls and
self-compilation are outside this prototype.

Run `python3 tests/bootstrap/native.py` on Linux x86-64 with Python 3 and
GNU binutils. The test rebuilds the seed in two directories, compares its
bytes, compares the emitted sample ELF, executes arithmetic programs and
checks compiler rejection and resource limits.
`python3 tests/bootstrap/differential.py [COUNT] [SEED]` compares the seed
with an independent Python model of this subset
(`tests/bootstrap/lub0_model.py`) on hand-written edge cases and on
generated and mutated programs: acceptance, diagnostics, exit status and
trap reports must all match.
