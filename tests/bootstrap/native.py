"""Build the seed compiler and check what it emits on Linux x86-64.

Checks that the model-based differential test cannot: reproducible builds,
the ELF contract (the static data segment included), the hand-checked
reference outcomes of docs/spec/systems-types.md, trap reporting through a
broken pipe, system calls on real pipes, the compiler's I/O failures, and
(with gdb) stack alignment at every call.
"""

from __future__ import annotations

import os
import resource
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "bootstrap/x86_64/lub0.s"
PREFIX = "systems function main(): i32\n"
MIN32 = "local min32: i32 = -i32(2147483647) - i32(1)\n"
ENTRY = 0x4000B0
DATA = 0x10000000
PROLOGUE = bytes.fromhex("554889e54881ec")


def build(directory: Path) -> Path:
    obj, seed = directory / "seed.o", directory / "lub0"
    subprocess.run(["as", "--64", "-o", str(obj), str(SOURCE)], check=True)
    subprocess.run(["ld", "-o", str(seed), str(obj)], check=True)
    return seed


def compile_source(seed: Path, source: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [str(seed)], input=source.encode(), capture_output=True, timeout=10
    )


def check_elf(image: bytes) -> None:
    assert image[:8] == b"\x7fELF\x02\x01\x01\x00", image[:8]
    e_type, machine, _, entry, phoff, shoff = struct.unpack_from("<HHIQQQ", image, 16)
    assert (e_type, machine, entry, phoff, shoff) == (2, 62, ENTRY, 64, 0)
    phnum, shnum = (
        struct.unpack_from("<H", image, 56)[0],
        struct.unpack_from("<H", image, 60)[0],
    )
    assert (phnum, shnum) == (2, 0)
    p_type, flags, offset, vaddr, _, filesz, memsz = struct.unpack_from(
        "<IIQQQQQ", image, 64
    )
    assert (p_type, flags, offset, vaddr) == (1, 5, 0, 0x400000)
    assert filesz == memsz == len(image)
    p_type, flags, offset, vaddr, _, filesz, memsz = struct.unpack_from(
        "<IIQQQQQ", image, 120
    )
    assert (flags, offset, vaddr, filesz) == (6, 0, DATA, 0)
    # The statics segment is loaded only when a program declares any.
    assert (p_type == 1) == (memsz > 0) and p_type in (0, 1), (p_type, memsz)


class Runner:
    def __init__(self, seed: Path, work: Path) -> None:
        self.seed, self.work = seed, work
        self.program = work / "program"

    def build(self, source: str) -> bytes:
        result = compile_source(self.seed, source)
        assert result.returncode == 0, (source, result.stderr)
        check_elf(result.stdout)
        self.program.write_bytes(result.stdout)
        self.program.chmod(0o700)
        return result.stdout

    def run(self, source: str, status: int, stderr: bytes = b"") -> bytes:
        image = self.build(source)
        result = subprocess.run([str(self.program)], capture_output=True, timeout=10)
        assert (result.returncode, result.stderr) == (status, stderr), (
            source,
            result.returncode,
            result.stderr,
        )
        assert not result.stdout
        return image

    def main(self, body: str, status: int, stderr: bytes = b"") -> bytes:
        return self.run(PREFIX + body + "\nend\n", status, stderr)

    def trap(self, body: str, check: str, needle: str) -> None:
        source = PREFIX + MIN32 + body + "\nend\n"
        offset = len(source[: source.index(needle, len(PREFIX + MIN32))].encode())
        message = f"lub0: {check} at byte {offset}\n".encode()
        self.run(source, 134, message)


