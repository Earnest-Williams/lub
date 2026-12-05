"""Differential test of the lub0 seed against lub0_model.

Compares acceptance, diagnostics, exit status and trap reports for
hand-written edge cases, generated programs and byte-level mutations of
them. usage: differential.py [COUNT] [SEED]
"""
from __future__ import annotations

import random
import subprocess
import sys
import tempfile
from pathlib import Path

from lub0_model import INT_MAX, INT_MIN, reference

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "systems function main(): i32\n"
DIAGNOSTICS = {b"lub0: invalid or unsupported source\n": "syntax",
               b"lub0: bootstrap limit exceeded\n": "limit"}


def compile_and_run(lub0: Path, work: Path, src: bytes):
    c = subprocess.run([str(lub0)], input=src, capture_output=True, timeout=10)
    if c.returncode < 0:
        return ("compiler-crash", c.returncode)
    if c.returncode != 0:
        if c.stdout or c.returncode != 1:
            return ("bad-reject", c.returncode, c.stdout[:16], c.stderr)
        return ("reject", DIAGNOSTICS.get(c.stderr, c.stderr))
    exe = work / "program"
    exe.write_bytes(c.stdout)
    exe.chmod(0o700)
    try:
        r = subprocess.run([str(exe)], capture_output=True, timeout=3)
    except subprocess.TimeoutExpired:
        return ("loop",)
    if r.returncode < 0:
        return ("program-crash", r.returncode)
    return ("run", r.returncode, r.stderr)


class Gen:
    """Random valid programs. Names are unique, so shadowing never occurs."""

    def __init__(self, rng: random.Random) -> None:
        self.r = rng
        self.n = 0

    def ws(self, required: bool = False) -> str:
        r = self.r
        pick = r.random()
        if pick < 0.55:
            return " " if required else r.choice(["", " "])
        if pick < 0.7:
            return r.choice(["\t", "\n", "\r\n", "\r", "\f", "\v", "  "])
        if pick < 0.85:
            return " -- note " + r.choice(["", "x", "[=x", "[", "]]"]) + r.choice(["\n", "\r"])
        return " "

    def literal(self) -> int:
        r = self.r
        return r.choice([0, 1, 2, 7, 255, 256, 65535, 46341, INT_MAX, INT_MAX - 1,
                         r.randint(-1000, 1000), r.randint(INT_MIN, INT_MAX)])

    def expr(self, names: list[str], depth: int) -> str:
        r = self.r
        if depth <= 0 or r.random() < 0.3:
            return self.atom(names, depth)
        op = r.choice("+-*")
        left = self.expr(names, depth - 1)
        right = self.term(names, depth - 1) if op != "*" else self.factor(names, depth - 1)
        sep = self.ws()
        # Never write "--": that starts a comment.
        right_ws = self.ws()
        if op == "-" and (right_ws + right).startswith("-"):
            right_ws = " "
        return left + sep + op + right_ws + right

    def term(self, names, depth):
        if depth <= 0 or self.r.random() < 0.5:
            return self.factor(names, depth)
        return self.term(names, depth - 1) + self.ws() + "*" + self.ws() + self.factor(names, depth - 1)

    def factor(self, names, depth):
        r = self.r
        pick = r.random()
        if depth > 0 and pick < 0.25:
            return "(" + self.ws() + self.expr(names, depth - 1) + self.ws() + ")"
        if depth > 0 and pick < 0.4:
            inner = self.factor(names, depth - 1)
            if inner.startswith("-") or inner[:1].isdigit():
                inner = "(" + inner + ")"
            return "-" + self.ws() + inner
        return self.atom(names, depth)

    def atom(self, names, depth):
        r = self.r
        if names and r.random() < 0.5:
            return r.choice(names)
        v = self.literal()
        if v < 0:
            return "-" + self.ws() + str(-v)
        return str(v)

    def cond(self, names, depth):
        op = self.r.choice(["<", "<=", ">", ">=", "==", "~="])
        right = self.expr(names, depth)
        return self.expr(names, depth) + self.ws() + op + self.ws() + right

    def name(self) -> str:
        self.n += 1
        return self.r.choice(["v", "x_", "Abc", "_t", "n9", "endx", "if_", "localv"]) + str(self.n)

    def block(self, names: list[str], depth: int, must_return: bool, fixed: set[str]) -> str:
        r = self.r
        names = list(names)
        out = []
        for _ in range(r.randint(0, 4)):
            pick = r.random()
            if pick < 0.35 and len(names) < 40:
                nm = self.name()
                out.append(f"local{self.ws(True)}{nm}{self.ws()}:{self.ws()}i32{self.ws()}={self.ws()}"
                           + self.expr(names, 3))
                names.append(nm)
            elif pick < 0.6 and [n for n in names if n not in fixed]:
                nm = r.choice([n for n in names if n not in fixed])
                out.append(f"{nm}{self.ws()}={self.ws()}" + self.expr(names, 3))
            elif pick < 0.8 and depth > 0:
                ret_then = r.random() < 0.3
                then = self.block(names, depth - 1, ret_then, fixed)
                text = f"if{self.ws(True)}{self.cond(names, 2)}{self.ws(True)}then{self.ws(True)}{then}"
                if r.random() < 0.5:
                    text += f"{self.ws(True)}else{self.ws(True)}" + self.block(names, depth - 1, r.random() < 0.3, fixed)
                out.append(text + f"{self.ws(True)}end")
            elif depth > 0 and len(names) < 40:
                counter = self.name()
                start = r.randint(0, 6)
                body = self.block(names + [counter], depth - 1, False, fixed | {counter})
                out.append(f"local {counter}: i32 = {start}{self.ws(True)}while{self.ws(True)}{counter} > 0"
                           f"{self.ws(True)}do{self.ws(True)}{body}{self.ws(True)}{counter} = {counter} - 1"
                           f"{self.ws(True)}end")
                names.append(counter)
        if must_return:
            out.append(f"return{self.ws(True)}" + self.expr(names, 3))
        return self.ws(True).join(out) if out else ""

    def program(self) -> str:
        body = self.block([], 3, True, set())
        return PREFIX + body + self.ws(True) + "end" + self.r.choice(["", "\n", " -- tail", "\n\n"])


