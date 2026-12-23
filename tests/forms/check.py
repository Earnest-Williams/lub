"""lub1 forms: static literals, literal typing, catch, error values and defer.

Runs the three programs in this directory with the Linux compiler (and,
when given, the Eidolon-target compiler and the ELF admission tool),
checks that both builds are byte-identical, checks the overflow trap
site of a literal on the left, and checks that every refused form is
refused with no output.
"""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROGRAMS = (
    "statics.lub",
    "literals.lub",
    "catch.lub",
    "catch_payloads.lub",
    "records.lub",
    "error_values.lub",
    "defer.lub",
)
REFUSAL = b"lub1: invalid or unsupported source at byte "
TRAP = re.compile(rb"lub1: (\S+ overflow) '(.)' at byte (\d+)\n")

ERRORS = (
    "--!lub\n"
    "error ParseError Empty BadDigit end\n"
    "error IoError Closed end\n"
    "error Other Nope end\n"
    "systems function parse(s: []const u8): !ParseError(i64)\n"
    "    if #s == 0 then return error(ParseError.Empty) end\n"
    "    return 1\n"
    "end\n"
    "systems function check(k: i64): !IoError\n"
    "    if k == 3 then return error(IoError.Closed) end\n"
    "    return\n"
    "end\n"
    "systems function plain(): i64 return 1 end\n"
)

STATIC_REFUSALS: list[tuple[str, str]] = [
    ("too few elements", "systems static t: [3]i32 = {1, 2}"),
    ("too many elements", "systems static t: [2]i32 = {1, 2, 3}"),
    ("element out of range", "systems static t: [2]u8 = {1, 256}"),
    ("negative unsigned element", "systems static t: [2]u32 = {1, -1}"),
    ("i32 element out of range", "systems static t: [2]i32 = {0, 2147483648}"),
    ("trailing comma", "systems static t: [2]i32 = {1, 2,}"),
    ("non-constant element", "systems static t: [2]i32 = {1, k}"),
    ("bool in an integer array", "systems static t: [2]i32 = {true, 1}"),
    ("integer in a bool array", "systems static t: [2]bool = {true, 1}"),
    ("missing brace", "systems static t: [2]i32 = {1, 2"),
    ("mixed zero tail", "systems static t: [3]i32 = {1, ..zero}"),
]

LITERAL_REFUSALS: list[tuple[str, str]] = [
    ("left literal out of the right type", "local y: u8 = 1\n    local r = 300 + y"),
    ("negative literal against unsigned", "local x: u64 = 1\n    local r = -1 + x"),
    ("literal against bool", "local b = true\n    local r = 1 + b"),
    ("folded literals are not untyped", "local x: u64 = 1\n    local r = 2 * 3 + x"),
    ("float operator on a literal", "local f: f64 = 1.0\n    local r = 1 & f"),
]

CATCH_REFUSALS: list[tuple[str, str]] = [
    ("catch on a plain value", "local n = plain() catch e n = 3 end"),
    (
        "tag from another set",
        'local n = parse("") catch e if e == Other.Nope then n = 1 end end',
    ),
    (
        "unknown tag",
        'local n = parse("") catch e if e == ParseError.Missing then n = 1 end end',
    ),
    (
        "ordered comparison",
        'local n = parse("") catch e if e < ParseError.Empty then n = 1 end end',
    ),
    ("arithmetic on an error", 'local n = parse("") catch e local k = e + 1 end'),
    (
        "re-raise outside the result set",
        'local n = parse("") catch e return error(e) end',
    ),
    (
        "error name out of scope",
        'local n = parse("") catch e n = 1 end\n    if e == ParseError.Empty then return 1 end',
    ),
    (
        "error name shadows a local",
        'local e: i64 = 0\n    local n = parse("") catch e n = 1 end',
    ),
    ("local form needs a payload", "local n = check(3) catch e end"),
    ("declared type differs from the payload", 'local n: i32 = parse("") catch e end'),
    ("block needs end", 'local n = parse("") catch e n = 1'),
    ("uncaught union statement", "check(3)"),
    ("catch is reserved", "local catch: i64 = 1"),
    ("error value as an integer", 'local n = parse("") catch e local k: i64 = e end'),
]