# docs/spec/systems-types.md, "Reference outcomes": the rows the subset can
# express, with the results written there by hand. `i8` and `as` are
# outside S3.
VALUES = [
    ("i32(2147483647) +% i32(1)", "i32", "-2147483648"),
    ("min32 % i32(-1)", "i32", "0"),
    ("i32(-7) // i32(3)", "i32", "-3"),
    ("i32(-7) % i32(3)", "i32", "2"),
    ("i32(-7) // i32(-3)", "i32", "2"),
    ("i32(-7) % i32(-3)", "i32", "-1"),
    ("quot(i32(-7), i32(3))", "i32", "-2"),
    ("rem(i32(-7), i32(3))", "i32", "-1"),
    ("i32(300)", "i32", "300"),
    ("2147483647 + 1", "i64", "2147483648"),
]
TRAPS = [
    ("i32(2147483647) + i32(1)", "i32", "i32 overflow '+'", "+"),
    ("-min32", "i32", "i32 overflow '-'", "-min32"),
    ("min32 // i32(-1)", "i32", "i32 overflow '//'", "//"),
    ("quot(min32, i32(-1))", "i32", "i32 overflow 'quot'", "quot"),
    ("rem(min32, i32(-1))", "i32", "i32 overflow 'rem'", "rem"),
    ("i32(1) // i32(0)", "i32", "zero divisor '//'", "//"),
    ("i32(1) % i32(0)", "i32", "zero divisor '%'", "%"),
    ("quot(i32(1), i32(0))", "i32", "zero divisor 'quot'", "quot"),
    ("rem(i32(1), i32(0))", "i32", "zero divisor 'rem'", "rem"),
    ("u8(-1)", "u8", "conversion range 'u8'", "u8(-1)"),
]


def reference_outcomes(r: Runner) -> None:
    for expr, t, expected in VALUES:
        r.main(
            MIN32
            + f"local v: {t} = {expr}\nif v == {expected} then return 0 end return 1",
            0,
        )
    for expr, t, check, needle in TRAPS:
        r.trap(f"local v: {t} = {expr}\nreturn 0", check, needle)
        # Behind a branch not taken, the same expression neither traps nor
        # rejects the build.
        r.main(MIN32 + f"if false then local v: {t} = {expr} end return 5", 5)


def stack(r: Runner) -> None:
    """Exhausting the stack traps, whatever RLIMIT_STACK is; deep but
    bounded recursion does not."""
    source = (
        "systems function main(): i32 return i32(down(0)) end\n"
        "systems function down(n: i64): i64 return down(n + 1) end\n"
    )
    start = source.index("systems function down")
    message = f"lub0: stack exhausted at byte {start}\n".encode()
    r.run(source, 134, message)
    for limit in (128 * 1024, 1024 * 1024):

        def small(limit: int = limit) -> None:
            resource.setrlimit(resource.RLIMIT_STACK, (limit, limit))

        result = subprocess.run(
            [str(r.program)], capture_output=True, timeout=10, preexec_fn=small
        )
        assert (result.returncode, result.stderr) == (134, message), result
    r.run(
        "systems function depth(n: i64): i64 if n == 0 then return 0 end "
        "return 1 + depth(n - 1) end\n"
        "systems function main(): i32 return i32(depth(40000) % 256) end\n",
        40000 % 256,
    )


def data_segment(r: Runner) -> None:
    """Statics live in a zero-filled read-write PT_LOAD at DATA, each
    aligned to its element size; scalar initial values are stored before
    main runs."""
    image = r.run(
        "systems static a: i32 = -7\n"
        "systems static b: [3]i64 = {..zero}\n"
        "systems static c: u8 = 200\n"
        "systems function main(): i32 b[2] = 1 return a + i32(c) + i32(b[2]) end\n",
        194,
    )
    p_type, flags, _, vaddr, _, filesz, memsz = struct.unpack_from(
        "<IIQQQQQ", image, 120
    )
    assert (p_type, flags, vaddr, filesz, memsz) == (1, 6, DATA, 0, 33), memsz
    image = r.main("return 0", 0)
    assert struct.unpack_from("<I", image, 120)[0] == 0


