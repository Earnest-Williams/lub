"""L9: f32 and f64 in lub1.

Checks the floating-point reference table in docs/spec/systems-types.md,
float refusals, and an independent C caller built by GCC and Clang at -O2
that exercises the System V SSE and mixed INTEGER/SSE classifications.
"""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPEC = ROOT / "docs" / "spec" / "systems-types.md"
PREFIX = "--!lub\nsystems function main(): i32\n"
TRAP = re.compile(rb"lub1: conversion range '([a-z0-9]+)' at byte (\d+)\n")


def command(args, **options):
    return subprocess.run(args, check=False, capture_output=True, timeout=30, **options)


def build(compiler, source, output, admission=None):
    data = source.encode() if isinstance(source, str) else source
    result = command([compiler], input=data)
    if result.returncode or result.stderr or not result.stdout.startswith(b"\x7fELF"):
        raise AssertionError((source, result))
    output.write_bytes(result.stdout)
    output.chmod(0o700)
    if admission:
        admitted = command([admission, output])
        if admitted.returncode:
            raise AssertionError(admitted)


def rows():
    text = SPEC.read_text()
    start = text.index("### Floating-point outcomes")
    section = text[start:text.index("\n## ", start)]
    found = []
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`") and cells[1].startswith("`"):
            found.append((cells[0].strip("`"), cells[1].strip("`"), cells[2]))
    return found


def check_table(compiler, work):
    table = rows()
    if len(table) < 80:
        raise AssertionError(f"only {len(table)} floating-point rows")
    image = work / "row"
    traps = 0
    for source, ty, outcome in table:
        if outcome.startswith("trap"):
            body = f"local v: {ty} = {source}\nreturn 0\nend\n"
            build(compiler, PREFIX + body, image)
            run = command([image])
            match = TRAP.fullmatch(run.stderr)
            if run.returncode != 134 or not match or match.group(1).decode() != ty:
                raise AssertionError((source, run))
            start = len((PREFIX + f"local v: {ty} = ").encode())
            if not start <= int(match.group(2)) < start + len(source.encode()):
                raise AssertionError((source, "trap site"))
            build(compiler, PREFIX + f"if false then local v: {ty} = {source} end\nreturn 5\nend\n", image)
            if command([image]).returncode != 5:
                raise AssertionError((source, "untaken branch"))
            traps += 1
            continue
        if outcome == "NaN":
            check = "v ~= v"
        elif outcome.startswith("bits "):
            bits = outcome[len("bits "):].strip("`")
            width = "u32" if ty == "f32" else "u64"
            check = f"bitcast({width}, v) == {bits}"
        else:
            check = f"v == {outcome.strip('`')}"
        program = PREFIX + f"local v: {ty} = {source}\nif {check} then return 0 end\nreturn 1\nend\n"
        build(compiler, program, image)
        run = command([image])
        if (run.returncode, run.stdout, run.stderr) != (0, b"", b""):
            raise AssertionError((source, ty, outcome, run))
    print(f"L9: {len(table)} floating-point rows from systems-types.md "
          f"({traps} conversion traps also untaken)")


REFUSALS = [
    ("bitwise and on f64", "local x = 1.0 & 2.0"),
    ("shift of f64", "local x = 1.0 << 1"),
    ("wrapping add on f64", "local x = 1.0 +% 2.0"),
    ("bitwise not on f64", "local x = ~1.0"),
    ("quot on f64", "local x = quot(1.0, 2.0)"),
    ("modular cast of f64", "local x = 1.0 as i64"),
    ("modular cast to f64", "local x = 1 as f64"),
    ("mixed f32 and f64", "local x = f32(1) + f64(1)"),
    ("f64 to f32 implicitly", "local x: f32 = f64(1)"),
    ("integer and f64", "local x = 1.0 + i64(1)"),
    ("inexact integer literal for f32", "local x: f32 = 16777217"),
    ("integer literal beyond i64 for f64", "local x: f64 = 9223372036854775808"),
    ("integer division with /", "local x = i64(7) / i64(2)"),
    ("f64 condition", "if 1.0 then return 1 end"),
    ("bitcast size mismatch", "local x = bitcast(u32, 1.0)"),
    ("bitcast to bool", "local x = bitcast(bool, u8(1))"),
    ("bitcast of a pointer", "local n: i64 = 0\nlocal x = bitcast(u64, &n)"),
    ("bitcast to a pointer", "local x = bitcast(*i64, u64(8))"),
    ("unary minus then as", "local x = -1.0 as i32"),
    ("float literal for an integer", "local x: i32 = 1.5"),
    ("malformed exponent", "local x = 1.0e"),
    ("trailing dot", "local x = 1.e5"),
]


