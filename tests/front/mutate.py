#!/usr/bin/env python3
"""Make seeded, single-edit mutations at lexical token boundaries."""

from __future__ import annotations

import argparse
from functools import lru_cache
import json
from pathlib import Path
import random

from differential import tokens
from oracle import reference_files

KINDS = ("delete", "duplicate", "insert", "swap", "truncate")
INSERTIONS = (
    b"end",
    b"else",
    b"until",
    b")",
    b"]",
    b"}",
    b",",
    b";",
    b"=",
    b"then",
    b"do",
    b"in",
    b"local",
    b"true",
    b"if",
    b"(",
    b"[",
    b"{",
    b"+",
    b"-",
    b":",
    b"::",
    b"?",
    b"break",
    b"continue",
    b"yield",
    b"x",
    b"42",
)


def inputs(paths: list[Path]) -> list[Path]:
    return sorted(
        {
            candidate.resolve()
            for path in paths
            for candidate in (reference_files(path) if path.is_dir() else [path])
        }
    )


@lru_cache(maxsize=256)
def token_spans(source: bytes) -> list[tuple[int, int]]:
    return [
        (first, limit)
        for kind, first, limit, _ in tokens(source)
        if kind not in {"whitespace", "line_comment", "long_comment", "eof"}
    ]


def mutate(source: bytes, rng: random.Random) -> tuple[str, int, int, bytes]:
    spans = token_spans(source)
    if not spans:
        raise ValueError("cannot mutate an empty token stream")
    operations = (
        KINDS if len(spans) > 1 else tuple(kind for kind in KINDS if kind != "swap")
    )
    while True:
        kind = rng.choice(operations)
        index = rng.randrange(len(spans) - (kind == "swap"))
        first, limit = spans[index]
        if kind == "delete":
            return kind, first, limit, b" "
        if kind == "duplicate":
            return kind, limit, limit, b" " + source[first:limit] + b" "
        if kind == "insert":
            return kind, first, first, b" " + rng.choice(INSERTIONS) + b" "
        if kind == "truncate":
            return kind, first, len(source), b""
        after, stop = spans[index + 1]
        left, right = source[first:limit], source[after:stop]
        if left != right:
            return (
                kind,
                first,
                stop,
                b" " + right + (source[limit:after] or b" ") + left + b" ",
            )


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--from", dest="sources", nargs="+", required=True, type=Path)
    arg.add_argument("--count", type=int, required=True)
    arg.add_argument("--seed", type=int, required=True)
    arg.add_argument("--out", type=Path, required=True)
    arg.add_argument("--dialect", choices=("luau", "lua51"), default="luau")
    args = arg.parse_args()
    if args.count < 1:
        arg.error("--count must be positive")
    sources = []
    for path in inputs(args.sources):
        data = path.read_bytes()
        if any(
            kind not in {"whitespace", "line_comment", "long_comment", "eof"}
            for kind, _, _, _ in tokens(data)
        ):
            sources.append((path, data))
    if not sources:
        arg.error("no nonempty token streams")
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    counts = dict.fromkeys(KINDS, 0)
    suffix = "lua" if args.dialect == "lua51" else "luau"
    for index in range(args.count):
        path, data = rng.choice(sources)
        kind, first, limit, inserted = mutate(data, rng)
        out = args.out / f"{index:05}.{suffix}"
        out.write_bytes(data[:first] + inserted + data[limit:])
        out.with_suffix(".json").write_text(
            json.dumps(
                {
                    "original": str(path),
                    "mutation": kind,
                    "offset": first,
                    "oldLimit": limit,
                    "newLimit": first + len(inserted),
                    "dialect": args.dialect,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        counts[kind] += 1
    print(f"{args.count} mutations (seed {args.seed}): {counts}")


if __name__ == "__main__":
    main()
