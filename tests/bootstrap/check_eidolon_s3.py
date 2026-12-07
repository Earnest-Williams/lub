import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from differential import CASES
from differential_lub1 import ERRORS, HEADER, PROGRAM, TOO_BIG, compiled, fixtures, shape
from lub0_model import reference


PLATFORM = b"platform limit exceeded"
REJECTION = re.compile(rb"lub1: ([^\r\n]+) at byte [0-9]+\n")
INSTRUCTION = re.compile(
    r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2} )+)\s*(\S[^\r\n]*)$",
    re.MULTILINE,
)
LINUX_CALL = re.compile(r"\bsyscallq?\b")


def disassemble(objdump, path, text):
    path.write_bytes(text)
    result = subprocess.run(
        [objdump, "-D", "-b", "binary", "-m", "i386:x86-64", "--disassemble-zeroes",
         "--insn-width=16", str(path)],
        capture_output=True, text=True, timeout=15, check=True,
    )
    covered = 0
    for offset, raw, instruction in INSTRUCTION.findall(result.stdout):
        if int(offset, 16) != covered or instruction.startswith(("(bad)", ".byte")):
            raise ValueError(f"invalid or incomplete x86 disassembly at byte {covered}")
        if LINUX_CALL.search(instruction):
            raise ValueError(f"Linux syscall in executable segment at byte {covered}")
        covered += len(raw.split())
    if covered != len(text):
        raise ValueError(f"decoded {covered} of {len(text)} executable bytes")


def check_disassembler(objdump, text_path):
    disassemble(objdump, text_path, bytes.fromhex("b80f050000c3"))
    try:
        disassemble(objdump, text_path, bytes.fromhex("900f05c3"))
    except ValueError as exc:
        if str(exc) != "Linux syscall in executable segment at byte 1":
            raise
    else:
        raise ValueError("the independent disassembler did not reject a real syscall")


def check_image(objdump, admit, directories, image):
    if shape(image):
        raise ValueError("produced an ELF larger than Eidolon's platform permits")
    path = directories[0] / "program.elf"
    path.write_bytes(image)
    result = subprocess.run([admit, path], capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError(f"J0 refused the ELF: {result.returncode} {result.stderr!r}")
    header = HEADER.unpack_from(image)
    executable = 0
    for index in range(header[10]):
        kind, flags, offset, _, _, filesz, _, _ = PROGRAM.unpack_from(
            image, header[5] + index * header[9],
        )
        if kind == 1 and flags & 1:
            disassemble(objdump, directories[0] / "rx.bin", image[offset:offset + filesz])
            executable += 1
    if executable != 1:
        raise ValueError(f"expected exactly one executable segment, found {executable}")


def check_case(args, directories, source, expected):
    run = compiled(args.compiler, directories[0], source)
    if expected is not None:
        match = REJECTION.fullmatch(run.stderr)
        if run.returncode != 1 or run.stdout or not match or match[1] != expected:
            raise ValueError(
                f"expected refusal {expected!r}; got status {run.returncode}, "
                f"{len(run.stdout)} ELF bytes, stderr {run.stderr!r}"
            )
        return
    if run.returncode or run.stderr or not run.stdout:
        raise ValueError(f"unexpected compile failure {run.returncode}: {run.stderr!r}")
    repeat = compiled(args.compiler, directories[1], source)
    if (repeat.returncode, repeat.stdout, repeat.stderr) != (0, run.stdout, b""):
        raise ValueError("builds in separate directories did not emit identical bytes")
    check_image(args.objdump, args.elf_admit, directories, run.stdout)


def static_array(length):
    return (
        f"systems static data: [{length}]u8 = {{..zero}}\n"
        "systems function main(): i32\n"
        "  return i32(data[0])\n"
        "end\n"
    ).encode()


def main():
    parser = argparse.ArgumentParser(description="Check the S3 Eidolon compilation target")
    parser.add_argument("compiler", type=Path)
    parser.add_argument("elf_admit", type=Path)
    parser.add_argument("--objdump", default="objdump")
    parser.add_argument("--count", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=20261205)
    args = parser.parse_args()
    if args.count < 0:
        parser.error("--count must be nonnegative")
    args.compiler = args.compiler.resolve(strict=True)
    args.elf_admit = args.elf_admit.resolve(strict=True)
    rejected = admitted = failures = 0
    platform_cases = set()
    language_errors = {value: key for key, value in ERRORS.items()}

    over_language_limit = "array 1 GiB + 1"
    if over_language_limit not in CASES:
        raise SystemExit("the original 1 GiB + 1 language-limit case is missing")
    with tempfile.TemporaryDirectory(prefix="lub1-eidolon-") as work:
        directories = (Path(work) / "first", Path(work) / "rebuild")
        for directory in directories:
            directory.mkdir()
        check_disassembler(args.objdump, directories[0] / "decoder.bin")
        for name, source, feed, _ in fixtures(args.count, args.seed):
            model = reference(source, feed)
            if name in TOO_BIG:
                if model[0] == "reject":
                    raise SystemExit(f"{name}: platform exception is already a language refusal")
                expected = PLATFORM
            elif model[0] == "reject":
                expected = language_errors[model[1]]
            else:
                expected = None
            if name == over_language_limit and expected != language_errors["limit"]:
                raise SystemExit(f"{name}: expected the S3 language limit to take precedence")
            try:
                check_case(args, directories, source, expected)
            except (OSError, ValueError, struct.error, subprocess.SubprocessError) as exc:
                failures += 1
                if failures <= 10:
                    print(f"MISMATCH {name}: {source[:2000]!r}\n  {exc}")
            else:
                if expected is None:
                    admitted += 1
                elif expected == PLATFORM:
                    platform_cases.add(name)
                else:
                    rejected += 1
        # Zero-filled statics may fill the 512 MiB program range.
        check_case(args, directories, static_array(536870912 - 8192), None)
        check_case(args, directories, static_array(536870912 - 8192 + 1), PLATFORM)
    print(
        f"{len(CASES)} original cases, {args.count} generated/mutated (seed {args.seed}); "
        f"{admitted} J0-admitted, deterministic and no syscall; "
        f"{rejected} language refusals and {len(platform_cases)} platform refusals"
    )
    print("512 MiB program-range boundary verified; platform cases: "
          + ", ".join(sorted(platform_cases)))
    if failures or platform_cases != TOO_BIG:
        raise SystemExit(f"{failures} mismatches; expected the two original 1 GiB exceptions")


if __name__ == "__main__":
    main()
