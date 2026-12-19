"""L8: pointers, typed arrays and views, every integer width and function values.

Checks lub1 against the hand-worked outcome tables in
docs/spec/systems-types.md, the hash-table systems program, refusals of
forms the specification does not allow, run-time traps, and an
independent C caller built by GCC and Clang at -O2.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPEC = ROOT / "docs" / "spec" / "systems-types.md"
PREFIX = "--!lub\nsystems function main(): i32\n"
MIN32 = "local min32: i32 = -i32(2147483647) - i32(1)\n"
TRAP = re.compile(
    rb"lub1: (\S+ overflow|zero divisor|shift count|conversion range|index out of bounds|nil)"
    rb"( '[^']*')? at byte (\d+)\n"
)


def command(args, **options):
    return subprocess.run(args, check=False, capture_output=True, timeout=30, **options)


def build(compiler, source, output, admission=None):
    result = command([compiler], input=source.encode() if isinstance(source, str) else source)
    if result.returncode or result.stderr or not result.stdout.startswith(b"\x7fELF"):
        raise AssertionError((source, result))
    output.write_bytes(result.stdout)
    output.chmod(0o700)
    if admission:
        admitted = command([admission, output])
        if admitted.returncode:
            raise AssertionError(admitted)
    return result.stdout


def refused(compiler, source):
    result = command([compiler], input=source.encode())
    return (
        result.returncode == 1
        and not result.stdout
        and result.stderr.startswith(b"lub1: invalid or unsupported source at byte ")
    )


def outcome_rows():
    text = SPEC.read_text()
    start = text.index("## Reference outcomes")
    section = text[start:text.index("### Floating-point outcomes", start)]
    rows = []
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not cells[0].startswith("`") or not cells[1].startswith("`"):
            continue
        source, ty, outcome = cells[0].strip("`"), cells[1].strip("`"), cells[2]
        rows.append((source, ty, outcome))
    return rows


def check_outcomes(compiler, work):
    rows = outcome_rows()
    if len(rows) < 100:
        raise AssertionError(f"only {len(rows)} outcome rows found in {SPEC}")
    image = work / "row"
    traps = 0
    for source, ty, outcome in rows:
        if outcome.startswith("trap ("):
            kind = outcome[len("trap ("):-1]
            body = f"local v: {ty} = {source}\nreturn 0\nend\n"
            program = PREFIX + MIN32 + body
            build(compiler, program, image)
            run = command([image])
            match = TRAP.fullmatch(run.stderr)
            if run.returncode != 134 or run.stdout or not match:
                raise AssertionError((source, run))
            label = match.group(1).decode()
            wanted = {"overflow": f"{ty} overflow"}.get(kind, kind)
            if label != wanted:
                raise AssertionError((source, label, wanted))
            start = len((PREFIX + MIN32 + f"local v: {ty} = ").encode())
            if not start <= int(match.group(3)) < start + len(source.encode()):
                raise AssertionError((source, "trap site outside the expression", match.group(3)))
            untaken = PREFIX + MIN32 + f"if false then local v: {ty} = {source} end\nreturn 5\nend\n"
            build(compiler, untaken, image)
            run = command([image])
            if (run.returncode, run.stdout, run.stderr) != (5, b"", b""):
                raise AssertionError((source, "untaken", run))
            traps += 1
        else:
            value = outcome.strip("`")
            program = PREFIX + MIN32 + (
                f"local v: {ty} = {source}\nif v == {value} then return 0 end\nreturn 1\nend\n"
            )
            build(compiler, program, image)
            run = command([image])
            if (run.returncode, run.stdout, run.stderr) != (0, b"", b""):
                raise AssertionError((source, value, run))
    print(f"L8: {len(rows)} hand-worked outcome rows from systems-types.md "
          f"({len(rows) - traps} values, {traps} traps also untaken)")


RECORD = "--!lub\nstruct Pair\n  a: i64\n  b: i32\nend\n@packed struct Tight\n  t: u8\n  w: u32\nend\n"
REFUSALS = [
    ("pointer arithmetic", "local x: i64 = 1\nlocal p: *i64 = &x\nlocal q = p + 1\nreturn 0"),
    ("pointer indexing", "local x: i64 = 1\nlocal p: *i64 = &x\nreturn i32(p[0])"),
    ("field through ?*T", "local p: ?*Pair = nil\nreturn p.b"),
    ("deref of ?*T", "local p: ?*Pair = nil\nlocal r: Pair = p.*\nreturn 0"),
    ("nil to *T", "local p: *i64 = nil\nreturn 0"),
    ("nil without context", "local p = nil\nreturn 0"),
    ("mixed widths", "local x = u8(1) + u16(1)\nreturn 0"),
    ("mixed signedness", "local x = i16(1) + u16(1)\nreturn 0"),
    ("address of packed field", "local t: Tight = Tight{t = 1, w = 2}\nlocal p = &t.w\nreturn 0"),
    ("write through *const", "local x: i64 = 1\nlocal p: *const i64 = &x\np.* = 2\nreturn 0"),
    ("field write through *const",
     "local r: Pair = zero(Pair)\nlocal p: *const Pair = &r\np.a = 2\nreturn 0"),
    ("write through []const", "local a: [2]i64 = {1, 2}\nlocal v: []const i64 = a:view()\nv[0] = 3\nreturn 0"),
    ("[]const T to []T", "local a: [2]i64 = {1, 2}\nlocal v: []const i64 = a:view()\nlocal w: []i64 = v\nreturn 0"),
    ("*const T to *T", "local x: i64 = 1\nlocal p: *const i64 = &x\nlocal q: *i64 = p\nreturn 0"),
    ("?*T to *T", "local p: ?*i64 = nil\nlocal q: *i64 = p\nreturn 0"),
    ("pointee mismatch", "local x: i64 = 1\nlocal p: *i32 = &x\nreturn 0"),
    ("compare different pointees", "local x: i64 = 1\nlocal y: i32 = 1\nif &x == &y then return 1 end\nreturn 0"),
    ("pointer ordering", "local x: i64 = 1\nlocal p = &x\nif p < p then return 1 end\nreturn 0"),
    ("pointer to integer", "local x: i64 = 1\nlocal p = &x\nreturn i32(p)"),
    ("pointer modular cast", "local x: i64 = 1\nlocal p = &x\nlocal n = p as u64\nreturn 0"),
    ("bool arithmetic", "local b = true + false\nreturn 0"),
    ("bool index", "local a: [2]i64 = {1, 2}\nreturn i32(a[true])"),
    ("array literal too short", "local a: [3]i64 = {1, 2}\nreturn 0"),
    ("array literal too long", "local a: [1]i64 = {1, 2}\nreturn 0"),
    ("array literal without type", "local a = {1, 2}\nreturn 0"),
    ("view() on a view", "local a: [2]i64 = {1, 2}\nlocal v = a:view()\nlocal w = v:view()\nreturn 0"),
    ("literal out of u16", "local x: u16 = 65536\nreturn 0"),
    ("negative u32 literal", "local x: u32 = -1\nreturn 0"),
    ("i16 literal out of range", "local x: i16 = -32769\nreturn 0"),
    ("call through ?fn", "local f: ?fn(i64): i64 = nil\nreturn i32(f(1))"),
    ("fn type mismatch", "local f: fn(i64, i64): i64 = id\nreturn 0"),
    ("address of call result", "local p = &id(1)\nreturn 0"),
    ("address of function", "local p = &id\nreturn 0"),
    ("unchecked narrowing by ==", "local p: ?*Pair = nil\nif p == nil then return 0 end\nreturn i32(p.b)"),
    ("narrowing does not leave the branch",
     "local r: Pair = zero(Pair)\nlocal p: ?*Pair = &r\nif p ~= nil then p.b = 1 end\nreturn p.b"),
    ("no narrowing of a local whose address is taken",
     "local r: Pair = zero(Pair)\nlocal p: ?*Pair = &r\nlocal pp = &p\n"
     "if p ~= nil then\npp.* = nil\nreturn p.b\nend\nreturn 0"),
    ("nil into a narrowed local",
     "local r: Pair = zero(Pair)\nlocal p: ?*Pair = &r\nif p ~= nil then p = nil end\nreturn 0"),
]
REFUSED_DECLS = [
    ("assign parameter", "systems function f(n: i64): i64\nn = 2\nreturn n\nend\n"),
    ("assign parameter field", "systems function f(r: Pair): i64\nr.a = 2\nreturn r.a\nend\n"),
    ("address of a parameter is *const", "systems function f(n: i64): i64\nlocal p: *i64 = &n\nreturn n\nend\n"),
    ("zero of a record with *T", "struct Link\n  to: *Pair\nend\nsystems function f(): i64\n"
     "local l: Link = zero(Link)\nreturn 0\nend\n"),
    ("..zero leaves a *T field", "struct Link\n  to: *Pair\n  n: i64\nend\nsystems function f(): i64\n"
     "local l: Link = Link{n = 1, ..zero}\nreturn 0\nend\n"),
    ("record holding an array of itself", "struct Loop\n  inner: [2]Loop\nend\n"),
    ("struct with fn field has no zero", "struct Op\n  run: fn(i64): i64\nend\nsystems function f(): i64\n"
     "local o: Op = zero(Op)\nreturn 0\nend\n"),
]


def check_refusals(compiler):
    helper = "systems function id(n: i64): i64 return n end\n"
    for name, body in REFUSALS:
        source = RECORD + helper + "systems function main(): i32\n" + body + "\nend\n"
        if not refused(compiler, source):
            raise AssertionError((name, source))
    main = "systems function main(): i32 return 0 end\n"
    for name, decls in REFUSED_DECLS:
        source = RECORD + decls + main
        if not refused(compiler, source):
            raise AssertionError((name, source))
    accepted = RECORD + helper + "systems function main(): i32\n" + (
        "local r: Pair = zero(Pair)\nlocal p: ?*Pair = &r\n"
        "if p ~= nil then p.b = 7 end\n"
        "if p ~= nil then\nlocal q: *i32 = &p.b\nq.* = q.* + 0\nend\n"
        "local f: ?fn(i64): i64 = id\n"
        "if f ~= nil then return i32(f(i64(r.b))) - 7 end\nreturn 1\nend\n"
    )
    result = command([compiler], input=accepted.encode())
    if result.returncode or result.stderr:
        raise AssertionError(("narrowed control", result))
    print(f"L8: {len(REFUSALS) + len(REFUSED_DECLS)} unsafe or ill-typed forms refused; "
          "narrowed control program accepted")


RUNTIME = [
    ("array index", "local a: [3]Pair = {..zero}\nlocal i: i64 = 3\nreturn a[i].b", "index out of bounds", "[i]"),
    ("negative index", "local a: [3]u16 = {1, 2, 3}\nlocal i: i8 = -1\nreturn i32(a[i])", "index out of bounds", "[i]"),
    ("view index", "local a: [3]u32 = {1, 2, 3}\nlocal v = a:sub(1, 3)\nreturn i32(v[2])",
     "index out of bounds", "[2]"),
    ("view sub", "local a: [3]u32 = {1, 2, 3}\nlocal v = a:sub(2, 4)\nreturn 0", "index out of bounds", "sub("),
    ("reversed sub", "local a: [3]u32 = {1, 2, 3}\nlocal v = a:view():sub(2, 1)\nreturn 0",
     "index out of bounds", "sub(2"),
    ("must on nil", "local p: ?*Pair = nil\nreturn must(p).b", "nil", "must"),
    ("must on nil fn", "local f: ?fn(i64): i64 = nil\nreturn i32(must(f)(1))", "nil", "must"),
]


def check_runtime(compiler, work):
    image = work / "trap"
    for name, body, label, needle in RUNTIME:
        source = RECORD + "systems function main(): i32\n" + body + "\nend\n"
        build(compiler, source, image)
        run = command([image])
        where = len(source[:source.index(needle, source.index("systems function main"))].encode())
        match = TRAP.fullmatch(run.stderr)
        if run.returncode != 134 or not match or match.group(1).decode() != label:
            raise AssertionError((name, run))
        if int(match.group(3)) != where:
            raise AssertionError((name, "trap site", match.group(3), where))
    print(f"L8: {len(RUNTIME)} bounds and nil traps report the exact source byte")


def check_program(compiler, admission, eidolon, work):
    source = (HERE / "hash_table.lub").read_bytes()
    first, second = work / "first", work / "second"
    first.mkdir()
    second.mkdir()
    one = build(compiler, source, first / "hash", admission)
    two = build(compiler, source, second / "hash", admission)
    if one != two or os.fsencode(str(work)) in one:
        raise AssertionError("hash-table builds differ or leaked a path")
    run = command([first / "hash"])
    if (run.returncode, run.stdout, run.stderr) != (0, b"hash table ok\n", b""):
        raise AssertionError(run)
    print("L8: hash table of u64-keyed records through pointers and a function-value table ran")
    forms = build(compiler, (HERE / "forms.lub").read_bytes(), first / "forms", admission)
    run = command([first / "forms"])
    if (run.returncode, run.stdout, run.stderr) != (0, b"", b""):
        raise AssertionError(("forms", run))
    print("L8: nested arrays, typed statics, pointer chains, record views and stack-argument "
          "function values ran")
    if eidolon:
        one = build(eidolon, source, first / "hash-eidolon", admission)
        two = build(eidolon, source, second / "hash-eidolon", admission)
        if one != two:
            raise AssertionError("Eidolon hash-table builds differ")
        build(eidolon, (HERE / "forms.lub").read_bytes(), first / "forms-eidolon", admission)
        print("L8: Eidolon target build of the hash table admitted and reproducible")


def check_abi(compiler, admission, work):
    image = work / "abi"
    build(compiler, (HERE / "abi.lub").read_bytes(), image, admission)
    for cc in ("gcc", "clang"):
        host = work / f"abi-{cc}"
        made = command([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", host, HERE / "abi.c"])
        if made.returncode:
            raise AssertionError((cc, made))
        run = command([host, image])
        if (run.returncode, run.stdout, run.stderr) != (0, b"L8 ABI: independent C caller passed\n", b""):
            raise AssertionError((cc, run))
        print(f"L8 ABI: optimized {cc} caller passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("admission", type=Path)
    parser.add_argument("--eidolon-compiler", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    admission = args.admission.resolve(strict=True)
    eidolon = args.eidolon_compiler.resolve(strict=True) if args.eidolon_compiler else None
    with tempfile.TemporaryDirectory() as raw:
        work = Path(raw)
        check_program(compiler, admission, eidolon, work)
        check_abi(compiler, admission, work)
        check_outcomes(compiler, work)
        check_refusals(compiler)
        check_runtime(compiler, work)


if __name__ == "__main__":
    main()
