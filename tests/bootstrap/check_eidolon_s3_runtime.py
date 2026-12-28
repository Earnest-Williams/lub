import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from differential_lub1 import HEADER, PROGRAM, compiled


ORDERED = br"""systems function main(): i32
    if sys_write(1, "") ~= 0 then return 90 end
    if sys_write(2, "") ~= 0 then return 91 end
    if sys_write(3, "bad output") ~= -1 then return 92 end
    if sys_write(1, "one\n") ~= 4 then return 93 end
    if sys_write(2, "two\n") ~= 4 then return 94 end
    if sys_write(1, "three\n") ~= 6 then return 95 end
    return 42
end
"""
READ = b"""systems static buffer: [4104]u8 = {..zero}
systems function main(): i32
    if sys_read(0, buffer:sub(0, 0)) ~= 0 then return 90 end
    if sys_read(1, buffer:view()) ~= -1 then return 91 end
    if sys_read(0, buffer:view()) ~= 4096 then return 92 end
    if buffer[0] ~= 97 or buffer[4095] ~= 98 then return 93 end
    if sys_read(0, buffer:sub(1, 8)) ~= 4 then return 94 end
    if buffer[1] ~= 122 or buffer[4] ~= 122 or buffer[5] ~= 97 then return 95 end
    if sys_read(0, buffer:view()) ~= 0 then return 96 end
    if sys_read(0, buffer:view()) ~= 0 then return 97 end
    -- The second read grant is descriptor 3, with its own offset.
    if sys_read(3, buffer:sub(0, 3)) ~= 3 then return 98 end
    if buffer[0] ~= 100 or buffer[2] ~= 99 then return 99 end
    if sys_read(3, buffer:view()) ~= 2 or buffer[0] ~= 111 then return 100 end
    if sys_read(3, buffer:view()) ~= 0 then return 101 end
    if sys_read(4, buffer:view()) ~= -1 then return 102 end
    if sys_read(5, buffer:view()) ~= -1 then return 103 end
    if sys_read(6, buffer:sub(0, 0)) ~= -1 then return 104 end
    if sys_read(6, buffer:view()) ~= -1 then return 105 end
    if sys_read(7, buffer:view()) ~= -1 then return 106 end
    return 42
end
"""
NO_INPUT = b"""systems static buffer: [1]u8 = {..zero}
systems function main(): i32
    if sys_read(0, buffer:sub(0, 0)) ~= -1 then return 90 end
    if sys_read(0, buffer:view()) ~= -1 then return 91 end
    return 42
end
"""
NO_CONSOLE = b"""systems function main(): i32
    if sys_write(1, "") ~= -1 then return 90 end
    if sys_write(2, "never visible") ~= -1 then return 91 end
    return 37
end
"""
TRAP = br"""systems function main(): i32
    sys_write(1, "before\n")
    return 2147483647 + 1
end
"""
HIDDEN_TRAP = b"""systems function main(): i32
    return 2147483647 + 1
end
"""
STACK = b"""systems function consume(): i32
    return consume()
end
systems function main(): i32
    return consume()
end
"""
EXIT = b"""systems function main(): i32
    sys_exit(-1)
    return 0
end
"""
MAIN = b"systems function main(): i32 return 390 end"
WIDE_WRITE = (
    b'systems function main(): i32\n'
    b'    if sys_write(1, "' + b'x' * 4095 + b'\\nlast\\n") ~= 4101 then return 90 end\n'
    b'    return 42\nend\n'
)
OVER_OUTPUT = (
    b'systems function main(): i32\n'
    b'    local n: i64 = 0\n'
    b'    while n < 73 do\n'
    b'        if sys_write(1, "' + b'x' * 1024 + b'") ~= 1024 then return 90 end\n'
    b'        n = n + 1\n'
    b'    end\n'
    b'    return 42\nend\n'
)


def make_images(args, directory):
    probe_object = directory / "child-probe.o"
    probe_binary = directory / "child-probe.bin"
    probe_source = Path(__file__).with_name("eidolon_child_probe.s")
    subprocess.run(["as", "--64", "-o", probe_object, probe_source], check=True, timeout=15)
    subprocess.run(
        ["objcopy", "-O", "binary", "--only-section=.text", probe_object, probe_binary],
        check=True, timeout=15,
    )
    code = probe_binary.read_bytes()
    base, page = 0x60000000, 4096
    size = HEADER.size + PROGRAM.size * 3
    header = HEADER.pack(
        b"\x7fELF\x02\x01\x01" + bytes(9),
        2, 62, 1, base + page, HEADER.size, 0, 0, HEADER.size, PROGRAM.size, 3, 0, 0, 0,
    )
    headers = (
        PROGRAM.pack(1, 4, 0, base, base, size, size, page)
        + PROGRAM.pack(1, 5, page, base + page, base + page, len(code), len(code), page)
        + PROGRAM.pack(0x6474E551, 6, 0, 0, 0, 0, 0, 0)
    )
    files = {"/work/parent.elf": (header + headers).ljust(page, b"\0") + code}
    for name, source in (
        ("ordered", ORDERED), ("read", READ), ("no-input", NO_INPUT),
        ("no-console", NO_CONSOLE), ("trap", TRAP), ("hidden-trap", HIDDEN_TRAP),
        ("stack", STACK), ("explicit-exit", EXIT), ("normal-exit", MAIN),
        ("wide-write", WIDE_WRITE), ("over-output", OVER_OUTPUT),
    ):
        result = compiled(args.compiler, directory, source)
        if result.returncode or result.stderr or not result.stdout:
            raise ValueError(f"{name}: compiler returned {result.returncode} {result.stderr!r}")
        files[f"/work/{name}.elf"] = result.stdout
    for name, image in files.items():
        local = directory / Path(name).name
        local.write_bytes(image)
        subprocess.run([args.elf_admit, local], check=True, capture_output=True, timeout=15)
    files["/work/first.in"] = b"a" * 4095 + b"bzxyz"
    files["/work/second.in"] = b"decoy"
    return files


