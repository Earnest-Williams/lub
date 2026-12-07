import argparse
import os
from pathlib import Path
import random
import re
import struct
import subprocess
import tempfile

from differential import CASES, INPUTS, Gen, mutate
from lub0_model import reference


BASE = 0x60000000
PAGE = 4096
MAX_EIDOLON = 4 * 1024 * 1024
# Zero-filled statics may run past the image window to the end of
# Eidolon's program range; file bytes may not.
MAX_EIDOLON_RANGE = 512 * 1024 * 1024
STACK = 0x6474E551
HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM = struct.Struct("<IIQQQQQQ")
TOO_BIG = {"array 1 GiB", "data limit exact"}
ERRORS = {
    b"invalid or unsupported source": "syntax",
    b"bootstrap limit exceeded": "limit",
}
TRAP = re.compile(
    rb"lub0: (?:i(?:32|64) overflow '[^'\n]+'|zero divisor '[^'\n]+'|"
    rb"shift count '[^'\n]+'|conversion range '[^'\n]+'|index out of bounds|"
    rb"stack exhausted) at byte [0-9]+\n\Z"
)


def shape(image):
    header = HEADER.unpack_from(image)
    ident, kind, machine, version, entry, offset, _, flags, size, phsize, phnum = header[:11]
    if ident[:9] != b"\x7fELF\x02\x01\x01\0\0" or (
        kind, machine, version, flags, size, phsize
    ) != (2, 62, 1, 0, HEADER.size, PROGRAM.size):
        raise ValueError("not a static System V x86-64 ELF")
    if phnum not in (3, 4) or offset < HEADER.size or offset % 8:
        raise ValueError("invalid program-header table")
    rows = [PROGRAM.unpack_from(image, offset + i * phsize) for i in range(phnum)]
    expected = [(1, 4), (1, 5)] + ([(1, 6)] if phnum == 4 else []) + [(STACK, 6)]
    if [row[:2] for row in rows] != expected:
        raise ValueError("expected R, RX, optional RW and non-executable GNU_STACK")
    if rows[-1][3] or rows[-1][5] or rows[-1][6]:
        raise ValueError("GNU_STACK must have zero address and sizes")
    next_page = file_end = BASE
    for _, _, off, address, _, filesz, memsz, align in rows[:-1]:
        if not (
            address == next_page and off == address - BASE and align == PAGE
            and 0 <= filesz <= memsz and memsz > 0 and off + filesz <= len(image)
        ):
            raise ValueError("invalid PT_LOAD placement, bounds or alignment")
        next_page = (address + memsz + PAGE - 1) & -PAGE
        if filesz:
            file_end = (address + filesz + PAGE - 1) & -PAGE
    if offset + phsize * phnum > rows[0][5]:
        raise ValueError("headers are not in the file bytes of the read-only segment")
    if entry != rows[1][3] or not rows[1][5]:
        raise ValueError("entry stub is not at the start of the code")
    return (len(image) > MAX_EIDOLON or file_end - BASE > MAX_EIDOLON
            or next_page - BASE > MAX_EIDOLON_RANGE)


def compiled(compiler, cwd, source):
    env = dict(os.environ, TMPDIR=str(cwd))
    return subprocess.run(
        [compiler], input=source, cwd=cwd, env=env, capture_output=True, timeout=30
    )


def evaluate(compiler, admit, dirs, name, source, feed, expected):
    work, rebuild = dirs
    result = compiled(compiler, work, source)
    if result.returncode:
        match = re.fullmatch(rb"lub1: ([^\r\n]+) at byte [0-9]+\n", result.stderr)
        if result.returncode == 1 and not result.stdout and match and match[1] in ERRORS:
            return ("reject", ERRORS[match[1]]), False
        return ("bad-reject", result.returncode, result.stdout[:16], result.stderr), False
    if result.stderr:
        return ("unexpected compiler stderr", result.stderr), False
    repeat = compiled(compiler, rebuild, source)
    if repeat.returncode or repeat.stderr or repeat.stdout != result.stdout:
        return ("non-reproducible", repeat.returncode, repeat.stderr), False
    oversized = shape(result.stdout)
    if oversized != (name in TOO_BIG):
        return ("unexpected platform size classification", oversized), False

    image, stdin = work / "program", work / "stdin"
    image.write_bytes(result.stdout)
    image.chmod(0o700)
    if not oversized:
        gate = subprocess.run([admit, image], capture_output=True, timeout=15)
        if gate.returncode:
            return ("J0 refusal", gate.returncode, gate.stdout, gate.stderr), False
    if expected[0] != "run":
        return ("compiled",), oversized
    stdin.write_bytes(feed)
    with stdin.open("rb") as source_file:
        run = subprocess.run([image], stdin=source_file, capture_output=True, timeout=5)
    return ("run", run.returncode, run.stdout, run.stderr), oversized


def model_outcome(expected):
    if expected[0] == "run":
        stderr = expected[3]
        match = TRAP.search(stderr)
        if expected[1] == 134 and match:
            start = match.start()
            return (*expected[:3], stderr[:start] + b"lub1:" + stderr[start + 5:])
    return expected


def fixtures(count, seed):
    for name, source in CASES.items():
        yield name, source, INPUTS.get(name, b""), True
    rng = random.Random(seed)
    generator = Gen(rng)
    for i in range(count):
        source = generator.program().encode("latin-1")
        feed = generator.stdin()
        if rng.random() < 0.4:
            source = mutate(rng, source)
        yield f"generated {i}", source, feed, False


def main():
    parser = argparse.ArgumentParser(description="Compare native lub1 against the S3 model")
    parser.add_argument("compiler", type=Path)
    parser.add_argument("elf_admit", type=Path)
    parser.add_argument("--count", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=20261205)
    args = parser.parse_args()
    if args.count < 0:
        parser.error("--count must be nonnegative")
    compiler = args.compiler.resolve(strict=True)
    admit = args.elf_admit.resolve(strict=True)
    failures = ran = admitted = skipped = 0
    with tempfile.TemporaryDirectory(prefix="lub1-oracle-") as tmp:
        dirs = (Path(tmp) / "first", Path(tmp) / "rebuild")
        for directory in dirs:
            directory.mkdir()
        for name, source, feed, edge in fixtures(args.count, args.seed):
            expected = model_outcome(reference(source, feed))
            if edge and expected[0] not in ("run", "reject"):
                got = ("edge cases must terminate",)
                oversize = False
            else:
                if expected[0] not in ("run", "reject"):
                    expected = ("compiled",)
                try:
                    got, oversize = evaluate(compiler, admit, dirs, name, source, feed, expected)
                except (OSError, ValueError, struct.error, subprocess.TimeoutExpired) as exc:
                    got, oversize = (type(exc).__name__, str(exc)), False
            if got != expected:
                failures += 1
                if failures <= 10:
                    print(f"MISMATCH {name}: {source[:2000]!r}\n  model {expected}\n  lub1  {got}")
            elif got[0] != "reject":
                ran += got[0] == "run"
                admitted += not oversize
                skipped += oversize
    print(
        f"{len(CASES)} edge cases, {args.count} generated/mutated (seed {args.seed}); "
        f"{ran} run, {admitted} J0-admitted, {skipped} platform-size exemptions"
    )
    if failures or skipped != len(TOO_BIG):
        raise SystemExit(f"{failures} mismatches; expected exactly {len(TOO_BIG)} exemptions")


if __name__ == "__main__":
    main()
