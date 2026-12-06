#!/usr/bin/env python3
"""Check an independent syntax acceptance table against both pinned oracles."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import tempfile

from compare import dump_batch
from oracle import ROOT, lua51_valid, luau_valid


@dataclass(frozen=True)
class Case:
    label: str
    source: bytes
    luau: bool
    lua51: bool


CASES = (
    Case("empty", b"", True, True),
    Case("shebang", b"#!/usr/bin/env lub\nreturn 1", True, True),
    Case("shebang-only", b"#!/bin/lub", True, True),
    Case("bare-luau-shebang", b"#!", False, True),
    Case("short-luau-shebang", b"#!x", True, True),
    Case("empty-luau-shebang-line", b"#!\n", True, True),
    Case("hash-comment", b"# comment\nreturn 1", False, True),
    Case("hash-before-lf", b"#\nreturn 1", False, True),
    Case("bare-hash", b"#", False, True),
    Case("indented-hash-comment", b"  # x\nreturn 1", False, False),
    Case("late-shebang", b"\n#!/bin/lub\nreturn 1", False, False),
    Case("indented-shebang", b" #!/bin/lub\nreturn 1", False, False),
    Case("concat-hex", b"return 0x1..2", True, True),
    Case("concat-exp", b"return 1e2..3", True, True),
    Case("concat-hex-ending-e", b"return 0x1e..2", True, True),
    Case("concat-binary", b"return 0b1..2", True, False),
    Case("concat-fraction", b"return 1.5..2", False, False),
    Case("concat-integer", b"return 1..2", False, False),
    Case("concat-broken-exp", b"return 3e..2", False, False),
    Case("concat-leading-dot-exp", b"return .5e1..2", True, True),
    Case("concat-legacy-hex-p", b"return 0x1p4..2", False, True),
    Case("hex-int", b"return 0x1af", True, True),
    Case("hex-p", b"return 0x1p4", False, True),
    Case("hex-fraction", b"return 0x1.8p+2", False, False),
    Case("hex-empty", b"return 0x", False, False),
    Case("broken-exp", b"return 1e+", False, False),
    Case("binary", b"return 0b110", True, False),
    Case("binary-bad", b"return 0b102", False, False),
    Case("decimal-underscores", b"return 12_345", True, False),
    Case("contextual-locals", b"local read,write,type,export,continue = 1", True, True),
    Case(
        "contextual-call", b"continue(); read(); write(); type(); export()", True, True
    ),
    Case("continue-statement", b"while true do continue end", True, False),
    Case("type-alias", b"export type T = number", True, False),
    Case("type-function", b"type function f(t) return t end", True, False),
    Case(
        "export-type-function", b"export type function f(t) return t end", True, False
    ),
    Case("type-function-name", b"type function (t) return t end", False, False),
    Case("type-function-generic", b"type function f<T>(t) return t end", True, False),
    Case("read-field", b"type T = {read x: number}", True, False),
    Case("read-named-field", b"type T = {read: number}", True, False),
    Case("write-without-type", b"type T = {write}", False, False),
    Case("write-indexer", b"type T = {write [string]: number}", True, False),
    Case("read-after-comma", b"type T = {a:number, read", False, False),
    Case(
        "double-write",
        b"type T = {a:number, write write [string]: number}",
        False,
        False,
    ),
    Case("write-before-bracket", b"type T = {a:number, write ]", False, False),
    Case("native-function", b"@native function f() end", True, False),
    Case("unknown-function", b"@unknown function f() end", False, False),
    Case("native-expression", b"local f = @native function() end", True, False),
    Case("unknown-expression", b"return @unknown function() end", False, False),
    Case("nul-long-string", b"return [[a\x00b]]", False, True),
    Case("nul-leveled-long-string", b"return [==[\x00]==]", False, True),
    Case("nul-long-comment", b"--[[a\x00b]] return 1", False, True),
    Case("nul-line-comment", b"--a\x00b\nreturn 1", True, True),
    Case("nested-string", b"return [[outer [[inner]]", True, False),
    Case("nested-comment", b"--[[outer [[inner]]\nreturn 1", True, False),
    Case("nested-level-one", b"return [=[outer [[inner]]]=]", True, True),
)

ESCAPES = (
    ("hex", rb"\x2a", True, True),
    ("hex-empty", rb"\x", False, True),
    ("hex-short", rb"\x2", False, True),
    ("hex-non-digit", rb"\xGG", False, True),
    ("unicode", rb"\u{1f642}", True, True),
    ("unicode-max", rb"\u{10ffff}", True, True),
    ("unicode-empty", rb"\u{}", False, True),
    ("unicode-too-high", rb"\u{110000}", False, True),
    ("unicode-missing-close", rb"\u{123", False, True),
    ("decimal-max", rb"\255", True, True),
    ("decimal-over", rb"\256", False, False),
    ("decimal-over-max", rb"\999", False, False),
    ("backslash", rb"\\", True, True),
)


def cases() -> tuple[Case, ...]:
    rows = list(CASES)
    for name, escape, luau, lua51 in ESCAPES:
        for label, opener, closer in (
            ("single", b"'", b"'"),
            ("double", b'"', b'"'),
            ("interp", b"`", b"`"),
            ("interp-head", b"`", b"{1}`"),
            ("interp-middle", b"`{1}", b"{2}`"),
            ("interp-tail", b"`{1}", b"`"),
        ):
            rows.append(
                Case(
                    f"{name}-{label}",
                    b"return " + opener + escape + closer,
                    luau,
                    lua51 and label in {"single", "double"},
                )
            )
    for name, newline in (("cr", b"\r"), ("crlf", b"\r\n"), ("lfcr", b"\n\r")):
        for raw in (False, True):
            rows.append(
                Case(
                    f"{name}-{'raw' if raw else 'escaped'}",
                    b"return 'a" + (b"" if raw else b"\\") + newline + b"b'",
                    not raw and name != "lfcr",
                    not raw,
                )
            )
        rows.append(Case(f"{name}-long", b"return [[a" + newline + b"b]]", True, True))
    return tuple(rows)


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    arg.add_argument("--reject-luau", type=Path)
    arg.add_argument("--reject-lua51", type=Path)
    args = arg.parse_args()
    interpreter = args.interpreter
    if "/" in interpreter:
        interpreter = str(Path(interpreter).resolve())
    table = cases()
    failures = 0
    with tempfile.TemporaryDirectory() as work:
        paths = []
        for case in table:
            path = Path(work) / (case.label + ".lua")
            path.write_bytes(case.source)
            paths.append(path)
        for dialect in ("luau", "lua51"):
            for start in range(0, len(paths), 48):
                batch = paths[start : start + 48]
                parsed = dump_batch(batch, interpreter, dialect=dialect)
                for case, path, got in zip(
                    table[start : start + 48], batch, parsed, strict=True
                ):
                    expected = case.luau if dialect == "luau" else case.lua51
                    oracle = (
                        luau_valid(path) if dialect == "luau" else lua51_valid(path)
                    )
                    actual = not got["diagnostics"]
                    if (
                        oracle != expected
                        or actual != expected
                        or not got["lossless"]
                        or got["violations"]
                    ):
                        failures += 1
                        print(
                            f"{dialect}/{case.label}: expected={expected} oracle={oracle} "
                            f"parser={actual} lossless={got['lossless']} "
                            f"violations={got['violations']} diagnostics={got['diagnostics']}"
                        )
    print(f"{2 * len(table) - failures}/{2 * len(table)} acceptance checks passed")
    for dialect, directory in (
        ("luau", args.reject_luau),
        ("lua51", args.reject_lua51),
    ):
        if directory is None:
            continue
        paths = sorted(directory.glob("*.luau" if dialect == "luau" else "*.lua"))
        if not paths:
            arg.error(f"{directory}: no {dialect} rejection cases")
        rejected = 0
        for start in range(0, len(paths), 48):
            batch = paths[start : start + 48]
            for path, got in zip(
                batch,
                dump_batch(batch, interpreter, dialect=dialect),
                strict=True,
            ):
                oracle = luau_valid(path) if dialect == "luau" else lua51_valid(path)
                if (
                    oracle is False
                    and got["diagnostics"]
                    and got["lossless"]
                    and not got["violations"]
                ):
                    rejected += 1
                else:
                    failures += 1
                    if failures <= 16:
                        print(
                            f"{path}: expected rejection; oracle={oracle} "
                            f"lossless={got['lossless']} diagnostic={got['diagnostics']} "
                            f"violations={got['violations']}"
                        )
        print(f"{dialect}: {rejected}/{len(paths)} generated rejections matched")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