RECORDS = (
    "--!lub\n"
    "error Late Soon end\n"
    "error Other X end\n"
    "struct Point\n    x: i32\n    y: i32\nend\n"
    "struct Link\n    to: *Point\nend\n"
    "struct Stamp\n    at: i64\n    why: error(Late)\nend\n"
    "struct Real\n    r: f64\nend\n"
)

RECORD_REFUSALS: list[tuple[str, str]] = [
    ("missing field", "systems static p: Point = Point{x = 1}"),
    ("repeated field", "systems static p: Point = Point{x = 1, x = 2, y = 3}"),
    ("unknown field", "systems static p: Point = Point{x = 1, z = 2}"),
    ("wrong record name", "systems static p: Point = Link{to = nil}"),
    ("bare braces for a record", "systems static p: Point = {..zero}"),
    ("field out of range", "systems static p: Point = Point{x = 2147483648, y = 0}"),
    ("non-null pointer field", "systems static l: Link = Link{to = nil}"),
    ("zero leaves a pointer", "systems static l: Link = Link{..zero}"),
    ("zero leaves an error", "systems static s: Stamp = Stamp{at = 1, ..zero}"),
    ("float field", "systems static r: Real = Real{r = 1.0}"),
    ("short record array", "systems static ps: [2]Point = {Point{x = 1, y = 2}}"),
    ("tag outside the set", "systems static s: Stamp = Stamp{at = 1, why = Other.X}"),
    ("trailing comma in a record", "systems static p: Point = Point{x = 1, y = 2,}"),
    ("view static", 'systems static v: []const u8 = "abc"'),
]

ERROR_VALUE_REFUSALS: list[tuple[str, str]] = [
    (
        "narrowing to fewer sets",
        "local w: error(ParseError, IoError) = IoError.Closed\n"
        "    local n: error(ParseError) = w",
    ),
    ("repeated set", "local w: error(ParseError, ParseError) = ParseError.Empty"),
    ("unknown set", "local w: error(Nope) = ParseError.Empty"),
    ("empty set list", "local w: error() = ParseError.Empty"),
    ("zero of an error value", "local w = zero(error(ParseError))"),
    ("zeroed error array", "local w: [2]error(ParseError) = {..zero}"),
    ("tag outside a typed value", "local w: error(ParseError) = IoError.Closed"),
    ("integer into an error value", "local w: error(ParseError) = 1"),
]

DEFER_REFUSALS: list[tuple[str, str]] = [
    ("return in a defer", "defer return 0"),
    ("break in a defer", "while true do\n        defer break\n    end"),
    ("local in a defer", "defer local k = 1"),
    ("defer in a defer", "defer defer plain()"),
    ("empty defer", "defer"),
    ("errdefer without an error result", "errdefer plain()"),
    ("try in a defer", 'defer try parse("")'),
    ("uncaught union in a defer", "defer check(3)"),
    ("return inside a deferred block", "defer if true then return 0 end"),
]


def command(
    args: list[str | Path], data: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        args, input=data, capture_output=True, timeout=30, check=False
    )


def build(compiler: Path, source: bytes, image: Path, admission: Path | None) -> bytes:
    made = command([compiler], source)
    if made.returncode or made.stderr or not made.stdout.startswith(b"\x7fELF"):
        raise AssertionError((image.name, made.returncode, made.stderr[-300:]))
    image.write_bytes(made.stdout)
    image.chmod(0o700)
    if admission is not None:
        admitted = command([admission, image])
        if admitted.returncode:
            raise AssertionError((image.name, "admission", admitted.stderr[-300:]))
    return made.stdout


