#!/usr/bin/env python3
"""Exercise hostile inputs and benchmark 1 MiB of repeated pinned conformance source."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time

from oracle import LUAU_ORACLE_NESTING_LIMIT, LUAU_SOURCE, ROOT
from roundtrip import literal
from test_oracle import verified_reference_paths

MIB = 1024 * 1024
TESTS = Path(__file__).resolve().parent


def conformance_bytes(luau_source: Path) -> tuple[bytes, int, int]:
    directory = luau_source / "tests" / "conformance"
    originals = [
        p for p in verified_reference_paths(luau_source) if directory in p.parents
    ]
    if not originals:
        raise ValueError(f"{directory}: no pinned conformance files")
    wrapped = [b"do\n" + p.read_bytes() + b"\nend\n" for p in originals]
    fixture = bytearray()
    count = 0
    while True:
        block = wrapped[count % len(wrapped)]
        if len(fixture) + len(block) > MIB:
            break
        fixture.extend(block)
        count += 1
    smallest = min(wrapped, key=len)
    remaining = MIB - len(fixture)
    count += remaining // len(smallest)
    fixture.extend(smallest * (remaining // len(smallest)))
    fixture.extend(b" " * (remaining % len(smallest)))
    return bytes(fixture), count, len(originals)


def run(interpreter: str, luau_source: Path) -> None:
    data, repetitions, files = conformance_bytes(luau_source)
    lines = [
        "local benchmark",
        'if _VERSION == "Luau" then',
        '    benchmark = require("./robustness")',
        "else",
        '    benchmark = dofile("tests/front/robustness.luau")',
        "end",
        "benchmark(table.concat({",
    ]
    blocks = range(0, len(data), 16384)
    lines.extend(literal(data[start : start + 16384]) + "," for start in blocks)
    lines.append("}))")
    with NamedTemporaryFile(
        dir=TESTS, prefix=".benchmark-", suffix=".luau", mode="w", encoding="ascii"
    ) as script:
        script.write("\n".join(lines))
        script.flush()
        start = time.monotonic()
        subprocess.run([interpreter, script.name], cwd=ROOT, timeout=60, check=True)
        print(
            f"{repetitions} whole wrapped conformance chunks (from {files} pinned files)"
        )
        print(
            f"{time.monotonic() - start:.3f} s wall time including hostile cases and invariant checks"
        )

    with TemporaryDirectory() as work:
        paths = []
        for n in (LUAU_ORACLE_NESTING_LIMIT - 1, LUAU_ORACLE_NESTING_LIMIT):
            path = Path(work) / f"nesting-{n + 1}.luau"
            path.write_text(
                "return " + "(" * n + "1" + ")" * n + "\n", encoding="ascii"
            )
            paths.append(path)
        outcome = subprocess.run(
            [
                sys.executable,
                str(TESTS / "compare.py"),
                "--locations",
                "--interpreter",
                interpreter,
                *map(str, paths),
            ],
            cwd=ROOT,
            timeout=60,
            capture_output=True,
            text=True,
            check=True,
        )
        assert (
            "1/1 files agree structurally and by location" in outcome.stdout
        ), outcome.stdout
        expected = f"Excluded 1 input(s) from Luau oracle comparison (nesting above {LUAU_ORACLE_NESTING_LIMIT})"
        assert expected in outcome.stdout, outcome.stdout
        print(outcome.stdout, end="")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    parser.add_argument("--luau-source", type=Path, default=LUAU_SOURCE)
    args = parser.parse_args()
    interpreter = args.interpreter
    if "/" in interpreter:
        interpreter = str(Path(interpreter).resolve())
    run(interpreter, args.luau_source.resolve())


if __name__ == "__main__":
    main()
