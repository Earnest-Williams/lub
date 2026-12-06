#!/usr/bin/env python3
"""Generate seeded syntax-only Luau inputs for the reference comparison."""

from __future__ import annotations

import argparse
from pathlib import Path
import random

BINARY = "+ - * / // % ^ .. == ~= < <= > >= and or".split()
UNARY = ("not", "#", "-")
LITERALS = (
    "nil",
    "true",
    "false",
    '""',
    '"é"',
    r'"\xFF\000"',
    r'"\u{1f642}\z  q"',
    "[=[\nstr]=]",
    "0x2a",
    "0b101",
    "12_345",
    ".5",
    "2e-2",
    "a",
    "x",
    "print",
)


def expr(rng: random.Random, depth: int, vararg: bool = False) -> str:
    if depth <= 0 or rng.randrange(6) == 0:
        return rng.choice(LITERALS + (("...",) if vararg else ()))
    mode = rng.randrange(15)

    def e() -> str:
        return expr(rng, depth - 1, vararg)

    if mode == 0:
        return f"({e()}) {rng.choice(BINARY)} ({e()})"
    if mode == 1:
        return f"{rng.choice(UNARY)} ({e()})"
    if mode == 2:
        return f"({e()}).member[{e()}]"
    if mode == 3:
        return f"a:b(({e()}), ({e()}))"
    if mode == 4:
        return f"(a.b)({e()})[1]"
    if mode == 5:
        return rng.choice(('a"str"', 'a:b"str"', "a[[abc]]"))
    if mode == 6:
        return f"a{{({e()})}}"
    if mode == 7:
        return f"{{ ({e()}), x = ({e()}), [({e()})] = ({e()}); }}"
    if mode == 8:
        return f"if ({e()}) then ({e()}) elseif x then 1 else ({e()})"
    if mode == 9:
        return f"`hé{{({e()})}} / {{f(1)}}`"
    if mode == 10:
        return f"({e()}) :: {rng.choice(('number', 'T', 'M.T'))}"
    if mode == 11:
        body = expr(rng, depth - 1, True)
        return f"function(a: T, ...): T return ({body}), ... end"
    if mode == 12:
        return rng.choice(
            (
                "function<T, U...>(a: T, ...: U...): U... return ... end",
                "`\\{x}\\u{E9}`",
            )
        )
    if mode == 13:
        return f"({e()})"
    return f"f()({e()}):g{{1}}.x"


def statement(rng: random.Random, depth: int, inside_loop: bool = False) -> str:
    n = rng.randrange(1000)
    value = expr(rng, 1 + rng.randrange(3))
    simple = (
        f"local x{n}, y{n} = ({value}), {n}",
        f"x{n}, a{n}.field, b[{n}] = ({value}), 1, 2",
        f"acc{n} {rng.choice(('+=' , '-=', '*=', '/=', '//=', '%=', '^=', '..='))} ({value})",
        f"f{n}(({value}), {n})",
        f"obj{n}:method{{index = {n}}}",
        f"continue = ({value}); continue({n})",
        f"type({n}); export({n})",
    )
    if depth <= 0 or rng.randrange(3) == 0:
        return rng.choice(simple)
    mode = rng.randrange(10)

    def fragment(loop: bool = inside_loop) -> str:
        return statement(rng, depth - 1, loop)

    if mode == 0:
        return f"do {fragment()} end"
    if mode == 1:
        return f"if ({value}) then {fragment()} elseif x then {fragment()} else {fragment()} end"
    if mode == 2:
        return f"while ({value}) do {fragment(True)}; break end"
    if mode == 3:
        return f"repeat {fragment(True)} until ({value})"
    if mode == 4:
        return f"for i = 1, {n + 1}, 2 do {fragment(True)}; continue end"
    if mode == 5:
        return f"for k, v in next, items do {fragment(True)} end"
    if mode == 6:
        return f"function a{n}.b:c(p, ...) {fragment(False)}; return p, ... end"
    if mode == 7:
        return f"local function f{n}(x) {fragment(False)}; return x end"
    if mode == 8:
        return f"@native function f{n}(x) {fragment(False)}; return x end"
    if inside_loop:
        return f"do {rng.choice(('break', 'continue'))} end"
    return f"do {fragment()}; return ({value}) end"


