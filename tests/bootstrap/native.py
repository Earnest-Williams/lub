"""Run the seed compiler and its generated ELF programs on Linux x86-64."""
import operator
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

        def run(body, expected, diagnostic=b"", compiler=seed):
            result = compile_source(compiler, PREFIX + body + " end")
            assert result.returncode == 0, (body, result.stderr)
            assert result.stdout[:7] == b"\x7fELF\x02\x01\x01"
            assert struct.unpack_from("<Q", result.stdout, 96)[0] == len(result.stdout)
            program.write_bytes(result.stdout)
            os.chmod(program, 0o700)
            execution = subprocess.run([program], capture_output=True, timeout=3)
            assert execution.returncode == expected, (body, execution.returncode, expected)
            assert execution.stderr == diagnostic, (body, execution.stderr, diagnostic)
            assert not execution.stdout
            return result.stdout

        sample = """local a:i32=1071 local b:i32=462
                    while a ~= b do
                        if a > b then a=a-b else b=b-a end
                    end return a"""
        artifact = run(sample, 21)
        assert run(sample, 21, compiler=other) == artifact
        run("return 2+3*4", 14)
        run("return (2+3)*4", 20)
        run("return 20-7-2", 11)
        run("return -2147483648 + 2147483647", 255)
        run("return 134", 134)
        run("return 390", 134)
        traps = [("return 2147483647 + 1", "+", 0),
                 ("return -2147483648 - 1", "-", 1),
                 ("return 50000 * 50000", "*", 0),
                 ("return -(-2147483648)", "-", 0),
                 ("-- π\r\nreturn 1 + 2147483646 + 1", "+", 1)]
        for body, op, occurrence in traps:
            pieces = body.split(op)
            offset = len((PREFIX + op.join(pieces[:occurrence + 1])).encode())
            message = f"lub0: i32 overflow '{op}' at byte {offset}\n".encode()
            run(body, 134, message)
        # A trap's status survives a broken stderr pipe: no SIGPIPE death.
        reader, writer = os.pipe()
        os.close(reader)
        broken = subprocess.run([program], stderr=writer, timeout=3)
        os.close(writer)
        assert broken.returncode == 134, broken.returncode
        run("-- leading comment\r\nreturn 6 -- ignore x\n + 4", 10)
        run(" ".join(f"local v{i}:i32={i}" for i in range(64)) + " return v63", 63)
        rng = random.Random(42)
        def full_width(expr, expected):
            run(f"local v:i32={expr} if v == {expected} then return 0 end return 1", 0)

        for expr, expected in [("300-45", 255), ("128+128", 256),
                               ("256*256", 65536), ("(-32768)*17", -557056),
                               ("2147483647 + (-2147483646)", 1),
                               ("-2147483648 + 2147483647", -1)]:
            full_width(expr, expected)

        def tree(depth):
            if not depth or rng.randrange(4) == 0:
                value = rng.randint(-100000, 100000)
                return str(value), value
            left, a = tree(depth-1)
            right, b = tree(depth-1)
            symbol, operation = rng.choice([("+", operator.add), ("-", operator.sub),
                                            ("*", operator.mul)])
            value = operation(a, b)
            if not -(1 << 31) <= value < (1 << 31):
                return left, a
            return f"({left} {symbol} {right})", value

        for _ in range(128):
            full_width(*tree(4))

        # Execute every signed branch in both directions and at equality.
        comparisons = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
                       ">=": operator.ge, "==": operator.eq, "~=": operator.ne}
        for token, predicate in comparisons.items():
            for left, right in [(-2147483648, 2147483647), (3, -9), (-1, -1)]:
                run(f"local v:i32=0 if {left} {token} {right} then v=11 "
                    "else v=22 end return v", 11 if predicate(left, right) else 22)
        run("""local a:i32=1071 local b:i32=462
               while a ~= b do
                   if a > b then a=a-b else b=b-a end
               end return a""", 21)
        run("""local i:i32=1 local total:i32=0
               while i <= 5 do
                   local j:i32=0
                   while j < i do total=total+i j=j+1 end
                   i=i+1
               end return total""", 55)
        run("if 1 < 0 then return 2147483647+1 end return 19", 19)
        run("while 0 < 1 do if 1 == 1 then return 73 end end return 9", 73)
        run("local x:i32=2 while x<1 do x=x+1 end return x", 2)
        run("if 1==1 then local t:i32=7 else local t:i32=8 end "
            "local t:i32=6 return t", 6)
        run("if 1==1 then " * 64 + "return 31 " + "end " * 64 + "return 0", 31)

        run("if 1==1 then return 7 -- comment\n else return 9 end return 0", 7)
        run("if 1==0 then return 7 else return 9 -- comment\n end return 0", 9)
        for source, stream in [(PREFIX + "return 0 end", "stdout"), ("invalid", "stderr")]:
            reader, writer = os.pipe()
            os.close(reader)
            with os.fdopen(writer, "wb") as closed_pipe:
                result = subprocess.run([seed], input=source.encode(), timeout=3,
                                        **{stream: closed_pipe})
                assert result.returncode == 2, (stream, result.returncode)

        invalid = ["return 2147483648", "return -2147483649", "return z",
                   "local z:i32=z return z", "local z:i32=0 local z:i32=2 return z",
                   "return 2*", "return (1+2", "return 123x", "return 1 end extra",
                   "local if:i32=1 return 1", "return 1\x00", "--[=[ ignored\nreturn 3",
                   "return " + "(" * 129 + "1" + ")" * 129,
                   " ".join(f"local v{i}:i32=0" for i in range(65)) + " return 1"]
        invalid.extend(["if 1==1 then return 7 local x:i32=1 end return 0",
                        "local x:i32=0 while x==0 do return 7 x=1 end return 0",
                        "if 1==0 then else return 7 return 8 end return 0",
                        "if 1==1 then return 7 elsewhere end return 0",
                        "while 1==1 do return 1 else end return 0",
                        "if 1 then return 1 end return 0",
                        "if 1==1 then local t:i32=1 end return t",
                        "if 1==1 then else else end return 0",
                        "while 1==1 do else end return 0",
                        "local x:i32=0 x==1 return x", "z=7 return 1",
                        "if 1==1 then " * 65 + "end " * 65 + "return 1"])
        for source in [PREFIX + body + " end" for body in invalid] + ["", " " * 65536]:
            result = compile_source(seed, source)
            assert result.returncode == 1 and result.stderr and not result.stdout
        print("Native ELF execution, overflow, invalid inputs, limits and repeat builds passed.")


if __name__ == "__main__":
    main()
