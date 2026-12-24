import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from check_eidolon_s3 import check_image
from differential_lub1 import shape
from native import MIN32, TRAPS, VALUES


HERE = Path(__file__).resolve().parent
PREFIX = b"--!lub\nsystems function main(): i32\n"
BASE = b"--!lub\nstruct Pair\n  a: i32\n  b: i64\nend\n"
ERRORS = b"--!lub\nerror E\n  Bad\nend\nerror F\n  Wrong\nend\n"


def command(args, **options):
    return subprocess.run(
        args, check=False, capture_output=True, timeout=30, **options
    )


def success(result):
    if result.returncode:
        raise AssertionError(result)
    return result.stdout


def compile_source(compiler, source, cwd):
    return command([compiler], input=source, cwd=cwd, env={**os.environ, "TMPDIR": str(cwd)})


def admitted(compiler, admit, source, output):
    result = compile_source(compiler, source, output.parent)
    binary = success(result)
    if result.stderr or shape(binary):
        raise AssertionError("M1 fixture is not a fitting deterministic ELF")
    header = b"--!lub\n"
    if not source.startswith(header):
        raise AssertionError("M1 fixture lacks its systems-tier header")
    # Keep line tables and trap offsets the same in these two builds.
    plain = compile_source(compiler, header + b"-- dump\n" + source[len(header):], output.parent)
    strict = compile_source(compiler, header + b"--!dump\n" + source[len(header):], output.parent)
    if plain.stderr or not re.search(rb"^func ", strict.stderr, re.MULTILINE):
        raise AssertionError((plain.stderr, strict.stderr))
    if success(plain) != success(strict):
        raise AssertionError("M1 fixture changes when whole-function IR is required")
    output.write_bytes(binary)
    output.chmod(0o700)
    success(command([admit, output]))
    return binary


def expect_run(output, status=0, stdout=b"", stderr=b""):
    result = command([output])
    if (result.returncode, result.stdout, result.stderr) != (status, stdout, stderr):
        raise AssertionError(result)


def check_cases(args, output):
    good = VALUES + [("-1 as u8", "u8", "255"), ("300 as i8", "i8", "44")]
    traps = TRAPS + [("i8(300)", "i8", "conversion range 'i8'", "i8(300)")]
    for expr, ty, expected in good:
        text = f"local v: {ty} = {expr}\nif v == {expected} then return 0 end return 1\nend"
        admitted(args.compiler, args.admission, PREFIX + MIN32.encode() + text.encode(), output)
        expect_run(output)
    for expr, ty, check, needle in traps:
        text = PREFIX + MIN32.encode() + f"local v: {ty} = {expr}\nreturn 0 end".encode()
        at = text.index(needle.encode(), text.index(b"local v:"))
        admitted(args.compiler, args.admission, text, output)
        expect_run(output, 134, stderr=f"lub1: {check} at byte {at}\n".encode())
        behind = f"if false then local v: {ty} = {expr} end return 5 end".encode()
        admitted(args.compiler, args.admission, PREFIX + MIN32.encode() + behind, output)
        expect_run(output, 5)
    copy = BASE + b"""struct Nested
  item: Pair
  top: i32
end
systems function main(): i32
  local base = Nested{item=Pair{a=3,b=5},..zero}
  local copy = base
  copy.item.a = 9
  if base.item.a ~= 3 or copy.item.a ~= 9 or copy.top ~= 0 then return 1 end
  local empty = zero(Nested)
  if empty.item.b ~= 0 then return 2 end
  return 0
end
"""
    admitted(args.compiler, args.admission, copy, output)
    expect_run(output)
    recur = PREFIX + b"return i32(descend(0)) end\n" + (
        b"systems function descend(n: i64): i64 return descend(n+1) end"
    )
    admitted(args.compiler, args.admission, recur, output)
    where = recur.index(b"systems function descend")
    expect_run(output, 134, stderr=f"lub1: stack exhausted at byte {where}\n".encode())
    print(f"M1: {len(good)} numeric successes, {len(traps)} checked traps and untaken branches, "
          "nested copy and initialized stack guard")


def check_refusals(args, directory):
    main = b"systems function main(): i32 return 0 end"
    cases = (
        BASE + b'static_assert(size(Pair) == 12, "invalid layout")\n' + main,
        b"--!lub\nstruct Loop\n  field: Loop\nend\n" + main,
        BASE + b"systems function main(): i32 local x=Pair{a=1} return 0 end",
        BASE + b"systems function main(): i32 local x=Pair{a=1,a=2,..zero} return 0 end",
        ERRORS + b"systems function make(): !E(i64) return error(F.Wrong) end\n" + main,
        ERRORS + b"systems function make(): !E(i64) return 7 end\n"
        b"systems function other(): !F(i64) return try make() end\n" + main,
        ERRORS + b"systems function make(): !E(i64) return 7 end\n"
        b"systems function main(): i32 make() return 0 end",
    )
    for source in cases:
        result = compile_source(args.compiler, source, directory)
        if result.returncode != 1 or result.stdout or not result.stderr.startswith(
            b"lub1: invalid or unsupported source"
        ):
            raise AssertionError((source, result))
    print(f"M1: {len(cases)} invalid layouts, initializers or error flows refused")


def frame_entries(fixture):
    """Return (offset, size) of each .debug_frame entry, size including its length word."""
    data = fixture.read_bytes()
    shoff, = struct.unpack_from("<Q", data, 40)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 58)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shentsize) for i in range(shnum)]
    names = sections[shstrndx][4]
    for name, _, _, _, offset, size, *_ in sections:
        if data[names + name:data.index(b"\0", names + name)] == b".debug_frame":
            entries, at = [], 0
            while at < size:
                length, = struct.unpack_from("<I", data, offset + at)
                entries.append((at, 4 + length))
                at += 4 + length
            if at != size:
                raise AssertionError((at, size))
            return entries
    raise AssertionError("no .debug_frame section")


