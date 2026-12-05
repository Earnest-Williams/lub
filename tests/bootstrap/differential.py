"""Differential test of the lub0 seed against lub0_model.

Compares acceptance, diagnostics, exit status and trap reports for
hand-written edge cases, generated S2 programs and byte-level mutations of
them. usage: differential.py [COUNT] [SEED]
"""

from __future__ import annotations

import random
import subprocess
import sys
import tempfile
from pathlib import Path

from lub0_model import BOOL, I32, I64, reference

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "systems function main(): i32\n"
DIAGNOSTICS = {
    b"lub0: invalid or unsupported source": "syntax",
    b"lub0: bootstrap limit exceeded": "limit",
}
INTS = (I32, I64)
Outcome = tuple[object, ...]


def diagnostic(stderr: bytes) -> object:
    head, sep, tail = stderr.partition(b" at byte ")
    if sep and tail.endswith(b"\n") and tail[:-1].isdigit() and head in DIAGNOSTICS:
        return DIAGNOSTICS[head]
    return stderr


def compile_and_run(lub0: Path, work: Path, src: bytes, execute: bool) -> Outcome:
    c = subprocess.run([str(lub0)], input=src, capture_output=True, timeout=20)
    if c.returncode < 0:
        return ("compiler-crash", c.returncode)
    if c.returncode != 0:
        if c.stdout or c.returncode != 1:
            return ("bad-reject", c.returncode, c.stdout[:16], c.stderr)
        return ("reject", diagnostic(c.stderr))
    if not execute:
        return ("compiled",)
    exe = work / "program"
    exe.write_bytes(c.stdout)
    exe.chmod(0o700)
    try:
        r = subprocess.run([str(exe)], capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        return ("loop",)
    if r.returncode < 0:
        return ("program-crash", r.returncode)
    return ("run", r.returncode, r.stderr)


class Scope:
    def __init__(self) -> None:
        self.frames: list[list[tuple[str, str, bool]]] = [[]]

    def all(self) -> list[tuple[str, str, bool]]:
        return [v for f in self.frames for v in f]

    def of(self, t: str, mutable: bool = False) -> list[str]:
        return [n for n, vt, m in self.all() if vt == t and (m or not mutable)]


class Gen:
    """Random S2 programs that type-check under the subset's rules."""

    def __init__(self, rng: random.Random) -> None:
        self.r = rng
        self.n = 0
        self.funcs: list[tuple[str, list[str], str | None]] = []
        self.callable: list[int] = []
        self.fixed: set[str] = set()

    def ws(self, required: bool = True) -> str:
        r = self.r
        pick = r.random()
        if pick < 0.8:
            return " " if required else r.choice(["", " "])
        if pick < 0.9:
            return r.choice(["\t", "\n", "\r\n", "\r", "\f", "\v", "  "])
        return (
            " -- note " + r.choice(["", "x", "[=x", "[", "]]"]) + r.choice(["\n", "\r"])
        )

    def fresh(self, stem: str) -> str:
        self.n += 1
        return stem + str(self.n)

    def literal(self, t: str) -> str:
        r = self.r
        if t == I32:
            v = r.choice(
                [
                    0,
                    1,
                    2,
                    3,
                    7,
                    -1,
                    -7,
                    31,
                    32,
                    255,
                    46341,
                    2**31 - 1,
                    -(2**31),
                    r.randint(-100, 100),
                    r.randint(-(2**31), 2**31 - 1),
                ]
            )
        else:
            v = r.choice(
                [
                    0,
                    1,
                    2,
                    5,
                    -1,
                    63,
                    64,
                    2**31,
                    2**63 - 1,
                    -(2**63),
                    3037000500,
                    r.randint(-100, 100),
                    r.randint(-(2**63), 2**63 - 1),
                ]
            )
        if r.random() < 0.15 and v >= 0:
            return hex(v)
        if v < 0:
            return "-" + r.choice(["", " "]) + str(-v)
        return str(v)

    def paren(self, s: str) -> str:
        return "(" + s + ")"

    def operand(self, s: str) -> str:
        """Parenthesise composite operands, almost always: an unparenthesised
        one tests precedence and usually fails to type-check."""
        simple = s.replace("_", "").isalnum()
        return s if simple or self.r.random() < 0.03 else self.paren(s)

    def call(self, t: str | None, sc: Scope, depth: int) -> str | None:
        options = [i for i in self.callable if self.funcs[i][2] == t]
        if not options:
            return None
        name, params, _ = self.funcs[self.r.choice(options)]
        args = [self.expr(p, sc, depth - 1, typed=True) for p in params]
        return name + "(" + ("," + self.ws(False)).join(args) + ")"

    def expr(self, t: str, sc: Scope, depth: int, typed: bool) -> str:
        r = self.r
        if t == BOOL:
            return self.boolean(sc, depth)
        names = sc.of(t)
        leaf = depth <= 0 or r.random() < 0.25
        if leaf:
            choices: list[str] = []
            if typed or t == I64:
                choices.append("lit")
            if names:
                choices.append("var")
            choices.append("conv")
            kind = r.choice(choices)
            if kind == "lit":
                return self.literal(t)
            if kind == "var":
                return r.choice(names)
            return t + "(" + r.choice(["0", "1", "-3", "2147483647"]) + ")"
        pick = r.random()
        if pick < 0.12:
            c = self.call(t, sc, depth)
            if c is not None:
                return c
        if pick < 0.2:
            other = r.choice(INTS)
            return t + "(" + self.expr(other, sc, depth - 1, typed=False) + ")"
        if pick < 0.27:
            name = r.choice(["quot", "rem"])
            a = self.expr(t, sc, depth - 1, typed)
            b = self.expr(t, sc, depth - 1, typed=True)
            return f"{name}({a},{self.ws(False)}{b})"
        if pick < 0.37:
            inner = self.operand(self.expr(t, sc, depth - 1, typed))
            op = r.choice(["-", "~"])
            if inner.startswith("-") or (op == "~" and inner.startswith("=")):
                return op + " " + inner
            return op + inner
        if pick < 0.47:
            left = self.operand(self.expr(t, sc, depth - 1, typed))
            other = r.choice(INTS)
            if r.random() < 0.7:
                count = str(r.choice([0, 1, 2, 3, 7, 15, 31, 0, 1, 4, 32, 64, -1]))
                if other == I32:
                    count = "i32(" + count + ")"
            else:
                count = self.operand(self.expr(other, sc, depth - 1, typed=False))
            return f"{left} {r.choice(['<<', '>>'])} {count}"
        op = r.choice(["+", "-", "*", "+%", "-%", "*%", "//", "%", "&", "|", "~"])
        left = self.operand(self.expr(t, sc, depth - 1, typed))
        right = self.operand(self.expr(t, sc, depth - 1, typed=True))
        return f"{left}{self.ws()}{op}{self.ws()}{right}"

    def boolean(self, sc: Scope, depth: int) -> str:
        r = self.r
        names = sc.of(BOOL)
        if depth <= 0 or r.random() < 0.2:
            if names and r.random() < 0.6:
                return r.choice(names)
            return r.choice(["true", "false"])
        pick = r.random()
        if pick < 0.1:
            c = self.call(BOOL, sc, depth)
            if c is not None:
                return c
        if pick < 0.25:
            op = r.choice(["and", "or"])
            a = self.operand(self.boolean(sc, depth - 1))
            b = self.operand(self.boolean(sc, depth - 1))
            return f"{a} {op} {b}"
        if pick < 0.35:
            return "not " + self.operand(self.boolean(sc, depth - 1))
        if pick < 0.42:
            a = self.operand(self.boolean(sc, depth - 1))
            b = self.operand(self.boolean(sc, depth - 1))
            return f"{a} {r.choice(['==', '~='])} {b}"
        t = r.choice(INTS)
        left = self.operand(self.expr(t, sc, depth - 1, typed=False))
        right = self.operand(self.expr(t, sc, depth - 1, typed=True))
        return f"{left}{self.ws()}{r.choice(['<', '<=', '>', '>=', '==', '~='])}{self.ws()}{right}"

    def any_type(self) -> str:
        return self.r.choice([I32, I32, I64, I64, BOOL])

    def block(
        self, sc: Scope, depth: int, result: str | None, loops: int, must_return: bool
    ) -> list[str]:
        r = self.r
        sc.frames.append([])
        out: list[str] = []
        for _ in range(r.randint(0, 4)):
            pick = r.random()
            if pick < 0.3 and len(sc.all()) < 60:
                t = self.any_type()
                name = self.fresh(
                    r.choice(["v", "x_", "Abc", "_t", "endx", "if_", "localv"])
                )
                if r.random() < 0.6:
                    init = self.expr(t, sc, 3, typed=True)
                    out.append(
                        f"local {name}{self.ws(False)}:{self.ws(False)}{t} ={self.ws()}{init}"
                    )
                else:
                    init = self.expr(t, sc, 3, typed=False)
                    out.append(f"local {name} = {init}")
                sc.frames[-1].append((name, t, True))
            elif pick < 0.5:
                targets = [(n, t) for n, t, m in sc.all() if m and n not in self.fixed]
                if targets:
                    name, t = r.choice(targets)
                    out.append(f"{name} = " + self.expr(t, sc, 3, typed=True))
            elif pick < 0.6:
                result_type = r.choice([I32, I64, BOOL, None])
                c = self.call(result_type, sc, 3)
                if c is not None:
                    out.append(c)
            elif pick < 0.8 and depth > 0:
                text = f"if {self.boolean(sc, 2)} then " + self.body(
                    sc, depth, result, loops
                )
                for _ in range(r.choice([0, 0, 1, 2])):
                    text += f" elseif {self.boolean(sc, 2)} then " + self.body(
                        sc, depth, result, loops
                    )
                if r.random() < 0.5:
                    text += " else " + self.body(sc, depth, result, loops)
                out.append(text + " end")
            elif depth > 0 and len(sc.all()) < 60:
                counter = self.fresh("c")
                limit = r.randint(0, 5)
                out.append(f"local {counter}: i64 = 0")
                sc.frames[-1].append((counter, I64, True))
                self.fixed.add(counter)
                inner = self.body(sc, depth, result, loops + 1)
                out.append(
                    f"while {counter} < {limit} do {counter} = {counter} + 1 {inner} end"
                )
        if must_return:
            out.append(self.ret(sc, result))
        elif loops and r.random() < 0.15:
            out.append("break")
        elif r.random() < 0.15:
            out.append(self.ret(sc, result))
        sc.frames.pop()
        return out

    def body(self, sc: Scope, depth: int, result: str | None, loops: int) -> str:
        return self.ws().join(self.block(sc, depth - 1, result, loops, False))

    def ret(self, sc: Scope, result: str | None) -> str:
        if result is None:
            return "return"
        return "return " + self.expr(result, sc, 3, typed=True)

    def program(self) -> str:
        r = self.r
        self.funcs = []
        count = r.randint(0, 5)
        for i in range(count):
            params = [self.any_type() for _ in range(r.randint(0, 6))]
            result = r.choice([I32, I64, BOOL, None])
            self.funcs.append((f"f{i}_", params, result))
        texts: list[str] = []
        for i, (name, params, result) in enumerate(self.funcs):
            self.callable = list(range(i + 1, count))
            texts.append(self.function(name, params, result))
        self.callable = list(range(count))
        extra = ""
        if r.random() < 0.3:
            extra = (
                f"systems function rec(n: i64, acc: i64): i64 if n <= 0 then return acc end "
                f"return rec(n - 1, acc +% n * {r.choice(['3', '-5', '1000000007'])}) end\n"
                "systems function even(n: i32): bool if n == 0 then return true end "
                "return odd(n - 1) end\n"
                "systems function odd(n: i32): bool if n == 0 then return false end "
                "return even(n - 1) end\n"
            )
            n = r.randint(0, 60)
            main_extra = f"local r_ = rec({n}, 1) local e_ = even({n % 40}) "
        else:
            main_extra = ""
        main = self.function("main", [], I32, prefix=main_extra)
        texts.append(main)
        r.shuffle(texts)
        return extra + "\n".join(texts) + r.choice(["", "\n", " -- tail", "\n\n"])

    def function(
        self, name: str, params: list[str], result: str | None, prefix: str = ""
    ) -> str:
        sc = Scope()
        self.fixed = set()
        decl = []
        for t in params:
            p = self.fresh("p")
            decl.append(f"{p}: {t}")
            sc.frames[0].append((p, t, False))
        if prefix:
            sc.frames[0].append(("r_", I64, True))
            sc.frames[0].append(("e_", BOOL, True))
        body = self.block(sc, 3, result, 0, must_return=result is not None)
        head = f"systems function {name}({', '.join(decl)})"
        if result is not None:
            head += f": {result}"
        return head + "\n" + prefix + self.ws().join(body) + "\nend"


def mutate(rng: random.Random, src: bytes) -> bytes:
    b = bytearray(src)
    for _ in range(rng.randint(1, 3)):
        op = rng.random()
        pos = rng.randrange(len(b) + 1)
        if op < 0.3 and b:
            del b[min(pos, len(b) - 1)]
        elif op < 0.6:
            b[pos:pos] = rng.choice(
                [
                    b"-",
                    b"(",
                    b")",
                    b"=",
                    b"<",
                    b"~",
                    b" ",
                    b"\n",
                    b"0",
                    b"9",
                    b"end",
                    b"else",
                    b"return 1",
                    b"local q: i32 = 1",
                    b"--",
                    b"\x00",
                    b"\xff",
                    b"if",
                    b"then",
                    b"*",
                    b"+",
                    b"//",
                    b"%",
                    b"<<",
                    b"and",
                    b"not ",
                    b"0x",
                    b"i64(",
                    b",",
                    b"break",
                    b"elseif",
                    b"true",
                    b"%",
                    b">>",
                    b"systems function g(): i32 return 1 end ",
                    b"main",
                    b"rec(1, 2)",
                ]
            )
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


def functions(n: int) -> bytes:
    decls = "".join(
        f"systems function g{i}(): i32 return {i % 7} end\n" for i in range(n - 1)
    )
    return (decls + PREFIX + "return g0() + g1()\nend\n").encode()


MIN32, MIN64 = "-2147483648", "-9223372036854775808"
SIX = "a: i64, b: i64, c: i64, d: i64, e: i64, f: i64"
CASES: dict[str, bytes] = {
    # S1 behaviour that S2 keeps.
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
    "leading zeros": body("return 000000000000000000000002147483647"),
    "trap after comment": body(
        "local a: i32 = 2147483647 -- x\n return a -- y\n + -- z\n 1"
    ),
    "trap in condition": body("if 2147483647 + 1 > 0 then return 1 end return 0"),
    "trap order": body("return (2147483647 + 1) * (2147483647 * 2)"),
    "long comment": body("return 1 --[[ x ]]"),
    "long comment eq": body("return 1 --[==[ x ]==]"),
    "not long comment": body("return 1 --[==x"),
    "cr ends comment": b"systems function main(): i32 return 1 -- c\rend",
    "nul in code": body("return 1\x00"),
    "nbsp": body("return\xa01"),
    "vt ff ws": body("return\x0b\x0c1"),
    "empty while": body("while 0 > 1 do end return 0"),
    "else after while": body("while 0 > 1 do else end return 0"),
    "return then stmt": body("if 1 == 1 then return 7 local x: i32 = 1 end return 0"),
    "redeclare after block": body(
        "if 1 < 2 then local b: i32 = 1 end local b: i32 = 2 return b"
    ),
    "shadow": body("local a: i32 = 1 if 1 < 2 then local a: i32 = 2 end return a"),
    "self init": body("local x: i32 = x return 0"),
    "keyword case": body("Local x: i32 = 1 return 0"),
    "reserved local": body("local nil: i32 = 1 return 0"),
    "main as local": body("local main: i32 = 9 return main"),
    "return paren": body("return(5)"),
    "literal then ident": body("return 1x"),
    "float": body("return 1.5"),
    "chained compare": body("if 1 < 2 < 3 then return 1 end return 0"),
    "single equals": body("if 1 = 1 then return 1 end return 0"),
    "extra end": body("return 1\nend"),
    "trailing tokens": PREFIX.encode() + b"return 1 end x",
    "no final return": body("if 1 < 2 then return 1 end"),
    "missing signature": b"function main(): i32 return 0 end",
    "glued signature": b"systemsfunction main(): i32 return 0 end",
    "spaced signature": b"systems  function\tmain ( ) : i32 return 0 end",
    "semicolon": body("local x: i32 = 1; return x"),
    "empty": b"",
    "only signature": PREFIX.encode(),
    # Literals and typing.
    "hex": body("return 0x10 + 0X0f"),
    "hex empty": body("return 0x"),
    "hex bad digit": body("return 0x1g"),
    "hex too big i32": body("return 0x80000000"),
    "hex neg min": body("return -0x80000000"),
    "i64 max": body(
        "local x: i64 = 9223372036854775807 return i32(x // 4294967296 // 4294967296)"
    ),
    "i64 min": body(f"local x: i64 = {MIN64} return i32(x >> 63)"),
    "i64 too big": body("local x: i64 = 9223372036854775808 return 0"),
    "default i64": body("local x = 2147483647 + 1 return i32(x - 2147483600)"),
    "literal left of compare": body(
        "local x: i32 = 5 if 1 < x then return 1 end return 0"
    ),
    "literal right of compare": body(
        "local x: i32 = 5 if x > 1 then return 1 end return 0"
    ),
    "literals compare": body("local b: bool = 1 < 2 if b then return 1 end return 0"),
    "int condition": body("local x: i32 = 1 if x then return 1 end return 0"),
    "bool arithmetic": body("local b = true return i32(b + 1)"),
    "mixed types": body("local a: i32 = 1 local b: i64 = 2 return a + b"),
    "bool literal int": body("local x: i32 = true return 0"),
    "bool order": body("if true < false then return 1 end return 0"),
    "bool equality": body("if (1 < 2) == true then return 3 end return 0"),
    "not binds tight": body("if not 1 < 2 then return 1 end return 0"),
    "not paren": body("if not (1 > 2) then return 4 end return 0"),
    "divide slash": body("return 7 / 2"),
    # Operators and traps.
    "floor div": body("return (-7 // 2) * 10 + (7 // -2)"),
    "floor mod": body("return (-7 % 3) * 10 + (7 % -3) + 100"),
    "quot rem": body("return quot(-7, 3) * 10 + rem(-7, 3)"),
    "min div -1 i32": body(f"local m: i32 = {MIN32} return m // -1"),
    "min mod -1 i32": body(f"local m: i32 = {MIN32} return m % -1"),
    "min quot -1 i32": body(f"local m: i32 = {MIN32} return quot(m, -1)"),
    "min rem -1 i32": body(f"local m: i32 = {MIN32} return rem(m, -1)"),
    "min div -1 i64": body(f"local m: i64 = {MIN64} return i32(m // -1)"),
    "min mod -1 i64": body(f"local m: i64 = {MIN64} return i32(m % -1)"),
    "min quot -1 i64": body(f"local m: i64 = {MIN64} return i32(quot(m, -1))"),
    "min rem -1 i64": body(f"local m: i64 = {MIN64} return i32(rem(m, -1))"),
    "div zero": body("local z: i32 = 0 return 1 // z"),
    "mod zero": body("local z: i64 = 0 return i32(1 % z)"),
    "quot zero": body("return quot(1, 0)"),
    "rem zero": body("return rem(1, 0)"),
    "i64 add overflow": body("local x: i64 = 9223372036854775807 return i32(x + 1)"),
    "i64 mul overflow": body("local x: i64 = 3037000500 return i32(x * x)"),
    "i64 neg overflow": body(f"local x: i64 = {MIN64} return i32(-x)"),
    "wrapping": body("local x: i32 = 2147483647 return (x +% 1) // 16777216"),
    "wrapping i64": body(f"local x: i64 = {MIN64} return i32((x -% 1) >> 56)"),
    "wrapping mul": body("return 65537 *% 65537"),
    "bitwise": body("return (0x0f0 & 0x3c) | (5 ~ 3) | ~-256"),
    "shift 31": body("return 1 << 31 >> 31"),
    "shift 32": body("return 1 << 32"),
    "shift -1": body("return 1 >> -1"),
    "shift i64 63": body("local x: i64 = 1 return i32((x << 63) >> 62)"),
    "shift i64 64": body("local x: i64 = 1 return i32(x << 64)"),
    "shift count i32": body("local n: i32 = 4 return 1 << n"),
    "shift big count": body("local n: i64 = 4294967300 return 1 << n"),
    "conversion i32": body("return i32(2147483648)"),
    "conversion ok": body("return i32(-2147483648)"),
    "conversion bool": body("return i32(true)"),
    "tilde equals": body("if 1 ~= 2 then return 1 end return 0"),
    "tilde xor": body("return 6 ~ 3"),
    "short circuit and": body(
        "local z: i32 = 0 if false and 1 // z == 0 then return 1 end return 2"
    ),
    "short circuit or": body(
        "local z: i32 = 0 if true or 1 // z == 0 then return 3 end return 2"
    ),
    "and or chain": body("if 1 > 2 or 2 > 1 and not false then return 5 end return 6"),
    "trap left before right": body("return (2147483647 + 1) // 0"),
    # Functions and calls.
    "forward call": b"systems function main(): i32 return g(4) end\n"
    b"systems function g(x: i32): i32 return x * 10 end",
    "recursion": b"systems function fib(n: i64): i64 if n < 2 then return n end "
    b"return fib(n - 1) + fib(n - 2) end\n"
    b"systems function main(): i32 return i32(fib(20) % 251) end",
    "mutual recursion": b"systems function even(n: i32): bool if n == 0 then return true end "
    b"return odd(n - 1) end\n"
    b"systems function odd(n: i32): bool if n == 0 then return false end "
    b"return even(n - 1) end\n"
    b"systems function main(): i32 if even(180) and odd(77) then return 9 end "
    b"return 1 end",
    "six params": f"systems function s({SIX}): i64 return a*100000 + b*10000 + c*1000 "
    f"+ d*100 + e*10 + f end\nsystems function main(): i32 "
    f"return i32(s(1, 2, 3, 4, 5, 6) % 256) end".encode(),
    "seven params": f"systems function s({SIX}, g: i64): i64 return a end\n"
    f"systems function main(): i32 return 0 end".encode(),
    "args left to right": b"systems function t(a: i32, b: i32): i32 return a end\n"
    b"systems function main(): i32 return t(2147483647 + 1, 1 // 0) end",
    "nested calls odd stack": b"systems function k(a: i64, b: i64, c: i64): i64 return a * b - c end\n"
    b"systems function main(): i32 local x = 1 + (2 * (3 + k(4, k(1, 2, 3), "
    b"5 + k(k(1, 1, 1), 2, 3)))) return i32(x) end",
    "void call": b"systems function v(x: i32) if x > 0 then return end return end\n"
    b"systems function main(): i32 v(1) v(-1) return 7 end",
    "void in expression": b"systems function v() end\n"
    b"systems function main(): i32 local x = v() return 0 end",
    "value call statement": b"systems function g(): i64 return 9 end\n"
    b"systems function main(): i32 g() return 0 end",
    "void falls off": b"systems function v() local x: i32 = 1 end\n"
    b"systems function main(): i32 v() return 3 end",
    "void return value": b"systems function v() return 1 end\n"
    b"systems function main(): i32 return 0 end",
    "bare return in value": b"systems function g(): i32 return end\n"
    b"systems function main(): i32 return 0 end",
    "missing return": b"systems function g(): i32 local x: i32 = 1 end\n"
    b"systems function main(): i32 return 0 end",
    "return only in branches": b"systems function g(b: bool): i32 if b then return 1 else return 2 end end\n"
    b"systems function main(): i32 return g(true) end",
    "param assign": b"systems function g(x: i32): i32 x = 2 return x end\n"
    b"systems function main(): i32 return g(1) end",
    "param shadow": b"systems function g(x: i32): i32 local x: i32 = 2 return x end\n"
    b"systems function main(): i32 return g(1) end",
    "duplicate params": b"systems function g(x: i32, x: i64): i32 return 0 end\n"
    b"systems function main(): i32 return 0 end",
    "param named function": b"systems function g(main: i32): i32 return 0 end\n"
    b"systems function main(): i32 return 0 end",
    "local named function": b"systems function g(): i32 return 0 end\n"
    b"systems function main(): i32 local g: i32 = 1 return g end",
    "duplicate function": b"systems function main(): i32 return 0 end\n"
    b"systems function main(): i32 return 1 end",
    "no main": b"systems function g(): i32 return 0 end",
    "main with param": b"systems function main(x: i32): i32 return 0 end",
    "main returns i64": b"systems function main(): i64 return 0 end",
    "unknown function": body("return nope(1)"),
    "wrong arity": b"systems function g(a: i32): i32 return a end\n"
    b"systems function main(): i32 return g(1, 2) end",
    "too few args": b"systems function g(a: i32, b: i32): i32 return a end\n"
    b"systems function main(): i32 return g(1) end",
    "arg type": b"systems function g(a: i64): i64 return a end\n"
    b"systems function main(): i32 local x: i32 = 1 return i32(g(x)) end",
    "function as value": b"systems function g(): i32 return 0 end\n"
    b"systems function main(): i32 local x = g return 0 end",
    "call with space": b"systems function g(): i32 return 6 end\n"
    b"systems function main(): i32 return g () end",
    "reserved function": b"systems function rem(): i32 return 0 end\n"
    b"systems function main(): i32 return 0 end",
    "bool param and result": b"systems function n(b: bool): bool return not b end\n"
    b"systems function main(): i32 if n(false) then return 11 end return 0 end",
    "i32 param upper bits": b"systems function w(a: i32, b: i64): i64 return i64(a) + b end\n"
    b"systems function main(): i32 local x: i64 = -1 "
    b"return i32(w(-5, x) + 100) end",
    # Control flow.
    "elseif chain": body(
        "local x: i32 = 3 if x == 1 then return 10 elseif x == 2 then return 20 "
        "elseif x == 3 then return 30 else return 40 end"
    ),
    "elseif no else": body(
        "local x: i32 = 9 if x == 1 then return 1 elseif x == 2 then return 2 end "
        "return 3"
    ),
    "break": body(
        "local i: i32 = 0 while true do i = i + 1 if i == 12 then break end end return i"
    ),
    "break inner only": body(
        "local n: i32 = 0 local i: i32 = 0 while i < 3 do i = i + 1 "
        "local j: i32 = 0 while true do j = j + 1 n = n + 1 "
        "if j == 4 then break end end end return n"
    ),
    "break outside loop": body("break return 0"),
    "break in if outside loop": body("if true then break end return 0"),
    "break not last": body("while true do break local x: i32 = 1 end return 0"),
    "break as last of while": body(
        "local i: i32 = 0 while true do i = i + 5 break end return i"
    ),
    "while false": body("local i: i32 = 7 while false do i = 0 end return i"),
    "while bool var": body(
        "local go = true local n: i32 = 0 while go do n = n + 1 "
        "go = n < 9 end return n"
    ),
    # Limits.
    "locals 128": body(
        " ".join(f"local v{i}: i32 = {i}" for i in range(128)) + " return v127"
    ),
    "locals 129": body(
        " ".join(f"local v{i}: i32 = {i}" for i in range(129)) + " return 0"
    ),
    "params count to 128": b"systems function g(a: i32, b: i32): i32 "
    + " ".join(f"local v{i}: i32 = a" for i in range(126)).encode()
    + b" return v125 + b end\nsystems function main(): i32 return g(1, 2) end",
    "params count to 129": b"systems function g(a: i32, b: i32): i32 "
    + " ".join(f"local v{i}: i32 = a" for i in range(127)).encode()
    + b" return 0 end\nsystems function main(): i32 return g(1, 2) end",
    "blocks 64": body(nest_blocks(64)),
    "blocks 65": body(nest_blocks(65)),
    "factors 128": body(nest_factors(128)),
    "factors 129": body(nest_factors(129)),
    "negs deep": body(nest_negs(126)),
    "negs too deep": body(nest_negs(130)),
    "functions 4096": functions(4096),
    "functions 4097": functions(4097),
    "long identifier": body(f"local {'a' * 60000}: i32 = 7 return {'a' * 60000}"),
    "size 1048575": body("return 3").ljust(1048575, b" "),
    "size 1048576": body("return 3").ljust(1048576, b" "),
}


def main() -> None:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20261205
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = ROOT / "bootstrap/x86_64/lub0.s"
        subprocess.run(["as", "--64", "-o", work / "lub0.o", source], check=True)
        subprocess.run(["ld", "-o", work / "lub0", work / "lub0.o"], check=True)
        lub0 = work / "lub0"
        failures: list[tuple[str, bytes, Outcome, Outcome]] = []
        for name, src in CASES.items():
            want = reference(src)
            got = compile_and_run(lub0, work, src, execute=want[0] == "run")
            if want[0] in ("loop", "deep"):
                failures.append((name, src[:120], want, ("edge cases must terminate",)))
            elif want != got:
                failures.append((name, src[:120], want, got))
        rng = random.Random(seed)
        gen = Gen(rng)
        ran = compiled = 0
        for i in range(count):
            src = gen.program().encode("latin-1")
            if rng.random() < 0.4:
                src = mutate(rng, src)
            want = reference(src)
            execute = want[0] == "run"
            got = compile_and_run(lub0, work, src, execute)
            if not execute and want[0] != "reject":
                want = ("compiled",)
            ran += execute
            compiled += got[0] != "reject"
            if want != got:
                failures.append((f"generated {i}", src, want, got))
        for name, src, want, got in failures[:10]:
            print(f"MISMATCH {name}: {src[:2000]!r}\n  model {want}\n  lub0  {got}")
        if failures:
            raise SystemExit(f"{len(failures)} mismatches")
        print(
            f"lub0 matches its model: {len(CASES)} edge cases, {count} generated "
            f"programs ({compiled} compiled, {ran} run)"
        )


if __name__ == "__main__":
    main()
