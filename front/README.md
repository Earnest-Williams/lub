# Lub P1 front end

The P1 parser builds a lossless concrete syntax tree for Luau and Lua 5.1.
It handles comments and trivia, interpolated strings, expressions, statements,
Luau type annotations and packs, and recoverable syntax errors. Its default
dialect is Luau; use `parse(source, {dialect = "lua51"})` for Lua 5.1 or
`dialect_for(path, source)` to select the dialect from a suffix or directive.
Pass a `Source` to `parse`; it returns the tree, diagnostics, and peak
nesting. `syntax.print(tree, source)` reconstructs the original bytes, and
`syntax.check(tree, source)` checks ownership, ordering, and spans.

## Known limitations

P1 is a parser prototype, not a compiler or type checker. Lub systems syntax,
Lua 5.4 syntax, evaluation, and semantic name resolution are out of scope.
In particular, the parser does not enforce type-function capture rules.
The numeral scanner still rejects tight concatenation after some numerals
that the pin accepts, such as `0x1..2` and `1e2..3`; put whitespace
around `..`. The two file loaders have different hash-line edge cases.
The parser consistently treats a byte-zero `#!` line as trivia and rejects
Unicode escape values above U+10FFFF even if the pinned decoder wraps them.
Lua 5.4 runs the test harness; it is not an input dialect. Recovery can lose the
structure of damaged statements, never their bytes. The 200-level nesting limit
keeps the unfinished statement and all later tokens in one error node.
The Luau oracle is excluded for measured nesting above 100; those cases
still run the local invariants. Diagnostics are ordered by discovery,
not by source offset. The lexer scans the whole source before parsing;
source-size, token, diagnostic and cancellation limits are not implemented.
[The syntax-tree contract](../docs/spec/syntax-tree.md) describes the pinned
oracle's JSON and location conventions and what can be compared.

## Build the reference tools

From the repository root, install the same tools as the Ubuntu CI job:

```sh
sudo apt-get update
sudo apt-get install -y lua5.4 lua5.1 mypy black
git clone https://github.com/luau-lang/luau .seed/luau
git -C .seed/luau checkout --detach 77642988c2a949b16568bb83ded1adc76906cc06
cmake -S .seed/luau -B .seed/build -DCMAKE_BUILD_TYPE=Release -DLUAU_BUILD_TESTS=OFF
cmake --build .seed/build --target Luau.Repl.CLI Luau.Ast.CLI --parallel 4
```

The Python runners use the standard library. The Lua 5.1 oracle requires
the `luac5.1` binary; the milestone runner fails if it is missing.

## Run the gates

[Front-end CI](../.github/workflows/front-end.yml) runs the `ci` profile
under both interpreters on Ubuntu 24.04. Run the same commands locally:

```sh
bash tests/front/milestone.sh ci luau
bash tests/front/milestone.sh ci lua5.4
bash tests/front/milestone.sh full luau
bash tests/front/milestone.sh full lua5.4
bash tests/front/milestone.sh full luau 7 8
git diff --stat origin/main...front/p1-parser
```

Both profiles run the standalone Lua unit suites; verify all 180 pinned
sources and project fixtures; check pinned AST structure and locations;
run the lexer differential, handwritten acceptance table, generated
rejection gates for both dialects, and Python lint; and benchmark
a 1 MiB conformance file. CI uses 1,000 programs per Luau generator kind,
1,000 Lua 5.1 programs, and 2,000 mutations. The full P1 profile uses
2,000 programs per Luau generator kind for each of seeds 1 and 2,
2,000 Lua 5.1 programs, and 10,000 Luau mutations across the reference
and generated corpora, including typed chunks and one-byte edits inside
literals. Pass two distinct seeds to reproduce a rotated full run.
The workflow also runs the full profile weekly on the default branch
and supports manual runs; it prints both seeds and uses the workflow
run number as the first seed unless manually supplied. It requires successful recovery of all valid
statement kinds and at least 90% untouched-suffix preservation; an
additional 1,000 Lua 5.1 mutations check that dialect's recovery.
Milestone results, including the measured timings, are recorded in
[PR #19](https://github.com/Earnest-Williams/lub/pull/19).

## Run individual checks

Substitute `lua5.4` for the Luau executable or the `--interpreter` value
to use the other host runtime. See `tests/front/milestone.sh` for every
unit entry point and the exact seed and corpus arguments.

```sh
.seed/build/luau tests/front/recovery.luau
python3 tests/front/test_oracle.py
python3 tests/front/test_acceptance.py
python3 tests/front/test_interpolation.py
python3 tests/front/test_locations.py --interpreter .seed/build/luau
python3 tests/front/differential.py .seed/build/luau 20261205 5000
python3 tests/front/roundtrip.py --pinned-corpus .seed/build/luau
lua5.4 tests/front/roundtrip.luau tests/front/corpus/chunk.luau
python3 tests/front/compare.py --pinned-corpus --locations
python3 tests/front/robustness.py --interpreter .seed/build/luau
mypy --strict tests/front/*.py
black --check --line-length 88 tests/front/*.py
```

For file tests, the Python launcher feeds source bytes to the same
round-trip entry point on both runtimes because standalone Luau has no
file I/O. Both `compare.py` and the mutation runner independently check
each compared file for losslessness and tree invariants. Files nested
above 100 levels are tested locally rather than passed to the Luau oracle.
