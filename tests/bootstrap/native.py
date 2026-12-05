"""Run the seed compiler and its generated ELF programs on Linux x86-64."""
import os
from pathlib import Path
import random
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "systems function main(): i32 "
SOURCE = ROOT / "bootstrap/x86_64/lub0.s"


def build(directory):
    obj = directory / "seed.o"
    seed = directory / "lub0"
    subprocess.run(["as", "--64", "-o", obj, SOURCE], check=True)
    subprocess.run(["ld", "-o", seed, obj], check=True)
    return seed


def compile_source(seed, source):
    return subprocess.run([seed], input=source.encode(), capture_output=True, timeout=3)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        first, second = [Path(tmp) / s for s in ("first", "different-directory")]
        first.mkdir()
        second.mkdir()
        seed, other = build(first), build(second)
        assert seed.read_bytes() == other.read_bytes()
        program = first / "result"

        def run(body, expected):
            result = compile_source(seed, PREFIX + body + " end")
            assert result.returncode == 0, (body, result.stderr)
            assert result.stdout[:7] == b"\x7fELF\x02\x01\x01"
            assert struct.unpack_from("<Q", result.stdout, 96)[0] == len(result.stdout)
            program.write_bytes(result.stdout)
            os.chmod(program, 0o700)
            status = subprocess.run([program], timeout=3).returncode
            assert status == expected, (body, status, expected)
            return result.stdout

        sample = "local x:i32=8 local xx:i32=x+2 return xx*5-x"
        artifact = run(sample, 42)
        assert compile_source(other, PREFIX + sample + " end").stdout == artifact
        run("return 2+3*4", 14)
        run("return (2+3)*4", 20)
        run("return 20-7-2", 11)
        run("return -2147483648 + 2147483647", 255)
        run("return 2147483647 + 1", 125)
        run("return -2147483648 - 1", 125)
        run("return 50000 * 50000", 125)
        run("return -(-2147483648)", 125)
        run("-- leading comment\r\nreturn 6 -- ignore x\n + 4", 10)
        run(" ".join(f"local v{i}:i32={i}" for i in range(64)) + " return v63", 63)
        rng = random.Random(42)
        for _ in range(64):
            a, b, c = [rng.randrange(-100, 101) for _ in range(3)]
            run(f"local n:i32={a} return (n + {b}) * {c} - n", ((a+b)*c-a) % 256)

        invalid = ["return 2147483648", "return -2147483649", "return z",
                   "local z:i32=z return z", "local z:i32=0 local z:i32=2 return z",
                   "return 2*", "return (1+2", "return 123x", "return 1 end extra",
                   "local if:i32=1 return 1", "return 1\x00", "--[=[ ignored\nreturn 3",
                   "return " + "(" * 129 + "1" + ")" * 129,
                   " ".join(f"local v{i}:i32=0" for i in range(65)) + " return 1"]
        for source in [PREFIX + body + " end" for body in invalid] + ["", " " * 65536]:
            result = compile_source(seed, source)
            assert result.returncode == 1 and result.stderr and not result.stdout
        print("Native ELF execution, overflow, invalid inputs, limits and repeat builds passed.")


if __name__ == "__main__":
    main()