def refused(compiler: Path, source: str) -> bool:
    made = command([compiler], source.encode())
    return made.returncode == 1 and not made.stdout and made.stderr.startswith(REFUSAL)


def check_programs(
    compiler: Path, admission: Path | None, eidolon: Path | None, work: Path
) -> None:
    for name in PROGRAMS:
        source = (HERE / name).read_bytes()
        image = work / name.removesuffix(".lub")
        first = build(compiler, source, image, admission)
        again = build(compiler, source, work / "again", None)
        if first != again:
            raise AssertionError((name, "builds differ"))
        ran = command([image])
        if (ran.returncode, ran.stdout, ran.stderr) != (0, b"", b""):
            raise AssertionError((name, ran.returncode, ran.stderr[-300:]))
        if eidolon is not None:
            build(eidolon, source, work / "eidolon", admission)
    print(f"forms: {len(PROGRAMS)} programs ran and rebuilt byte-identically")


def check_trap(compiler: Path, work: Path) -> None:
    body = "    local y: u8 = 100\n    local r = 200 + y\n    return i32(r)\nend\n"
    source = "--!lub\nsystems function main(): i32\n" + body
    image = work / "trap"
    build(compiler, source.encode(), image, None)
    ran = command([image])
    match = TRAP.fullmatch(ran.stderr)
    where = len(source[: source.index("+ y")].encode())
    if ran.returncode != 134 or not match:
        raise AssertionError(("trap", ran.returncode, ran.stderr))
    if match.group(1) != b"u8 overflow" or int(match.group(3)) != where:
        raise AssertionError(("trap site", match.groups(), where))
    print("forms: a literal on the left traps as u8 at the operator's byte")


def check_refusals(compiler: Path) -> None:
    main = "systems function main(): i32 return 0 end\n"
    for name, decl in STATIC_REFUSALS:
        if not refused(compiler, "--!lub\n" + decl + "\n" + main):
            raise AssertionError(("static", name))
    for name, body in LITERAL_REFUSALS:
        source = (
            "--!lub\nsystems function main(): i32\n    "
            + body
            + "\n    return 0\nend\n"
        )
        if not refused(compiler, source):
            raise AssertionError(("literal", name))
    for name, body in CATCH_REFUSALS:
        source = (
            ERRORS
            + "systems function main(): i32\n    "
            + body
            + "\n    return 0\nend\n"
        )
        if not refused(compiler, source):
            raise AssertionError(("catch", name))
    for name, decl in RECORD_REFUSALS:
        if not refused(compiler, RECORDS + decl + "\n" + main):
            raise AssertionError(("record", name))
    for name, body in ERROR_VALUE_REFUSALS + DEFER_REFUSALS:
        source = (
            ERRORS
            + "systems function main(): i32\n    "
            + body
            + "\n    return 0\nend\n"
        )
        if not refused(compiler, source):
            raise AssertionError(("error value or defer", name))
    total = sum(
        len(group)
        for group in (
            STATIC_REFUSALS,
            LITERAL_REFUSALS,
            CATCH_REFUSALS,
            RECORD_REFUSALS,
            ERROR_VALUE_REFUSALS,
            DEFER_REFUSALS,
        )
    )
    print(
        f"forms: {total} ill-formed statics, literals, catch, error values and defers refused"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("admission", type=Path, nargs="?")
    parser.add_argument("--eidolon-compiler", type=Path)
    args = parser.parse_args()
    compiler: Path = args.compiler.resolve(strict=True)
    admission: Path | None = (
        args.admission.resolve(strict=True) if args.admission is not None else None
    )
    eidolon: Path | None = (
        args.eidolon_compiler.resolve(strict=True)
        if args.eidolon_compiler is not None
        else None
    )
    with tempfile.TemporaryDirectory() as raw:
        work = Path(raw)
        check_programs(compiler, admission, eidolon, work)
        check_trap(compiler, work)
        check_refusals(compiler)


if __name__ == "__main__":
    main()
