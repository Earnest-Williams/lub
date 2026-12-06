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
            f"return function(p: {ty()}): {ty()} return p end, (value :: ({ty()}))",
        )
    )


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--kind", choices=("expr", "chunk", "typed"), required=True)
    arg.add_argument("--count", type=int, required=True)
    arg.add_argument("--seed", type=int, required=True)
    arg.add_argument("--out", type=Path, required=True)
    args = arg.parse_args()
    if args.count < 1:
        arg.error("--count must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    for i in range(args.count):
        if args.kind == "expr":
            value = "return " + expr(rng, 1 + i % 8)
        elif args.kind == "typed":
            value = typed_chunk(rng, i)
        else:
            body = [statement(rng, i % 5) for _ in range(1 + i % 4)]
            body.append("return (" + expr(rng, 1 + i % 4) + ")")
            value = ";\n".join(body)
        (args.out / f"{i:05}.luau").write_text(value + "\n", encoding="utf-8")
    print(f"generated {args.count} {args.kind} inputs (seed {args.seed})")


if __name__ == "__main__":
    main()
