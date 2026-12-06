# Prototype front end

P1 Step 0 verifies the reference parsers and mappings. Step 1 lexes
interpolated strings. Step 2 establishes lossless token ownership and
checking. Step 3 parses expressions with a simple type stub. Step 4
covers statements and nested blocks. Full types, error recovery and the
hosted milestone gate
are later work.

From the repository root, build the revision used by the foundations
workflow:

```sh
git clone https://github.com/luau-lang/luau .seed/luau
git -C .seed/luau checkout 77642988c2a949b16568bb83ded1adc76906cc06
cmake -S .seed/luau -B .seed/build -DCMAKE_BUILD_TYPE=Release -DLUAU_BUILD_TESTS=OFF
cmake --build .seed/build --target Luau.Repl.CLI Luau.Ast.CLI --parallel 4
```

With Lua 5.4 and Lua 5.1 installed, including `luac5.1` on PATH:

```sh
for test in source trivia lexer; do
    .seed/build/luau "tests/front/$test.luau"
    lua5.4 "tests/front/$test.luau"
done
python3 tests/front/differential.py .seed/build/luau
python3 tests/front/test_oracle.py
mypy --strict tests/front/oracle.py tests/front/test_oracle.py
black --check --line-length 88 tests/front/oracle.py tests/front/test_oracle.py
```

The oracle checks all 180 files from the pinned Luau checkout and 74
focused AST fixtures, including five invalid inputs with recovered trees.
The Lua 5.1 probe checks both acceptance and rejection and reports when
`luac5.1` is unavailable. Use `--luau-source` and `--luau-ast` with
`test_oracle.py` for alternative build locations.

The observed AST mapping and encoder limitations are in
[the syntax-tree specification](../docs/spec/syntax-tree.md).
Step 0 tests the reference programs, not Lub's structural agreement
with them. The 3,000-input baseline differential compares lexer
tokens/positions with the existing Python model; it does not prove
interpolation agrees with upstream Luau.

For Step 1, rerun the lexer differential with 5,000 inputs on both
runtimes and compare focused syntax examples to the pinned oracle:

```sh
python3 tests/front/differential.py .seed/build/luau 20261205 5000
python3 tests/front/differential.py lua5.4 20261205 5000
python3 tests/front/test_interpolation.py
```

Step 2 round-trip verification feeds real file bytes to either runtime.
The Luau standalone CLI has no file I/O, so a Python driver reads the
files, runs the same Lua checker for both runtimes, and fails if a file
is unreadable, does not round-trip, or violates a tree invariant.

```sh
python3 tests/front/roundtrip.py --pinned-corpus .seed/build/luau
python3 tests/front/roundtrip.py --pinned-corpus lua5.4
.seed/build/luau tests/front/syntax.luau
.seed/build/luau tests/front/roundtrip_invalid.luau
lua5.4 tests/front/syntax.luau
lua5.4 tests/front/roundtrip_invalid.luau
```

Use ``roundtrip.py INTERPRETER FILE...`` for individual files. On Lua
5.4, ``lua5.4 tests/front/roundtrip.luau FILE...`` works directly. A
round-trip success is a byte- and tree-invariant result, not a syntax
verdict or proof of agreement with upstream ASTs.

For Step 3, compare expressions with the pinned oracle:

```sh
.seed/build/luau tests/front/expressions.luau
python3 tests/front/gen.py --kind expr --count 3000 --seed 1 --out /tmp/lub-expr-1
python3 tests/front/compare.py /tmp/lub-expr-1
python3 tests/front/gen.py --kind expr --count 3000 --seed 2 --out /tmp/lub-expr-2
python3 tests/front/compare.py /tmp/lub-expr-2
```

`compare.py` feeds source bytes to `front/dump.luau` and compares
operators, values, names, ordered children and function parameters.
It ignores semantic name resolution and source locations. For Lua
5.4, pass `--interpreter lua5.4`.

For Step 4, run the statement cases, verify the untyped subset of the
pinned corpus, and check two seeded sets of generated chunks:

```sh
.seed/build/luau tests/front/statements.luau
python3 tests/front/compare.py --untyped-corpus
python3 tests/front/gen.py --kind chunk --count 2000 --seed 1 --out /tmp/lub-chunk-1
python3 tests/front/compare.py /tmp/lub-chunk-1
python3 tests/front/gen.py --kind chunk --count 2000 --seed 2 --out /tmp/lub-chunk-2
python3 tests/front/compare.py /tmp/lub-chunk-2
```

`--untyped-corpus` selects by the upstream AST, never by Lub's
success or failure. It reports the ten files deferred for full types.
Both typed and untyped files are still included in the independent
round-trip run. For Step 3 expression structure or Step 4 statements,
the Python comparison supports both pinned Luau and Lua 5.4.