CAT = """systems static buf: [4096]u8 = {..zero}
systems function main(): i32
  while true do
    local n = sys_read(0, buf:view())
    if n < 0 then return 1 end
    if n == 0 then break end
    local done: i64 = 0
    while done < n do
      local w = sys_write(1, buf:sub(done, n))
      if w <= 0 then return 2 end
      done = done + w
    end
  end
  return 0
end
"""


def pipes(r: Runner) -> None:
    """sys_read and sys_write on real pipes, where reads come back short;
    a write to a closed pipe ends the program by SIGPIPE."""
    r.build(CAT)
    data = os.urandom(300_000)
    result = subprocess.run(
        [str(r.program)], input=data, capture_output=True, timeout=10
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, data, b"")
    r.build(PREFIX + 'sys_write(2, "to stderr") return 4\nend\n')
    result = subprocess.run([str(r.program)], capture_output=True, timeout=10)
    assert (result.returncode, result.stdout, result.stderr) == (4, b"", b"to stderr")
    r.build(PREFIX + 'sys_write(1, "x") return 0\nend\n')
    reader, writer = os.pipe()
    os.close(reader)
    closed = subprocess.run([str(r.program)], stdout=writer, timeout=3)
    os.close(writer)
    assert closed.returncode == -13, closed.returncode


# Views take two argument words, so they change the parity of pending
# pushes that decides whether a call needs padding.
VIEW_CALLS = """
systems static a: [16]u8 = {..zero}
systems function leaf(v: []const u8): usize return #v end
systems function mid(x: i64, v: []u8, w: []const u8): i64
  return x + i64(leaf(v)) + i64(leaf(w))
end
systems function two(v: []u8, w: []u8, x: i32): []u8
  return v:sub(0, usize(i64(leaf(w)) // 2))
end
systems function main(): i32
  local s = "abc"
  local x = mid(1, a:view(), s) + (2 + mid(i64(leaf(s)), two(a:view(), a:sub(1, 3), 7), "q"))
  local y = 3 + (4 + i64(leaf(two(a:sub(2, 9), two(a:view(), a:view(), 1), i32(leaf("zz"))))))
  local z = 1 + (2 + (3 + mid(5, two(a:view(), a:view(), i32(mid(5, a:view(), "x"))), s)))
  return i32((x + y + z) % 200)
end
"""


