# Shell command parser and lowering

**Status: prototype specification, 5 December 2026. Nothing is implemented.**
This document settles the surface syntax and lowering of command mode for a
small, testable core. It is independent of any executable backend. The rules
follow the command-mode decisions already recorded in
[roadmap.md](../roadmap.md#forced-by-the-shell).

A command line plus a command signature lowers to either a structured call
or a diagnostic. Path arguments are produced as path values; resolution
against a sandbox’s directory grants happens later, outside this parser.

## Input and output

**Input**
- A command line (a string).
- A command signature: the set of parameters the named command accepts
  (name, type, single-letter alias if any, whether it is boolean, valued,
  or a list, and whether it is positional).

**Output**
- A structured call: command name, bound named arguments, and positional
  arguments (each already typed or tagged as a path), or
- A diagnostic: source span and a short message.

No execution occurs. No filesystem is consulted.

## Words and quoting (settled)

- Unquoted whitespace separates words. A bare word is a literal string.
- `'...'` is fully literal.
- `"..."` accepts Lua escapes (`\n`, `\"`, `\\`, \ldots) and no interpolation.
- Adjacent pieces with no whitespace join: `a'b c'd` is the single word `ab cd`.
- A word that is exactly `(expr)` evaluates the Lub expression and passes its
  value as one argument. `$name` is shorthand for `(name)`.
- Nothing else is evaluated. `*`, `~` and `$` inside a word are ordinary
  characters. Globbing is an explicit later command or function.

## Options (settled)

- `--name` sets a boolean parameter to true; `--no-name` sets it to false.
- `--name value` and `--name=value` set a valued parameter. The value is
  converted by the parameter’s type; a conversion failure is a diagnostic
  before any call is produced.
- `-abc` is the bundle of single-letter aliases `-a -b -c` that the command
  declares. A single-letter option that takes a value consumes the next word.
- `--` ends option parsing. Every subsequent word is positional, even if it
  begins with `-`.
- An undeclared option is a diagnostic. Options are never passed through as
  raw text.
- Remaining words bind to positional parameters in order. A surplus word is a
  diagnostic unless the command accepts a variadic positional.

## Path arguments (Eidolon)

A positional parameter declared with type `path` receives a path value.
The parser does not resolve it. The characters `/tmp` become the path
argument `/tmp`; the executing sandbox later resolves that path against the
directory grants it holds. The same rule applies to a path produced by
`(expr)` or by `$name`.

## Concrete cases

Command signature used below (illustrative):

```
command ls
  long: bool          -- alias -l
  paths: path...      -- variadic positional
end
```

| Command line | Result |
| --- | --- |
| `ls -l /tmp` | call `ls` with `long = true`, positional path `/tmp` |
| `ls "-l"` | call `ls` with positional string `"-l"` (quoted, therefore not an option) |
| `ls -- -l` | call `ls` with positional string `"-l"` (`--` ends options) |
| `ls -l -- /tmp` | call `ls` with `long = true`, positional path `/tmp` |
| `ls --long /tmp` | call `ls` with `long = true`, positional path `/tmp` |
| `ls --no-long /tmp` | call `ls` with `long = false`, positional path `/tmp` |
| `ls /tmp -l` | diagnostic: option after positional (or accepted if the signature allows options after positionals; M1 rejects) |
| `ls -x /tmp` | diagnostic: undeclared option `-x` |

## Pipelines

A two-command pipeline `a x | b y` lowers to two structured calls linked by
a pipe. Each stage is parsed independently with its own signature. The
parser does not insert codecs or allocate buffers; it only records that the
standard output of the left stage is the standard input of the right stage.

```
ls -l /tmp | wc -l
```

lowers to:

- call `ls` with `long = true`, positional path `/tmp`
- pipe
- call `wc` with `lines = true` (assuming `wc` declares `-l` as a boolean)

No bytes are exchanged and no process is created.

## Diagnostics

Every diagnostic carries a byte span into the original command line and a
stable code:

- `undeclared-option`
- `missing-option-value`
- `conversion-failed`
- `unexpected-positional`
- `option-after-positional` (M1)
- `unclosed-quote`
- `empty-command`

## What this prototype does not do

- Resolve paths or consult directory grants.
- Expand globs, variables (except the explicit `(expr)` / `$name` form), or
  tildes.
- Execute anything.
- Handle redirection, background `&`, here-documents, or POSIX control
  operators other than `|`.
- Infer command signatures; the signature is an input.

## Testable surface

A pure function

```
parse(line: string, signature: Signature) -> Call | Diagnostic
```

is sufficient to lock the cases above. Golden tests can compare the
structured call (or the diagnostic code and span) without a backend, a
filesystem, or Eidolon.