def check_refusals(compiler):
    for name, body in REFUSALS:
        source = PREFIX + body + "\nreturn 0\nend\n"
        result = command([compiler], input=source.encode())
        if result.returncode != 1 or result.stdout or not result.stderr.startswith(
            b"lub1: invalid or unsupported source at byte "
        ):
            raise AssertionError((name, result))
    long_literal = PREFIX + "local x = 1.0000000000000000001\nreturn 0\nend\n"
    result = command([compiler], input=long_literal.encode())
    if result.returncode != 1 or not result.stderr.startswith(b"lub1: bootstrap limit exceeded at byte "):
        raise AssertionError(("19 significant digits", result))
    trailing = PREFIX + "local x: f64 = 1.000000000000000000000000\nif bitcast(u64, x) == 0x3ff0000000000000 then return 0 end\nreturn 1\nend\n"
    result = command([compiler], input=trailing.encode())
    if result.returncode or result.stderr:
        raise AssertionError(("trailing zeros beyond the digit limit", result))
    print(f"L9: {len(REFUSALS)} float refusals; 19 significant digits is a reported limit, "
          "trailing zeros are not")


def check_abi(compiler, admission, work):
    image = work / "abi"
    build(compiler, (HERE / "abi.lub").read_bytes(), image, admission)
    for cc in ("gcc", "clang"):
        host = work / f"abi-{cc}"
        made = command([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", host, HERE / "abi.c"])
        if made.returncode:
            raise AssertionError((cc, made))
        run = command([host, image])
        if (run.returncode, run.stdout, run.stderr) != (0, b"L9 ABI: independent C caller passed\n", b""):
            raise AssertionError((cc, run))
        print(f"L9 ABI: optimized {cc} caller passed")


def check_fenv(compiler, admission, work):
    image = work / "fenv"
    build(compiler, (HERE / "fenv.lub").read_bytes(), image, admission)
    for cc in ("gcc", "clang"):
        host = work / f"fenv-{cc}"
        made = command([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", host, HERE / "fenv.c"])
        if made.returncode:
            raise AssertionError((cc, made))
        run = command([host, image])
        if run.returncode or run.stderr:
            raise AssertionError((cc, run))
        print(f"L9 floating-point environment: {cc}: {run.stdout.decode().splitlines()[-1]}")


def check_program(compiler, admission, work):
    image = work / "program"
    build(compiler, (HERE / "program.lub").read_bytes(), image, admission)
    run = command([image])
    if (run.returncode, run.stdout, run.stderr) != (0, b"", b""):
        raise AssertionError(("program", run))
    print("L9: f64 arrays in records through pointers, f64 views, f32 function values and "
          "ten mixed float arguments between Lub functions ran")


def check_eidolon(eidolon, admission, work):
    build(eidolon, (HERE / "abi.lub").read_bytes(), work / "abi-eidolon", admission)
    build(eidolon, (HERE / "program.lub").read_bytes(), work / "program-eidolon", admission)
    print("L9: Eidolon target builds of the SSE ABI fixture and the float program admitted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("admission", type=Path)
    parser.add_argument("--eidolon-compiler", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    admission = args.admission.resolve(strict=True)
    with tempfile.TemporaryDirectory() as raw:
        work = Path(raw)
        check_abi(compiler, admission, work)
        check_fenv(compiler, admission, work)
        check_program(compiler, admission, work)
        if args.eidolon_compiler:
            check_eidolon(args.eidolon_compiler.resolve(strict=True), admission, work)
        check_table(compiler, work)
        check_refusals(compiler)


if __name__ == "__main__":
    main()