def check_debug(args, fixture, source):
    # DWARF 4 section 6.4.1: each CIE and FDE is a whole number of
    # address-size (8-byte) units, including its length field.
    for at, size in frame_entries(fixture):
        if size % 8:
            raise AssertionError(f".debug_frame entry at {at} is {size} bytes")
    dump = success(
        command(["readelf", "-W", "--debug-dump=info,decodedline,frames", fixture])
    )
    for value in (b"DW_TAG_compile_unit", b"DW_TAG_subprogram", b"make_reading",
                  b"input.lub", b"DW_CFA_def_cfa_register: r6 (rbp)", b"FDE cie="):
        if value not in dump:
            raise AssertionError((value, dump))
    stmt = source.splitlines().index(b"  local value = Reading{tag = 6, count = count, total = total}") + 1
    if not re.search(rb"input\.lub\s+" + str(stmt).encode() + rb"\s+0x[0-9a-f]+", dump):
        raise AssertionError("decoded line table has no make_reading statement row")
    if args.gdb:
        log = success(command(
            [
                args.gdb, "-nx", "-q", "--batch",
                "-ex", "set debuginfod enabled off",
                "-ex", "set disable-randomization off",
                "-ex", f"break input.lub:{stmt}",
                "-ex", "run",
                "-ex", "info line",
                "-ex", "backtrace 2",
                fixture,
            ], cwd=fixture.parent
        ))
        for pattern in (
            rb"Breakpoint .*make_reading",
            rb'Line [0-9]+ of "[^"]*input\.lub"',
            rb"#0\s+.*make_reading",
            rb"#1\s+.*main",
        ):
            if not re.search(pattern, log):
                raise AssertionError((pattern, log))
        print("M1: live GDB break on source, line lookup and two-frame backtrace passed")
    else:
        print("M1: DWARF line/CFI tables decoded; live GDB was not requested")


def check_platform_limit(args, directory):
    source = PREFIX + b"local v: i32 = 0\n" + b"v=v+1\n" * 46000 + b"return v end"
    binary = success(compile_source(args.compiler, source, directory))
    if not shape(binary) or len(binary) <= 4 * 1024 * 1024:
        raise AssertionError("M1 boundary fixture must exceed the stored-file limit")
    shoff = struct.unpack_from("<Q", binary, 40)[0]
    text_off = struct.unpack_from("<Q", binary, shoff + 64 + 24)[0]
    first_debug = struct.unpack_from("<Q", binary, shoff + 128 + 24)[0]
    new_text_off = (first_debug + 4095) & -4096
    if len(binary) - (text_off - new_text_off) > 4 * 1024 * 1024:
        raise AssertionError("boundary fixture already exceeds the cap without debug metadata")
    refused = compile_source(args.eidolon_compiler, source, directory)
    if refused.returncode != 1 or refused.stdout or not refused.stderr.startswith(
        b"lub1: platform limit exceeded at byte "
    ):
        raise AssertionError(refused)
    invalid = compile_source(args.eidolon_compiler, source.replace(b"return v", b"return void"), directory)
    if invalid.returncode != 1 or invalid.stdout or not invalid.stderr.startswith(
        b"lub1: invalid or unsupported source"
    ):
        raise AssertionError(invalid)
    print("M1: pinned stored file limit accounts for debug metadata and refuses before output")


def main():
    parser = argparse.ArgumentParser(description="Check the actual generated native M1 program")
    parser.add_argument("compiler", type=Path)
    parser.add_argument("admission", type=Path)
    parser.add_argument("--gdb")
    parser.add_argument("--eidolon-compiler", type=Path)
    args = parser.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    args.admission = args.admission.resolve(strict=True)
    source = (HERE / "m1_smoke.lub").read_bytes()
    if args.eidolon_compiler:
        args.eidolon_compiler = args.eidolon_compiler.resolve(strict=True)
    with tempfile.TemporaryDirectory() as work:
        first = Path(work) / "first"
        second = Path(work) / "second"
        first.mkdir()
        second.mkdir()
        fixture = first / "m1"
        binary = admitted(args.compiler, args.admission, source, fixture)
        repeated = admitted(args.compiler, args.admission, source, second / "m1")
        if repeated != binary or os.fsencode(work) in binary:
            raise AssertionError("builds differ by host location or leaked a path")
        (first / "input.lub").write_bytes(source)
        expect_run(fixture, stdout=b"m1 ok\n")
        for cc in ("gcc", "clang"):
            host = first / f"m1-abi-{cc}"
            success(command(
                [cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 "-o", host, HERE / "m1_abi.c"]
            ))
            run = command([host, fixture])
            if (run.returncode, run.stdout, run.stderr) != (
                0, b"M1 ABI: independent C caller passed\n", b""
            ):
                raise AssertionError((cc, run))
            print(f"M1 ABI: optimized {cc} caller passed")
        check_debug(args, fixture, source)
        check_cases(args, second / "case")
        check_refusals(args, second)
        if args.eidolon_compiler:
            target1 = admitted(args.eidolon_compiler, args.admission, source, first / "eidolon.elf")
            target2 = admitted(args.eidolon_compiler, args.admission, source, second / "eidolon.elf")
            if target1 != target2 or os.fsencode(work) in target1:
                raise AssertionError("Eidolon builds differ by host location or leaked a path")
            check_image("objdump", args.admission, (first, second), target1)
            print("M1: pinned Eidolon admission and text-section disassembly passed")
            check_platform_limit(args, second)
    print("M1: fixture outputs and debug metadata reproducible across two build directories")


if __name__ == "__main__":
    main()