def transcript(serial, prompt, name, status, reason="exit", grants="", memory=1048576):
    command = f"run --time 8000 --memory {memory} {grants} /work/{name}.elf"
    result = serial.command(command, prompt).replace(b"\r\n", b"\n")
    begin = re.search(rb"(?m)^EIDOLON_LAUNCH_BEGIN [^\n]+\n", result)
    end = re.search(
        rb"(?m)^EIDOLON_LAUNCH_END status=(\d+) reason=([^ \n]+)([^\n]*)\n",
        result,
    )
    if not begin or not end or (int(end[1]), end[2].decode()) != (status, reason):
        raise AssertionError(f"{name}: expected {status}/{reason}, got {result[-1200:]!r}")
    return result[begin.end():end.start()], end[3]


def runtime(args, directory):
    workflow = Path(__file__).resolve().parents[2] / ".github/workflows/j0-shared-admission.yml"
    abi_pin = re.search(r"^  EIDOLON_ABI_PIN: ([0-9a-f]{40})$", workflow.read_text(), re.M)
    head = subprocess.check_output(
        ["git", "-C", args.eidolon_pin, "rev-parse", "HEAD"], text=True, timeout=15,
    ).strip()
    if not abi_pin or head != abi_pin[1]:
        raise ValueError(f"{args.eidolon_pin} must be the J0 ABI pin checkout, got {head}")
    subprocess.run(["git", "-C", args.eidolon_pin, "diff", "--quiet", head, "--"],
                   check=True, timeout=15)
    sys.path.insert(0, str(args.eidolon_pin / "tools"))
    from check_boot import firmware
    from check_guest_worker import TOP, boot
    from mkefs import build_image

    files = make_images(args, directory)
    image = build_image(192, files, stable_ids=True)
    code, variables = firmware()
    for sector in (512, 4096):
        disk = directory / f"state-{sector}.raw"
        disk.write_bytes(image)
        with boot(args, code, variables, directory / f"vm-{sector}", disk, sector,
                  f"lub-j2-s3-runtime-{sector}") as serial:
            for name, status, output, grants in (
                ("ordered", 42, b"one\ntwo\nthree\n", ""),
                ("wide-write", 42, b"x" * 4095 + b"\nlast\n", ""),
                ("read", 42, b"", "--grant file:/work/first.in,file:/work/second.in"),
                ("no-input", 42, b"", ""),
                ("explicit-exit", 255, b"", ""),
                ("normal-exit", 134, b"", ""),
                ("trap", 134, f"before\nlub1: i32 overflow '+' at byte {TRAP.index(b'+')}\n".encode(), ""),
                ("stack", 134, b"lub1: stack exhausted at byte 0\n", ""),
            ):
                output_and_teardown, _ = transcript(serial, TOP, name, status, grants=grants)
                program_output, marker, _ = output_and_teardown.partition(
                    b"EIDOLON_GUEST_EXIT no sealed draft\n"
                )
                if not marker or program_output != output:
                    raise AssertionError(f"{name}: output mismatch {output_and_teardown[-400:]!r}")
            denied, _ = transcript(
                serial, TOP, "parent", 42,
                grants="--grant spawn,file:/work/no-console.elf,file:/work/hidden-trap.elf",
                memory=8388608,
            )
            if denied.count(b"EIDOLON_LAUNCH_DENIED op=output capability=console\n") != 3:
                raise AssertionError(f"expected three output refusals: {denied!r}")
            if b"never visible" in denied or b"lub1:" in denied:
                raise AssertionError("an ungranted child printed to the console")
            output_budget, detail = transcript(serial, TOP, "over-output", 0, reason="fault")
            if b"detail=output-limit" not in detail or not output_budget.startswith(b"x" * 73728 + b"\n"):
                raise AssertionError(f"expected output-limit termination: {detail!r}")
        if sha256(disk.read_bytes()).digest() != sha256(image).digest():
            raise AssertionError(f"{sector}: read-only test changed the disposable image")
        print(f"Q35 {sector}: native entry/calls, child console refusals and exit reasons passed")


def main():
    parser = argparse.ArgumentParser(description="Run focused J2 ABI smoke tests on Q35")
    parser.add_argument("compiler", type=Path)
    parser.add_argument("elf_admit", type=Path)
    parser.add_argument("eidolon_pin", type=Path)
    parser.add_argument("build_dir", type=Path)
    parser.add_argument("--machine", default="pc-q35-7.2")
    parser.add_argument("--qemu", default=os.environ.get("QEMU", "qemu-system-x86_64"))
    args = parser.parse_args()
    args.selector = "guest-native-launch"
    args.cpu = "max"
    for field in ("compiler", "elf_admit", "eidolon_pin", "build_dir"):
        setattr(args, field, getattr(args, field).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="lub1-eidolon-runtime-") as work:
        runtime(args, Path(work))


if __name__ == "__main__":
    main()
