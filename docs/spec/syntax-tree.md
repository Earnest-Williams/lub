# P1 syntax tree contract and pinned Luau mapping

This documents the P1 parser's tree and the normalization used to compare
it with the pinned Luau parser. The right-hand mappings below are
verified by `tests/front/test_oracle.py` and `tests/front/corpus/`
against upstream Luau revision
`77642988c2a949b16568bb83ded1adc76906cc06`.

## Trivia, tokens and nodes

Offsets are zero-based byte offsets. Spans are half-open `[first, limit)`.
The existing lexer emits whitespace, line comments and long comments.
Each trivia item belongs to the `leading` list of the next real token,
including the final `eof` token for trailing trivia. In Lua 5.1, a
byte-zero `#` starts a `shebang` trivia item, matching `luac5.1` file
loading. In Luau, this requires a byte-zero `#!` and at least one more
byte, matching the pinned file loader. The first LF, if present, remains
whitespace. Leading whitespace precludes this trivia in either dialect.

A token has `tag = "token"`, a `kind`, its own `first` and `limit`,
and a `leading` list. Kinds are `keyword`, `identifier`, `number`,
`string`, `long_string`, `interp_begin`, `interp_mid`, `interp_end`,
`interp_simple`, `symbol`, `unrecognized`, and `eof`. Keep any
lexer `diagnostic` unchanged. An inserted token has `missing = true`,
`first == limit`, empty leading trivia and `text` naming the expected
token. It prints no bytes.

A node has `tag = "node"`, a `kind`, and a `children` list in source
order. Named fields refer to elements of that same list, or lists of
such elements. Each real token occurs exactly once in the tree. The
root is `Chunk`, and its last child is `eof`. A node spans its first
and last non-missing tokens; a node containing only missing tokens has
a zero-width span at the first missing token. Printing visits the
children in order, writing each token's leading trivia and its own
bytes, reproducing the input exactly even after recovery.

## Statements

| P1 kind | Pinned Luau representation |
| --- | --- |
| `Chunk`, `Block` | `AstStatBlock`, at the root and in nested bodies respectively |
| `LocalStat`, `LocalFunctionStat` | `AstStatLocal`, `AstStatLocalFunction` |
| `FunctionStat` | `AstStatFunction`, with dotted and method names represented as index-name expressions |
| `AssignStat`, `CompoundAssignStat` | `AstStatAssign`, `AstStatCompoundAssign` |
| `CallStat` | `AstStatExpr` around an `AstExprCall` |
| `DoStat` | An `AstStatBlock` in the enclosing statement list |
| `WhileStat`, `RepeatStat`, `IfStat` | `AstStatWhile`, `AstStatRepeat`, `AstStatIf` |
| `ElseIfClause`, `ElseClause` | Nested `AstStatIf` in `elsebody`, then an `AstStatBlock` in the final `elsebody` |
| `NumericForStat`, `GenericForStat` | `AstStatFor`, `AstStatForIn` |
| `ReturnStat`, `BreakStat`, `ContinueStat` | `AstStatReturn`, `AstStatBreak`, `AstStatContinue` |
| `TypeAliasStat` | `AstStatTypeAlias`, with `exported` for `export type` |
| `TypeFunctionStat` | The pin serializes the function directly as `AstExprFunction` in the statement list. Compare its name, body and function span there; the wrapper span and export marker are checked in the CST. |
| `EmptyStat` | A legal trailing separator has no separate node. The pin **rejects** a lone semicolon. |
| `ErrorStat` | `AstStatError` for a stray `)`; other errors can preserve the original kind (for example `local = 1` still yields `AstStatLocal`). |

The tree retains a `TypeFunctionStat` even if it references an outer local.
With `{resolve = true}`, Lub reports `type_function_outer_local`
at the reference token and keeps its declaration span. The pinned Luau AST
does not retain the reference in its error expression; that recovery
representation is not part of the CST contract.

## Expressions and function parts