def type_expr(rng: random.Random, depth: int) -> str:
    atoms = ("A", "B", "number", "nil", "true", "false", '"red"', "M.Key", "Never<>")
    if depth <= 0 or rng.randrange(5) == 0:
        return rng.choice(atoms)

    def sub() -> str:
        return type_expr(rng, depth - 1)

    mode = rng.randrange(13)
    if mode == 0:
        return f"Box<Vector<{sub()}>>"
    if mode == 1:
        return f"Pair<({sub()}), (...number), Tail...>"
    if mode == 2:
        return f"{{read item: {sub()}, write [string]: {sub()}; ['fixed']: false}}"
    if mode == 3:
        return f"{{{sub()}}}"
    if mode == 4:
        return f"| ({sub()}) | nil"
    if mode == 5:
        return f"& ({sub()}) & {{key: B}}"
    if mode == 6:
        return f"({sub()})?"
    if mode == 7:
        return f"<U, V...>(x: ({sub()}), V...) -> (({sub()}), ...number)"
    if mode == 8:
        return f"typeof(({expr(rng, 2)}))"
    if mode == 9:
        return f"() -> () -> ({sub()})"
    if mode == 10:
        return f"({sub()})"
    if mode == 11:
        return f"Box<({sub()}) | nil>"
    return f"(...({sub()})) -> Tail..."


def typed_chunk(rng: random.Random, index: int) -> str:
    depth = 1 + index % 4

    def ty() -> str:
        return type_expr(rng, depth)

    exported = rng.choice(("", "export "))
    type_function = (
        (f"{exported}type function generated<T>(t) return t end",)
        if index % 4 == 0
        else ()
    )
    attribute = ("@native ", "@checked ", "")[index % 3]
    return "\n".join(
        (
            f"{exported}type T<A = number, Tail... = ({ty()}, ...string)> = {ty()}",
            f"local type: {ty()}, value: {ty()} = a, b",
            f"local function f<U, P...>(x: {ty()}, ...: P...): (({ty()}), P...)",
            f"    for i: number = 1, 2 do value = x :: ({ty()}) end",
            f"    for a: {ty()}, b: number in iter do print(a, b) end",
            "    return x, ...",
            "end",
            f"function mod:method(x: {ty()}, ...: {ty()}): () return end",
            *type_function,
            f"return {attribute}function(p: {ty()}): {ty()} return p end, (value :: ({ty()}))",
        )
    )


def expr51(rng: random.Random, depth: int, vararg: bool) -> str:
    literals = ("nil", "true", "false", "'sample'", "0x42", "1.25", "2e-2", "a", "x")
    if depth <= 0 or rng.randrange(3) == 0:
        return rng.choice(literals + (("...",) if vararg else ()))

    def sub() -> str:
        return expr51(rng, depth - 1, vararg)

    mode = rng.randrange(8)
    if mode == 0:
        op = rng.choice([candidate for candidate in BINARY if candidate != "//"])
        return f"({sub()}) {op} ({sub()})"
    if mode == 1:
        return f"{rng.choice(UNARY)} ({sub()})"
    if mode == 2:
        return f"({sub()}).field[{sub()}]"
    if mode == 3:
        return f"obj:method(({sub()}), ({sub()}))"
    if mode == 4:
        return f"{{ key = {sub()}, [({sub()})] = ({sub()}), ({sub()}); }}"
    if mode == 5:
        return f"function(a, ...) return {expr51(rng, depth - 1, True)}, ... end"
    if mode == 6:
        return rng.choice(('a"str"', 'a:b"str"', "a[[abc]]"))
    return f"({sub()})"


def statement51(rng: random.Random, depth: int, vararg: bool) -> str:
    n = rng.randrange(1000)
    value = expr51(rng, 1 + rng.randrange(3), vararg)
    if depth <= 0 or rng.randrange(3) == 0:
        return rng.choice(
            (
                f"local x{n}, y{n} = {value}, {n}",
                f"x{n}, obj.x = ({value}), {n}",
                f"f{n}({value})",
            )
        )

    def fragment() -> str:
        return statement51(rng, depth - 1, vararg)

    mode = rng.randrange(8)
    if mode == 0:
        return f"do {fragment()} end"
    if mode == 1:
        return f"if ({value}) then {fragment()} elseif x then {fragment()} else {fragment()} end"
    if mode == 2:
        return f"while ({value}) do {fragment()}; break end"
    if mode == 3:
        return f"repeat {fragment()} until ({value})"
    if mode == 4:
        return f"for i = 1, {n + 1}, 2 do {fragment()} end"
    if mode == 5:
        return f"for k, v in next, items do {fragment()} end"
    body = statement51(rng, depth - 1, mode == 6)
    if mode == 6:
        return f"function a{n}.b:c(p, ...) {body}; return p, ... end"
    return f"local function f{n}(x) {body}; return x end"


