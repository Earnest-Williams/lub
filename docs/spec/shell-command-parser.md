# Shell command parser and lowering

**Status: prototype specification, 5 December 2026. Nothing is implemented.**
This is the testable command-mode subset of
[the shell roadmap](../roadmap.md#forced-by-the-shell), not a POSIX shell.
The shell decides whether a line belongs to ordinary Lub or command mode
before calling this parser. The parser does not perform that dispatch.

## Input and output

```text
parse(line: string, signatures: SignatureMap) -> Call | Pipeline | Diagnostic

Call     = { command, named, positional }
Pipeline = { stages: Call[], edges: PipeEdge[] }
PipeEdge = { fromStage, toStage, toParameter: "input" }
Argument = Literal(value, span) | Expr(expression, targetType, span)
```

The signature map is an immutable mapping from literal command names to
signatures. A signature supplies the parameter names, CLI aliases, value
types, and which options are boolean, valued or repeatable; it also supplies
the ordered positionals (including which may be omitted and at most one
variadic tail), and optional stream input and output types. Named options
are optional. The map contains well-formed signatures: option spellings
(including generated boolean negations) don't collide. The parser looks
up each stage's first literal word in the map. It does not evaluate a
command name, load a signature from disk, or
search a PATH. An unregistered name is an `unknown-command` diagnostic.

A `Call` keeps named bindings, ordered positionals, and their source spans;
an absent option has no binding. Literal arguments are converted when
lowered. An `Expr` carries a parsed Lub expression and the parameter's target
type, not a value or a reference to a runtime environment. All argument
spans refer to the original input line. No command, expression, or filesystem
operation runs during parsing or lowering.

## Words, quoting, and deferred expressions

- Unquoted whitespace separates words. A bare word is literal. Single
  quotes are fully literal. Double quotes accept exactly the escapes of
  Lua 5.4 and Luau, without interpolation:
  - `\a`, `\b`, `\f`, `\n`, `\r`, `\t`, `\v`, `\\`, `\"` and `\'`;
  - a backslash before a newline (LF, CR, CR LF or LF CR), which keeps one
    newline;
  - `\z`, which skips the whitespace and newlines that follow it;
  - `\xXX` with exactly two hexadecimal digits;
  - `\ddd` with one to three decimal digits and a value of at most 255;
  - `\u{X...}`, the UTF-8 encoding of a Unicode scalar value (at most
    `10FFFF`, not a surrogate).

  Any other backslash sequence in double quotes is an `invalid-escape`
  diagnostic spanning the sequence.
- Adjacent pieces with no separator join into one literal word:
  `a'b c'd` becomes `ab cd`. Retain quoting information until option
  recognition is finished. A backslash outside a quoted literal does not
  add a POSIX escape rule.
- An unquoted `(` at the start of a word always begins a deferred
  expression, which runs to its matching `)` under Lub expression syntax,
  including its rules for nested delimiters and strings, so spaces and
  pipes inside it do not split the command. The expression must be the
  whole word: if anything other than whitespace, `|` or the end of the
  line follows the closing `)`, that is an `invalid-expression`
  diagnostic spanning the whole word. A `(` anywhere else in a word is
  literal data, so `a(b c)` is the two words `a(b` and `c)`.
- An entire unquoted `$name` lowers to the same node as `(name)` when
  `name` is a Lub identifier (not a keyword). Any other word containing
  `$`, such as `$1`, `$end` or `$name.x`, is literal. The parser validates
  expression syntax but does not resolve names or evaluate expressions.
- Neither form performs interpolation inside a literal. `x$name`, `*`,
  and `~` are ordinary literal data. Globbing is explicit, for example
  `(glob "*.lub")`.

## Options and binding

- An option is recognized from its unquoted spelling, before decoding
  quotes or escapes. Its option head must be wholly bare; an explicit
  `=value` suffix may contain quotes or a deferred expression. An argument
  with a quoted dash, or an expression whose value begins with a dash, is
  never reinterpreted as an option.
- Bare `--name` sets a declared boolean option to true; `--no-name` sets it
  to false. Valued options take the next word or an explicit `=value`.
  The next word is consumed as a value even if it starts with a dash, but
  bare `--` and a stage separator cannot be consumed as values.
- `-abc` is a bundle of declared single-letter aliases. A valued alias must
  be last in the bundle and consumes the next word; a valued alias
  anywhere else is a `valued-alias-not-last` diagnostic. An undeclared
  letter is an `undeclared-option` diagnostic. Repeatable options
  accumulate values in source order; a repeated non-repeatable option is
  a `duplicate-option` diagnostic.
- An explicit `=value` is allowed only after a long `--name` that takes a
  value. On a boolean option, on a `--no-name` negation, or on a short
  bundle, it is an `unexpected-option-value` diagnostic; a boolean is set
  with `--name` or `--no-name`, never `--name=true`.
- Bare `--` ends option recognition for that stage, even after a positional.
  Before that marker, a bare option after the first positional is an
  `option-after-positional` diagnostic. An undeclared option in the option
  region is an `undeclared-option` diagnostic, not a literal argument.
  A lone `-` is a positional word.
- Bind remaining words to positional parameters in order. A variadic
  positional consumes all remaining words, possibly none. A surplus word
  is an `unexpected-positional` diagnostic; an unbound required positional
  is a `missing-positional` diagnostic at the end of the stage.

## Preparing a call and resolving paths

Only after the entire line has lowered successfully, the shell prepares its
calls in the caller's Lub environment. Argument expressions are evaluated
exactly once each, left to right by source span across all stages, and their
single results are checked or converted to the bound parameter types. A
result is never split, expanded, or reparsed as shell syntax. A failed
expression or conversion prevents pipeline launch; it does not roll back
effects of argument expressions already evaluated.

A literal bound to a `path` parameter becomes a lexical path value. If an
expression is bound to a `path` parameter, preparation accepts a path value
or converts a string to one; another type fails conversion. The parser
neither resolves nor rewrites paths. At use, a stage resolves paths only
through directory grants supplied by the launcher from the caller's
authority; a stage may receive fewer grants than the caller has. A path
value neither carries a grant nor creates one. There is no ambient
filesystem fallback.

## Concrete cases

```text
command ls
  long: bool          -- alias -l
  paths: path...      -- variadic positional
end
```

| Command line | Result |
| --- | --- |
| `ls -l /tmp` | `Call(ls, long=true, [Path("/tmp")])` |
| `ls "-l"` | `Call(ls, {}, [Path("-l")])`; quoting disables option recognition |
| `ls "\045l"` | `Call(ls, {}, [Path("-l")])`; an escaped dash inside quotes is still literal |
| `ls -- -l` | `Call(ls, {}, [Path("-l")])`; bare `--` ends options |
| `ls -l -- /tmp` | `Call(ls, long=true, [Path("/tmp")])` |
| `ls --long /tmp` | `Call(ls, long=true, [Path("/tmp")])` |
| `ls --no-long /tmp` | `Call(ls, long=false, [Path("/tmp")])` |
| `ls (make_path("a b"))` | `Call(ls, {}, [Expr(make_path("a b"), path)])`; nothing runs |
| `ls $p` | `Call(ls, {}, [Expr(p, path)])`; a value of `"-l"` prepares as one path |
| `ls /tmp -l` | `option-after-positional` on `-l` |
| `ls -x /tmp` | `undeclared-option` on `-x` |
| `ls --long=yes /tmp` | `unexpected-option-value` on `--long=yes`; a boolean takes no value |
| `ls a(b c)` | `Call(ls, {}, [Path("a(b"), Path("c)")])`; `(` starts an expression only at the start of a word |
| `ls (p)x` | `invalid-expression` on `(p)x`; an expression must be the whole word |
| `ls "\q"` | `invalid-escape` on `\q` |
| `ls $1` | `Call(ls, {}, [Path("$1")])`; `1` is not an identifier |

## Pipelines

An unquoted `|` outside an expression splits stages, with or without
adjacent whitespace. A quoted or expression-internal `|` does not. Each stage
is lowered using its own signature, even when two stages use the same
option spelling. For each adjacent pair, the left stage must declare an
output stream and the right must declare an `input` stream of the same type.
A pipe-supplied input cannot also be bound by an explicit argument at that
stage. Type mismatch or a missing stream is a diagnostic at the pipe;
no implicit codec, buffer, or stream is constructed by the parser.

For example, suppose `ls` declares output `Stream<Line>` and the signature
map also defines `wc` with `input: Stream<Line>` and boolean `lines` aliased
as `-l`. Then `ls -l /tmp | wc -l` produces:

```text
Pipeline {
  stages = [Call(ls, long=true, [Path("/tmp")]), Call(wc, lines=true, [])],
  edges = [{ fromStage=0, toStage=1, toParameter="input" }]
}
```

The indices are zero-based. The single-stage result is a `Call`, not a
pipeline with no edges. An initial, final or consecutive pipe reports
`empty-command` for the missing stage. An eventual executor supplies the
stream edges and starts the prepared stages together. No bytes are exchanged
and no process is created by lowering. A pipeline is always a chain.
Fan-in, fan-out and loops are made with
[connection commands](../roadmap.md#forced-by-the-shell), which are ordinary
typed commands, so this grammar does not grow for them.

## Diagnostics and test surface

A diagnostic carries a stable code, a half-open UTF-8 byte span into the
original line (zero-based), and a short message. An empty span identifies
the position of a missing token, for example at the end of a trailing
pipe. First validate word and stage syntax left to right, then bind each
stage in source order, then validate pipe edges left to right. At each step
report the first diagnostic and stop.

| Diagnostic | Span |
| --- | --- |
| `empty-command` | missing stage position |
| `unknown-command` | command word |
| `undeclared-option`, `duplicate-option`, `option-after-positional` | option word |
| `missing-option-value`, `unexpected-option-value`, `valued-alias-not-last` | option word |
| `invalid-escape` | the backslash sequence |
| `missing-positional` | end of stage |
| `conversion-failed`, `unexpected-positional` | argument or value |
| `unclosed-quote` | opening quote to end of input |
| `invalid-expression` | Lub parser error span within the expression, the unmatched opening delimiter, or the whole word when text follows the closing `)` |
| `missing-pipe-output`, `missing-pipe-input`, `pipe-type-mismatch`, `duplicate-pipe-input` | pipe separator |

The pure parser can be tested using only a string and fixture signatures.
Golden tests should compare structured calls or pipelines, or diagnostic
codes and spans; a second set of tests with a stub evaluator checks that
preparation uses each expression once and never respells it as a new
argument. Test both a signature map without `wc` and one whose `wc` lacks
`input`, a quoted pipe, an empty stage, and bad literal and deferred
conversions. No test needs an executable backend, filesystem, or Eidolon.

Redirection, background jobs, here-documents, POSIX control operators,
command discovery, runtime stream implementation and filesystem access are
out of scope.