| P1 kind | Pinned Luau representation |
| --- | --- |
| `NilExpr`, `TrueExpr`, `FalseExpr` | `AstExprConstantNil`, `AstExprConstantBool` with `value` |
| `NumberExpr`, `StringExpr` | `AstExprConstantNumber`, `AstExprConstantString` (quoted and long strings) |
| `InterpStringExpr`, `VarargExpr` | `AstExprInterpString` with `strings` and `expressions` arrays; `AstExprVarargs` |
| `NameExpr` | `AstExprLocal` or `AstExprGlobal`; compare both as names |
| `FieldExpr`, `IndexExpr` | `AstExprIndexName` with `op = "."`; `AstExprIndexExpr` |
| `CallExpr`, `MethodCallExpr` | `AstExprCall`: `self = false` for parentheses, quoted or table arguments; `self = true` and colon index for method calls |
| `FunctionExpr`, `TableExpr` | `AstExprFunction`, `AstExprTable` |
| `ListField`, `NamedField`, `KeyedField` | `AstExprTableItem` with `kind` of `item`, `record`, or `general` |
| `BinaryExpr`, `UnaryExpr`, `ParenExpr` | `AstExprBinary`, `AstExprUnary`, `AstExprGroup` |
| `IfExpr`, `TypeAssertionExpr`, `ErrorExpr` | `AstExprIfElse`, `AstExprTypeAssertion`, `AstExprError` |
| `FunctionBody`, `Param` | Function fields (including `body` as `AstStatBlock`); `args` entries are `AstLocal` with optional `luauType` |
| `GenericList` | No list node. The pinned encoder emits empty `generics`/ `genericPacks` arrays even with explicit declarations. Multiple generic parameters can yield a comma-only array (invalid JSON); the oracle normalizes these empty slots without inventing parameter nodes. Pack references are observable in annotations. |
| `Attribute` | `AstAttr` in the function's `attributes` array for named and anonymous functions; the pinned revision recognizes `native` and `checked` |

## Luau types

| P1 kind | Pinned Luau representation |
| --- | --- |
| `TypeReference` | `AstTypeReference`, optional `prefix` and `parameters` |
| `FunctionType` | `AstTypeFunction`, with `argTypes` and `returnTypes` as `AstTypeList` |
| `TableType` | `AstTypeTable`, properties and optional indexer; array shorthand supplies a `number` index |
| `UnionType`, `IntersectionType` | `AstTypeUnion`, `AstTypeIntersection` |
| Optional marker `?` in `UnionType` | No separate node; the encoder exposes a `nil` reference as a union member. `(number)? \| string` has three members. |
| `TypeofType` | `AstTypeTypeof` with an expression child |
| `SingletonType` | `AstTypeSingletonString` or `AstTypeSingletonBool` |
| `GroupedType` | Wire JSON for `AstTypeGroup` repeats the `type` key. Normal JSON decoding keeps the last value (an object for the inner type), not the preceding kind string. |
| `VariadicTypePack` | `AstTypePackVariadic` under the containing `AstTypeList.tailType` |
| `TypePack` | `AstTypeList` for argument/return lists; an explicit generic pack such as `F<(number, string)>` is `AstTypePackExplicit`, containing `typeList` |
| `GenericTypePack` | `AstTypePackGeneric` with `genericName` |
| `ErrorType` | `AstTypeError` |

The pinned AST dumper writes syntax diagnostics to **stderr** and the
recovered JSON tree to **stdout**, returning 1 for rejected input. A
failed invocation is not a tree verdict. For mutation acceptance only,
the runner can count rejection if the pinned parser emits its complete
100-error-limit report before the dumper crashes serializing the
recovered tree; the run reports such cases separately. Other oracle
failures remain failures. Locations are zero-based
byte columns, with an exclusive end. The dumper's signed-byte escapes
(for example JSON `\uffffffc3\uffffffa9` for UTF-8 `é`) are normalized
before decoding into byte-valued Python strings. The literal text of an
escaped backslash is not treated as an encoded byte.

### Interpolated token boundaries

A backtick literal with no hole is one `interp_simple` token. With
holes, `interp_begin` ends at the first opening brace, each
`interp_mid` starts with a closing brace and ends with the next
opening brace, and `interp_end` spans the last closing brace through
the backtick. Lex the expression in each hole normally. Only a
closing brace at that hole's own nesting depth ends it. Escaped braces
and unicode escapes in the text are not holes.