def rejection(rng: random.Random, index: int, dialect: str) -> str:
    digit = rng.randrange(10)
    name = f"probe_{rng.randrange(10000)}"
    newline = rng.choice(("\r", "\r\n", "\n\r"))
    common = (
        f"return 0x{digit}g",
        f"return {digit}e+",
        rf"return '\{rng.randrange(256, 1000)}'",
        f"return 'left{newline}right'",
        "local read, write, type, export, continue = )",
        "local x = 1\n#!/bin/lub",
    )
    variants: tuple[str, ...]
    if dialect == "lua51":
        variants = common + (
            "return [[prefix [[nested]]",
            "--[[prefix [[nested]]\nreturn 1",
            f"return 0b{digit}",
            f"local {name}: number = 1",
        )
    else:
        literal = rng.choice(("'{}'", '"{}"', "`{{1}}{}`", "`{}{{1}}`"))
        malformed = literal.format(rng.choice((r"\x", r"\u{}", r"\u{110000}")))
        variants = common + (
            "return " + malformed,
            f"return 0x{digit}p4",
            f"@unknown_{name} function f() end",
            f"return @unknown_{name} function() end",
            f"type function {name}(,) end",
            f"type T = {{a: number{rng.choice((',', ';'))} {rng.choice(('read', 'write'))} ]",
            f"type T = {{x: number, write write [{name}]: number}}",
        )
    return variants[index % len(variants)]


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--kind", choices=("expr", "chunk", "typed"), required=True)
    arg.add_argument("--dialect", choices=("luau", "lua51"), default="luau")
    arg.add_argument("--count", type=int, required=True)
    arg.add_argument("--seed", type=int, required=True)
    arg.add_argument("--out", type=Path, required=True)
    arg.add_argument("--reject", action="store_true")
    args = arg.parse_args()
    if args.count < 1:
        arg.error("--count must be positive")
    if args.dialect == "lua51" and args.kind == "typed":
        arg.error("typed programs are not Lua 5.1")
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    for i in range(args.count):
        if args.reject:
            value = rejection(rng, i, args.dialect)
        elif args.dialect == "lua51":
            result = "return (" + expr51(rng, 1 + i % 8, True) + ")"
            body = (
                []
                if args.kind == "expr"
                else [statement51(rng, i % 5, True) for _ in range(1 + i % 4)]
            )
            value = ";\n".join([*body, result])
        elif args.kind == "expr":
            value = "return " + expr(rng, 1 + i % 8)
        elif args.kind == "typed":
            value = typed_chunk(rng, i)
        else:
            body = [statement(rng, i % 5) for _ in range(1 + i % 4)]
            body.append("return (" + expr(rng, 1 + i % 4) + ")")
            value = ";\n".join(body)
        if not args.reject and args.kind == "chunk" and i % 20 == 0:
            value = (
                "#!/usr/bin/env lub\nlocal read, write, type, export, continue = 0\n"
                + value
            )
        if not args.reject and args.kind == "chunk" and i % 20 == 1:
            newlines = (
                ("\r", "\r\n", "\n\r") if args.dialect == "lua51" else ("\r", "\r\n")
            )
            newline = newlines[(i // 20) % len(newlines)]
            value = "local newline = 'a" + chr(92) + newline + "b'\n" + value
        extension = "lua" if args.dialect == "lua51" else "luau"
        (args.out / f"{i:05}.{extension}").write_text(value + "\n", encoding="utf-8")
    mode = "rejected" if args.reject else "valid"
    print(
        f"generated {args.count} {mode} {args.dialect} {args.kind} inputs (seed {args.seed})"
    )


if __name__ == "__main__":
    main()