def mutate(rng: random.Random, src: bytes) -> bytes:
    b = bytearray(src)
    for _ in range(rng.randint(1, 3)):
        op = rng.random()
        pos = rng.randrange(len(b) + 1)
        if op < 0.3 and b:
            del b[min(pos, len(b) - 1)]
        elif op < 0.6:
            b[pos:pos] = rng.choice([b"-", b"(", b")", b"=", b"<", b"~", b" ", b"\n", b"0", b"9",
                                     b"end", b"else", b"return 1", b"local q: i32 = 1", b"--",
                                     b"\x00", b"\xff", b"if", b"then", b"*", b"+"])
        elif b:
            b[min(pos, len(b) - 1)] = rng.randrange(256)
    return bytes(b)


def body(text: str) -> bytes:
    return (PREFIX + text + "\nend\n").encode("latin-1")


def nest_blocks(n: int) -> str:
    return "if 1<2 then " * n + "local z: i32 = 1 " + "end " * n + "return 0"


def nest_factors(n: int) -> str:
    return "return " + "(" * (n - 1) + "1" + ")" * (n - 1)


def nest_negs(n: int) -> str:
    return "local a: i32 = 3 return " + "- (" * (n // 2) + "a" + ")" * (n // 2)


CASES = {
    "int-min literal": body("return -2147483648"),
    "int-min literal spaced": body("return - 2147483648"),
    "int-min via comment": body("return - -- c\n2147483648"),
    "too large literal": body("return 2147483648"),
    "paren int-max+1": body("return -(2147483648)"),
    "negate int-min": body("return -(-2147483648)"),
    "negate var int-min": body("local x: i32 = -2147483648 return -x"),
    "add overflow": body("return 2147483647 + 1"),
    "mul overflow": body("return -2147483648 * -1"),
    "sub overflow": body("return -2147483648 - 1"),
    "sub neg overflow": body("return 0 - -2147483648"),
    "square overflow": body("return 46341 * 46341"),
    "square ok": body("return 46340 * 46340"),
    "zero times min": body("return 0 * -2147483648"),
    "leading zeros": body("return 000000000000000000000002147483647"),
    "trap after comment": body("local a: i32 = 2147483647 -- x\n return a -- y\n + -- z\n 1"),
    "trap in condition": body("if 2147483647 + 1 > 0 then return 1 end return 0"),
    "trap right of compare": body("if 0 < 2147483647 * 2 then return 1 end return 0"),
    "trap order": body("return (2147483647 + 1) * (2147483647 * 2)"),
    "long comment": body("return 1 --[[ x ]]"),
    "long comment eq": body("return 1 --[==[ x ]==]"),
    "not long comment": body("return 1 --[==x"),
    "bracket then text": body("return 1 --[ x"),
    "cr ends comment": b"systems function main(): i32 return 1 -- c\rend",
    "nul in comment": body("return 1 -- a\x00b"),
    "nul in code": body("return 1\x00"),
    "nbsp": body("return\xa01"),
    "vt ff ws": body("return\x0b\x0c1"),
    "empty while": body("while 0 > 1 do end return 0"),
    "empty if else": body("if 1 < 2 then else end return 0"),
    "else after while": body("while 0 > 1 do else end return 0"),
    "return then stmt": body("if 1 == 1 then return 7 local x: i32 = 1 end return 0"),
    "return else": body("if 1 > 2 then return 1 else return 2 end return 3"),
    "return in while": body("local i: i32 = 3 while i > 0 do return i end return 0"),
    "redeclare after block": body("if 1 < 2 then local b: i32 = 1 end local b: i32 = 2 return b"),
    "shadow": body("local a: i32 = 1 if 1 < 2 then local a: i32 = 2 end return a"),
    "self init": body("local x: i32 = x return 0"),
    "assign undeclared": body("x = 1 return 0"),
    "same scope redeclare": body("local x: i32 = 1 local x: i32 = 2 return x"),
    "underscore": body("local _: i32 = 3 return _"),
    "keyword case": body("Local x: i32 = 1 return 0"),
    "reserved local": body("local nil: i32 = 1 return 0"),
    "main as local": body("local main: i32 = 9 return main"),
    "return1 ident": body("return1"),
    "return paren": body("return(5)"),
    "literal then ident": body("return 1x"),
    "hex": body("return 0x10"),
    "float": body("return 1.5"),
    "chained compare": body("if 1 < 2 < 3 then return 1 end return 0"),
    "single equals": body("if 1 = 1 then return 1 end return 0"),
    "neg compares": body("if -1<-2 then return 1 end if -2<=-2 then return 2 end return 0"),
    "tilde alone": body("if 1 ~ 2 then return 1 end return 0"),
    "extra end": body("return 1\nend"),
    "trailing tokens": PREFIX.encode() + b"return 1 end x",
    "no final return": body("if 1 < 2 then return 1 end"),
    "missing signature": b"function main(): i32 return 0 end",
    "glued signature": b"systemsfunction main(): i32 return 0 end",
    "spaced signature": b"systems  function\tmain ( ) : i32 return 0 end",
    "elseif": body("if 1 > 2 then return 1 elseif 1 < 2 then return 2 end return 0"),
    "low byte": body("return 2147483647"),
    "negative low byte": body("return -1"),
    "return 125": body("return 125"),
    "locals 64": body(" ".join(f"local v{i}: i32 = {i}" for i in range(64)) + " return v63"),
    "locals 65": body(" ".join(f"local v{i}: i32 = {i}" for i in range(65)) + " return 0"),
    "locals reuse after block": body("if 1 < 2 then " + " ".join(f"local w{i}: i32 = {i}" for i in range(64))
                                    + " end " + " ".join(f"local v{i}: i32 = {i}" for i in range(64)) + " return v63"),
    "blocks 64": body(nest_blocks(64)),
    "blocks 65": body(nest_blocks(65)),
    "factors 128": body(nest_factors(128)),
    "factors 129": body(nest_factors(129)),
    "negs deep": body(nest_negs(126)),
    "negs too deep": body(nest_negs(130)),
    "long identifier": body(f"local {'a' * 60000}: i32 = 7 return {'a' * 60000}"),
    "size 65535": body("return 3").ljust(65535, b" "),
    "size 65536": body("return 3").ljust(65536, b" "),
    "empty": b"",
    "only signature": PREFIX.encode(),
}


def main() -> None:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20261205
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        subprocess.run(["as", "--64", "-o", work / "lub0.o", ROOT / "bootstrap/x86_64/lub0.s"], check=True)
        subprocess.run(["ld", "-o", work / "lub0", work / "lub0.o"], check=True)
        lub0 = work / "lub0"
        failures = []
        for name, src in CASES.items():
            want, got = reference(src), compile_and_run(lub0, work, src)
            if want != got:
                failures.append((name, src[:120], want, got))
        rng = random.Random(seed)
        gen = Gen(rng)
        checked = 0
        for i in range(count):
            src = gen.program().encode()
            if rng.random() < 0.5:
                src = mutate(rng, src)
            want = reference(src)
            if want[0] == "loop":
                continue
            got = compile_and_run(lub0, work, src)
            checked += 1
            if want != got:
                failures.append((f"generated {i}", src, want, got))
        for name, src, want, got in failures[:10]:
            print(f"MISMATCH {name}: {src!r}\n  model {want}\n  lub0  {got}")
        if failures:
            raise SystemExit(f"{len(failures)} mismatches")
        print(f"lub0 matches its model: {len(CASES)} edge cases, {checked} generated programs")


if __name__ == "__main__":
    main()
