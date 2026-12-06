#!/usr/bin/env python3
"""Make seeded, single-edit mutations at token boundaries and inside literals."""

from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import random

from differential import long_level, tokens
from oracle import reference_files

KINDS = ("delete", "duplicate", "insert", "swap", "truncate", "literal")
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
    b"read",
    b"write",
    b"@unknown",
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
def token_spans(source: bytes, dialect: str) -> list[tuple[int, int]]:
    return [
        (first, limit)
        for kind, first, limit, _ in tokens(source, dialect)
        if kind not in {"whitespace", "line_comment", "long_comment", "shebang", "eof"}
    ]


@lru_cache(maxsize=256)
def literal_bytes(source: bytes, dialect: str) -> dict[int, str]:
    offsets: dict[int, str] = {}
    for kind, first, limit, diagnostic in tokens(source, dialect):
        if kind in {
            "string",
            "interp_simple",
            "interp_begin",
            "interp_mid",
            "interp_end",
        }:
            body_first, body_limit = first + 1, limit - 1
        elif kind == "number":
            body_first, body_limit = first, limit
        elif kind in {"long_string", "long_comment"} and diagnostic is None:
            opener = first + 2 if kind == "long_comment" else first
            level, second = long_level(source, opener)
            assert level is not None
            body_first, body_limit = second + 1, limit - level - 2
        else:
            continue
        offsets.update((at, kind) for at in range(body_first, body_limit))
    return offsets


def mutate(
    source: bytes, rng: random.Random, dialect: str
) -> tuple[str, int, int, bytes]:
    spans = token_spans(source, dialect)
    if not spans:
        raise ValueError("cannot mutate an empty token stream")
    literals = literal_bytes(source, dialect)
    operations = tuple(
        kind
        for kind in KINDS
        if (kind != "swap" or len(spans) > 1) and (kind != "literal" or literals)
    )
    while True:
        kind = rng.choice(operations)
        if kind == "literal":
            at = rng.choice(tuple(literals))
            replacement = b"0129xupG{}\\.\r\n#"
            if literals[at] != "number":
                replacement += b"\x00"
            changed = rng.choice([char for char in replacement if char != source[at]])
            return kind, at, at + 1, bytes((changed,))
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
            kind not in {"whitespace", "line_comment", "long_comment", "shebang", "eof"}
            for kind, _, _, _ in tokens(data, args.dialect)
        ):
            sources.append((path, data))
    if not sources:
        arg.error("no nonempty token streams")
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    counts = dict.fromkeys(KINDS, 0)
    literal_counts: Counter[str] = Counter()
    nul_counts: Counter[str] = Counter()
    suffix = "lua" if args.dialect == "lua51" else "luau"
    for index in range(args.count):
        path, data = rng.choice(sources)
        kind, first, limit, inserted = mutate(data, rng, args.dialect)
        literal_kind = (
            literal_bytes(data, args.dialect)[first] if kind == "literal" else None
        )
        if literal_kind is not None:
            literal_counts[literal_kind] += 1
            if inserted == b"\x00":
                nul_counts[literal_kind] += 1
        out = args.out / f"{index:05}.{suffix}"
        out.write_bytes(data[:first] + inserted + data[limit:])
        out.with_suffix(".json").write_text(
            json.dumps(
                {
                    "original": str(path),
                    "mutation": kind,
                    "literalKind": literal_kind,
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
    if args.count >= 100 and not counts["literal"]:
        arg.error("no in-literal edits generated")
    print(f"{args.count} mutations (seed {args.seed}): {counts}")
    print(
        f"Literal edits by token: {dict(sorted(literal_counts.items()))}; NUL: {dict(sorted(nul_counts.items()))}"
    )


if __name__ == "__main__":
    main()