Unterminated text carries `unterminated_interpolation` on its last
fragment. If input ends during a hole expression, the zero-width EOF
token carries this diagnostic. Raw newlines end string text, not hole
expressions. A doubled opening brace is retained losslessly with the
lexer diagnostic `invalid_interpolation_brace`; the pinned oracle also
rejects this spelling.

## Diagnostics

Diagnostics are ordered by discovery and carry `code`, `first`, `limit`,
and optional string `detail`. Lexer diagnostics, such as
`unterminated_interpolation`, are retained. The parser reports
`expected_token` with the expected spelling (or `name` for an identifier),
`expected_expression`, `expected_type`, and `unexpected_token` for skipped
tokens or an invalid statement. Other parser diagnostics include
`invalid_assignment_target`, `return_not_last`, `break_not_last`,
`ambiguous_call`, `dialect_unsupported` with the feature name, and
`nesting_too_deep`, `unknown_attribute` and `duplicate_attribute`.
`malformed_escape` covers decimal escapes above 255 in either dialect.
In Luau it also covers incomplete hexadecimal escapes and malformed
or out-of-range Unicode escapes in quoted strings and every interpolated
fragment. `malformed_number` includes hexadecimal float spellings in Luau.
Lua 5.1 mode reports `nested_long_bracket` for nested `[[` in a level-zero
long string or long comment. In Luau, a NUL in a long string or long
comment is diagnosed as unterminated; line comments can contain NUL.
The original bytes are retained even on malformed input.
Discovery order need not match offset order: `(` alone can diagnose the
missing expression at EOF before diagnosing the statement at byte zero.
`syntax.sorted_diagnostics(diagnostics)` returns a new array sorted by
`first`, then `limit`, then original discovery index. Its entries are the
original diagnostic tables; it neither changes the input array nor
changes the discovery order returned by `parse`.

## Statement boundaries verified for Step 4

The pinned oracle permits `continue` as an identifier in assignments
and calls. As a loop-control statement, it must be inside a loop and is
last in its block, as are `break` and `return`. A semicolon after a
statement is retained as a Lub `EmptyStat` separator but omitted from
the structural comparison; a stand-alone semicolon is diagnosed.
A call's opening parenthesis on a later line is ambiguous under the
pin, including after a method name. Location equivalence is checked
separately by the Step 6 comparison.

## Type syntax verified for Step 5

The tree retains declaration names, generic parameter order and defaults,
table access modifiers, and the difference between array shorthand and an
explicit indexer. A function's return annotation is a `ReturnTypeList`,
even for one item; an explicit generic pack such as `F<(T)>` is a
`TypePack`. Within generic arguments, a singleton list followed by
`?`, `|`, or `&` instead becomes a parenthesized type. The pinned
dialects do not treat `<<` or `>>` as compound tokens: for example,
`F<<T>(T) -> G<T>>` uses separate angle brackets.

Leading `|` and `&` create composite nodes even with one member.
Repeated `?` tokens remain in the tree; the structural mapping inserts
one synthetic `nil` at the first optional marker of a composite.
Unparenthesized unions and intersections cannot be mixed. `type` and
`export` remain identifiers in ordinary variable and call contexts.

The structural oracle compares type defaults in declaration order within
each of the type and pack groups. Pinned JSON omits generic names and
table access modifiers, so the focused CST tests assert those independently.
The pinned encoder can serialize the same variadic argument pack twice
when a single function type is written as a return annotation, for
example `function f(): (...number) -> string end`. The normalized return
list drops only a duplicated tail matching the inner arguments' entire
serialized node, including its source location.

## Locations verified for Step 6

`compare.py --locations` compares end-exclusive ranges of statements
and expressions, normalized to zero-based byte columns using
`Source:position`. CST spans are unchanged: the dump exposes them and
adjacent token boundaries so the comparator can translate the pinned
oracle's block and semicolon conventions. The checked mappings and
examples are in [location conventions](../../tests/front/location_exceptions.md).

## Lua 5.1 mode

