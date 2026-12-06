# Prototype front end

P1 Step 0 verifies the reference parsers and mappings. The prototype
parser on this draft branch is still incomplete. Step 1 lexes interpolated strings, but the prototype
parser does not yet establish tree invariants, full grammar, recovery
or the hosted milestone gate.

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
