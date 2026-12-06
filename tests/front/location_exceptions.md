# Pinned Luau location conventions

The location check is tied to the same pinned upstream revision as the
structural oracle. It checks every source expression and statement in
the normalized tree, including expressions inside `typeof` annotations.
There are no ignored node kinds with comparable source locations. The
following conventions are translated rather than exempted:

| Snippet | Convention and comparison rule |
| --- | --- |
| `do -- comment` followed by a newline and `end` | An ordinary block spans from the previous significant token's end to the next terminator's start. This includes trivia and covers empty blocks. The root runs from byte zero to EOF. Luau uses a single block node for the `do` statement: it replaces the start with the `do` keyword and, without a semicolon, retains the terminator's **start** as the end. Lub keeps both a statement and its body; only the outer statement maps to that oracle node. |
| `f() ;` | The pinned statement includes its trailing semicolon, even with intervening trivia; the call expression ends at `)`. Lub keeps the separator as a sibling token, whose end is used only for the statement comparison. This same rule also applies to `do end;`. |
| `if a then elseif b then else end;` | Luau represents `elseif` as a nested if statement extending through the outer `end`. That nested node starts at `elseif` and excludes the outer statement's semicolon; Lub stores a clause with its own start and uses the enclosing statement's final real token for the nested end. |
| `@native local function f(): (T) return 1 end;` | The declaration and its nested function expression both start at `local` (or `function` for a non-local declaration), not the preceding attribute. The function expression excludes the trailing semicolon. Its block begins exactly after the signature's last real token, here the return annotation's closing parenthesis. |
| `obj:go{field = 1}` | The oracle's method-selector expression spans `obj:go`, and the record key is emitted as a string expression spanning the `field` identifier. Lub's method and record nodes store these as fields; the comparison reconstructs both expression spans and checks their locations too. |
| `local q = x :: (A);` and `return -x :: A??` | Luau ends an assertion at the annotation's AST end. An ordinary grouped type ends at its inner type, and repeated optional markers extend only through the first synthetic `nil`. Unary, binary and if expressions, and statements such as assignment or return, may inherit the shorter end from their last expression. A statement's explicit semicolon still overrides that end. |
| `type F = () -> (A)?` | The return-range convention for a function type ending with a parenthesized singleton uses that list's closing parenthesis even when a union/intersection/optional suffix follows. An explicit multi-element return list also ends at its closing parenthesis; a non-parenthesized return uses the contained type or pack's AST end. The alias inherits the function type's end. |
| Bytes in `local x="é"\n\rreturn x\r\n` | Source columns are byte offsets, not character counts. Luau increments the logical line at LF only; Lub counts lone CR and consumes CRLF/LFCR as one newline. Oracle line/column pairs are converted through their byte offsets before comparing them with zero-based `Source:position`. This still checks the exact byte ranges. |

Copies of an `AstLocal` definition inside an `AstExprLocal` are binding
metadata, not a second occurrence of expressions in that definition's
annotation. Likewise the duplicate return-tail JSON documented in
`docs/spec/syntax-tree.md` does not count the same source expression
twice. The comparison independently counts AST statements and expressions
with locations so accidentally omitting a comparable node fails the run.

`tests/front/test_locations.py` asserts these conventions against the
oracle and directly checks sample coordinates. Each case also mutates a
span and checks that the comparison rejects it.
