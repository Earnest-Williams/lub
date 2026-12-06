#!/usr/bin/env python3
"""Feed source bytes to the round-trip checker under either interpreter."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from oracle import LUAU_AST, LUAU_SOURCE, ROOT, reference_files
from test_oracle import test_reference_corpus

TESTS = Path(__file__).resolve().parent
BATCH_SIZE = 24


def literal(raw: bytes) -> str:
    return '"' + "".join(f"\\{byte:03d}" for byte in raw) + '"'


def check_batch(interpreter: str, paths: list[Path]) -> int:
    lines = [
        "local check",
        'if _VERSION == "Luau" then',
        '    check = require("./roundtrip_check")',
        "else",
        '    check = dofile("tests/front/roundtrip_check.luau")',
        "end",
        "local passed = 0",
    ]
    for path in paths:
        name = literal(str(path).encode())
        data = literal(path.read_bytes())
        lines.append(f"if check({name}, {data}) then passed = passed + 1 end")
    lines.append(f'print("batch passed " .. passed)')
    with NamedTemporaryFile(
        mode="w", encoding="ascii", dir=TESTS, suffix=".luau", prefix=".roundtrip-"
    ) as script:
        script.write("\n".join(lines))
        script.flush()
        run = subprocess.run(
            [interpreter, script.name],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
    output = run.stdout.splitlines()
    if not output or not output[-1].startswith("batch passed "):
        raise RuntimeError(f"round-trip runner did not report a count: {run.stderr}")
    for line in output[:-1]:
        print(line)
    count = int(output[-1].removeprefix("batch passed "))
    if count != sum(line.startswith("ok  ") for line in output[:-1]):
        raise RuntimeError("round-trip runner returned inconsistent results")
    if len(output) != len(paths) + 1:
        raise RuntimeError("round-trip runner did not report one verdict per file")
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interpreter", help="Path to Luau or Lua 5.4")
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--pinned-corpus", action="store_true")
    parser.add_argument("--luau-source", type=Path, default=LUAU_SOURCE)
    parser.add_argument("--luau-ast", type=Path, default=LUAU_AST)
    args = parser.parse_args()
    interpreter = args.interpreter
    if "/" in interpreter:
        interpreter = str(Path(interpreter).resolve())
    paths = [path.resolve() for path in args.files]
    if args.pinned_corpus:
        test_reference_corpus(args.luau_source, args.luau_ast)
        paths.extend(reference_files(args.luau_source.resolve()))
        paths.extend(sorted((ROOT / "front").rglob("*.luau")))
        paths.extend(
            sorted(p for p in TESTS.rglob("*.luau") if not p.name.startswith("."))
        )
    if not paths:
        parser.error("pass at least one file or --pinned-corpus")
    paths = list(dict.fromkeys(paths))
    passed = sum(
        check_batch(interpreter, paths[i : i + BATCH_SIZE])
        for i in range(0, len(paths), BATCH_SIZE)
    )
    print(f"{passed}/{len(paths)} files round-tripped with zero violations")
    if passed != len(paths):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