Pass `{dialect = "lua51"}` to parse with Lua 5.1 restrictions. Whole-file
callers can use `dialect_for(path, source)` from `front/dialect.luau`:
the exact first lines `--!lua51` and `--!lub` override the suffix.
Otherwise `.lua` selects Lua 5.1 and `.lub` selects Lub. Raw source
passed to the parser still defaults to Luau. The parsed `Chunk` records
its dialect so `syntax.check` can verify mode-specific token boundaries
and trivia. Explicit dialects are `"lua51"`, `"luau"`, and `"lub"`.
Lub mode currently accepts the same ordinary syntax as Luau, not the
systems tier.
Rejected dialect
features stay in the lossless tree and get a diagnostic at the
introducing token (the `type` token for an exported alias).

The Lua 5.1.5 oracle accepts the spellings `\x41`, `\z ab`, and
`\u{41}` inside quotes as ordinary escapes, not as Luau escape values.
A `\z` followed by an otherwise unescaped newline is rejected.
This oracle accepts `0x1p2` on the tested host, but not a fractional
hexadecimal mantissa or signed binary exponent. Binary numerals and
numeric separators are also rejected. Dialect checks validate syntax,
not Lua 5.1 string evaluation.

## Error recovery

When an expected token is absent, a caller supplies a synchronization set.
Statement starters, block terminators and EOF also stop a search. The
parser keeps skipped real tokens in one error node, then consumes the
expected token if found; otherwise it inserts a zero-width missing token.
A block groups non-statement tokens and leaves a mismatched terminator
available to its enclosing block. An absent expression or type gets an
error node containing a missing token, without taking the next token.
List and block loops explicitly check cursor progress at the back edge.

Lexical diagnostics are collected as tokens (including attached trivia)
are visited, without moving or dropping bytes. An operator that turns a
call on the preceding line into an invalid assignment or expression, or
a suffix that leaves it incomplete, is reported at the operator rather
than at the earlier call.

The mutation harness edits lexer token boundaries and preserves word
separation with trivia so an insertion or swap does not inadvertently
join neighboring words. It also replaces one byte inside a literal
or inside a long comment to exercise spelling and newline handling. NUL
edits target string and comment bodies, not numerals: the file oracles
can treat NUL between tokens as end of input, whereas P1 diagnoses it
and preserves the remainder. Sidecars record exact source and edit intervals.
For recovery quality, the original trailing semicolon belongs to its
statement; the statement immediately following the damaged one is the
synchronization boundary. We compare every later unchanged statement's
position and compact tree, including token spellings. A case is eligible
only if at least one such statement survives the edit, so truncations
that remove the whole suffix do not inflate the percentage. Coverage
counts valid statement kinds preserved in successful suffixes, including
loop-control statements nested inside a recovered outer statement.

## Nesting limit and large inputs

The parser uses a single 200-level nesting budget for blocks, expressions,
table constructors, and types. The implicit chunk costs no level.
A table constructor adds a level in addition to its expression or type
level. Iteratively parsed call, member, and operator chains are bounded
too; a long chain cannot bypass the depth limit merely because it uses
a loop instead of recursion.

Crossing the limit stops ordinary parsing. Completed top-level
statements are retained. The unfinished statement, including any
tokens already read for it, and all later non-EOF tokens become a
single flat `ErrorStat`. The unique EOF still owns its trailing
trivia. The parser emits one `nesting_too_deep` diagnostic and does
not interpret or diagnose the opaque remainder.

Structure and recovery comparisons count and report inputs whose
measured nesting exceeds 100, test their losslessness locally, and
do not submit them to the Luau oracle. The hostile-input tests
exercise the real 200-level parser boundary separately. Run
`python3 tests/front/robustness.py --interpreter .seed/build/luau`
for both the boundary checks and a timed 1 MiB parse-and-print using
whole, scoped copies of pinned conformance files.


Source size, token count, diagnostic count and cancellation are reserved
for future parser options. The lexer currently processes the whole input
before parsing; the nesting budget does not bound lexing or input size.

## Verification

[The front-end guide](../../front/README.md) lists the pinned tool build,
the local milestone runner and both CI profiles. The full profile checks
the 180 reference sources with no diagnostics, lossless reproduction,
structural and location agreement, acceptance on generated inputs,
mutation recovery, and the 1 MiB performance gate. The conformance
gate also compares lexical bindings with the pinned Luau AST.
[Resolution](../../front/README.md#lexical-resolution) is a separate
result and does not change the tree schema; type checking is outside
this contract.