def entry_alignment(r: Runner, source: str, functions: int, hits: int) -> None:
    """Run the program under gdb, stopping at every function entry."""
    image = r.build(source)
    entries = []
    at = image.find(PROLOGUE)
    while at != -1:
        entries.append(0x400000 + at)
        at = image.find(PROLOGUE, at + 1)
    assert len(entries) == functions, entries
    script = r.work / "align.py"
    script.write_text(
        "import gdb\n"
        "bad, hits = [], [0]\n"
        "def stop(event):\n"
        "    rsp = int(gdb.parse_and_eval('$rsp'))\n"
        "    hits[0] += 1\n"
        "    if rsp % 16 != 8:\n"
        "        bad.append(hex(int(gdb.parse_and_eval('$pc'))))\n"
        "gdb.events.stop.connect(stop)\n"
        + "".join(f"gdb.execute('break *{e:#x}')\n" for e in entries)
        + "gdb.execute('run')\n"
        "while gdb.selected_inferior().pid:\n"
        "    gdb.execute('continue')\n"
        "print('ALIGN', hits[0], bad)\n"
    )
    out = subprocess.run(
        ["gdb", "-nx", "-batch", "-x", str(script), str(r.program)],
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout
    line = next(x for x in out.splitlines() if x.startswith("ALIGN"))
    count, bad = line.split(" ", 2)[1:]
    assert int(count) == hits and bad == "[]", line


def alignment(r: Runner) -> None:
    """At every function entry %rsp must be 8 modulo 16 (System V)."""
    if shutil.which("gdb") is None:
        raise SystemExit("gdb is required for the stack alignment check")
    source = """
systems function leaf(a: i64): i64 return a + 1 end
systems function two(a: i64, b: i64): i64 return leaf(a) * leaf(b) end
systems function six(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64): i64
  return a + leaf(b) + (c + (d + two(e, f)))
end
systems function main(): i32
  local x = leaf(1) + (2 + leaf(3)) + (4 * (5 + (6 + leaf(7))))
  local y = six(1, leaf(2), 3 + leaf(4), two(5, 6), (7 + (8 + leaf(9))), 10)
  leaf(x) two(x, (1 + leaf(y)))
  return i32((x + y) % 200)
end
"""
    entry_alignment(r, source, 4, 20)  # every call, counted by hand
    # Both call paths occur: an even and an odd number of pending pushes.
    image = r.program.read_bytes()
    assert bytes.fromhex("4883ec08e8") in image and bytes.fromhex("5fe8") in image
    entry_alignment(r, VIEW_CALLS, 4, 24)  # main 1, x 9, y 6, z 8


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first, second = Path(tmp) / "first", Path(tmp) / "different-directory"
        first.mkdir()
        second.mkdir()
        seed, other = build(first), build(second)
        assert seed.read_bytes() == other.read_bytes()
        r = Runner(seed, first)

        sample = """systems function gcd(a: i64, b: i64): i64
  local x = a local y = b
  while x ~= y do
    if x > y then x = x - y else y = y - x end
  end
  return x
end
systems function main(): i32 return i32(gcd(1071, 462)) end"""
        artifact = r.run(sample, 21)
        again = compile_source(seed, sample).stdout
        elsewhere = compile_source(other, sample).stdout
        assert artifact == again == elsewhere

        # S1 programs keep their meaning and their trap reports.
        r.main("local base: i32 = 8\nreturn (base + 2) * 5 - base", 42)
        r.main("return -2147483648 + 2147483647", 255)
        r.main("return 390", 134)
        for body, op, occurrence in [
            ("return 2147483647 + 1", "+", 0),
            ("return -2147483648 - 1", "-", 1),
            ("return 50000 * 50000", "*", 0),
            ("-- π\r\nreturn 1 + 2147483646 + 1", "+", 1),
        ]:
            pieces = body.split(op)
            offset = len((PREFIX + op.join(pieces[: occurrence + 1])).encode())
            r.main(body, 134, f"lub0: i32 overflow '{op}' at byte {offset}\n".encode())

        # A trap's status survives a broken stderr pipe: no SIGPIPE death.
        reader, writer = os.pipe()
        os.close(reader)
        broken = subprocess.run([str(r.program)], stderr=writer, timeout=3)
        os.close(writer)
        assert broken.returncode == 134, broken.returncode

        reference_outcomes(r)
        data_segment(r)
        pipes(r)
        stack(r)
        alignment(r)

        # The compiler's own output failures exit with status 2.
        for source, stream in [
            (PREFIX + "return 0 end", "stdout"),
            ("invalid", "stderr"),
        ]:
            reader, writer = os.pipe()
            os.close(reader)
            with os.fdopen(writer, "wb") as closed_pipe:
                out = closed_pipe if stream == "stdout" else None
                err = closed_pipe if stream == "stderr" else None
                result = subprocess.run(
                    [str(seed)],
                    input=source.encode(),
                    stdout=out,
                    stderr=err,
                    timeout=3,
                )
                assert result.returncode == 2, (stream, result.returncode)

        # Rejections write one diagnostic line and no ELF bytes.
        for source in ["", PREFIX + "return 1x end", " " * 1048576]:
            result = compile_source(seed, source)
            assert result.returncode == 1 and not result.stdout, source[:40]
            head, _, where = result.stderr.partition(b" at byte ")
            assert head in (
                b"lub0: invalid or unsupported source",
                b"lub0: bootstrap limit exceeded",
            ), result.stderr
            assert where.endswith(b"\n") and where[:-1].isdigit(), result.stderr
        print(
            "Native builds, ELF contract, data segment, reference outcomes, trap "
            "reports, pipe I/O, stack exhaustion, stack alignment and I/O failures "
            "passed."
        )


if __name__ == "__main__":
    main()
