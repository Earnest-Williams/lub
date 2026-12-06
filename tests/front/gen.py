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


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--kind", choices=("expr",), required=True)
    arg.add_argument("--count", type=int, required=True)
    arg.add_argument("--seed", type=int, required=True)
    arg.add_argument("--out", type=Path, required=True)
    args = arg.parse_args()
    if args.count < 1:
        arg.error("--count must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    for i in range(args.count):
        value = expr(rng, 1 + i % 8)
        (args.out / f"{i:05}.luau").write_text(f"return {value}\n", encoding="utf-8")
    print(f"generated {args.count} {args.kind} inputs (seed {args.seed})")


if __name__ == "__main__":
    main()
