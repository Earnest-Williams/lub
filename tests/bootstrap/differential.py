"""Differential test of the lub0 seed against lub0_model.

Compares acceptance, diagnostics, exit status, standard output and trap
reports for hand-written edge cases, generated S3 programs (statics,
arrays, views, strings and the system built-ins included) and byte-level
mutations of them. Each program reads its standard input from a file, so a
read returns everything it asks for that is left. usage: differential.py
[COUNT] [SEED]
"""

from __future__ import annotations

import random
import subprocess
import sys
import tempfile
from pathlib import Path

from lub0_model import BOOL, CVIEW, I32, I64, U8, USIZE, VIEW, reference

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "systems function main(): i32\n"
DIAGNOSTICS = {
    b"lub0: invalid or unsupported source": "syntax",
    b"lub0: bootstrap limit exceeded": "limit",
}
INTS = (I32, I64)
NUMERIC = (I32, I64, U8, USIZE)
VIEWS = (VIEW, CVIEW)
Outcome = tuple[object, ...]


def diagnostic(stderr: bytes) -> object:
    head, sep, tail = stderr.partition(b" at byte ")
    if sep and tail.endswith(b"\n") and tail[:-1].isdigit() and head in DIAGNOSTICS:
        return DIAGNOSTICS[head]
    return stderr


def compile_and_run(
    lub0: Path, work: Path, src: bytes, execute: bool, stdin: bytes = b""
) -> Outcome:
    c = subprocess.run([str(lub0)], input=src, capture_output=True, timeout=20)
    if c.returncode < 0:
        return ("compiler-crash", c.returncode)
    if c.returncode != 0:
        if c.stdout or c.returncode != 1:
            return ("bad-reject", c.returncode, c.stdout[:16], c.stderr)
        return ("reject", diagnostic(c.stderr))
    if not execute:
        return ("compiled",)
    exe, feed = work / "program", work / "stdin"
    exe.write_bytes(c.stdout)
    exe.chmod(0o700)
    feed.write_bytes(stdin)
    try:
        with feed.open("rb") as source:
            r = subprocess.run([str(exe)], stdin=source, capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        return ("loop",)
    if r.returncode < 0:
        return ("program-crash", r.returncode)
    return ("run", r.returncode, r.stdout, r.stderr)


class Scope:
    def __init__(self) -> None:
        self.frames: list[list[tuple[str, str, bool]]] = [[]]

    def all(self) -> list[tuple[str, str, bool]]:
        return [v for f in self.frames for v in f]

    def of(self, t: str, mutable: bool = False) -> list[str]:
        return [n for n, vt, m in self.all() if vt == t and (m or not mutable)]


class Gen:
    """Random S3 programs that type-check under the subset's rules."""

    def __init__(self, rng: random.Random) -> None:
        self.r = rng
        self.n = 0
        self.funcs: list[tuple[str, list[str], str | None]] = []
        self.callable: list[int] = []
        self.fixed: set[str] = set()
        self.statics: list[tuple[str, str, int | None]] = []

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
            choices = [0, 1, 2, 3, 7, -1, -7, 31, 32, 255, 46341, 2**31 - 1, -(2**31)]
            v = r.choice(
                choices + [r.randint(-100, 100), r.randint(-(2**31), 2**31 - 1)]
            )
        elif t == I64:
            choices = [0, 1, 2, 5, -1, 63, 64, 2**31, 2**63 - 1, -(2**63), 3037000500]
            v = r.choice(
                choices + [r.randint(-100, 100), r.randint(-(2**63), 2**63 - 1)]
            )
        elif t == U8:
            v = r.choice([0, 1, 7, 9, 10, 65, 127, 128, 254, 255, r.randint(0, 255)])
            if r.random() < 0.03:
                return "-0"
        else:
            choices = [0, 1, 2, 3, 8, 255, 256, 2**31, 2**63, 2**64 - 1]
            v = r.choice(choices + [r.randint(0, 40), r.randint(0, 2**64 - 1)])
            if r.random() < 0.03:
                return "- 0"
        if r.random() < 0.15 and v >= 0:
            return hex(v)
        if v < 0:
            return "-" + r.choice(["", " "]) + str(-v)
        return str(v)

    def string(self) -> str:
        r = self.r
        parts = []
        for _ in range(r.randint(0, 8)):
            pick = r.random()
            if pick < 0.6:
                parts.append(r.choice("abcxyz ABC019.,!-#{}[]()\t~`|"))
            elif pick < 0.85:
                parts.append(
                    r.choice(
                        [
                            "\\n",
                            "\\r",
                            "\\t",
                            "\\\\",
                            '\\"',
                            "\\'",
                            "\\x41",
                            "\\x7e",
                            "\\xFf",
                            "\\000",
                            "\\009",
                            "\\065",
                            "\\255",
                            "\\0659",
                            "\\x00",
                        ]
                    )
                )
            else:
                parts.append(chr(r.randint(0x80, 0xFF)))
        return '"' + "".join(parts) + '"'

    def paren(self, s: str) -> str:
        return "(" + s + ")"

    def operand(self, s: str) -> str:
        """Parenthesise composite operands, almost always: an unparenthesised
        one tests precedence and usually fails to type-check."""
        simple = s.replace("_", "").isalnum()
        return s if simple or self.r.random() < 0.03 else self.paren(s)

    def scalars(self, t: str) -> list[str]:
        return [n for n, st, c in self.statics if st == t and c is None]

    def arrays(self, t: str) -> list[tuple[str, int]]:
        return [(n, c) for n, st, c in self.statics if st == t and c is not None]

    def values(self, t: str, sc: Scope) -> list[str]:
        return sc.of(t) + self.scalars(t)

    def call(self, t: str | None, sc: Scope, depth: int) -> str | None:
        options = [i for i in self.callable if self.funcs[i][2] == t]
        if not options:
            return None
        name, params, _ = self.funcs[self.r.choice(options)]
        args = [self.expr(p, sc, depth - 1, typed=True) for p in params]
        return name + "(" + ("," + self.ws(False)).join(args) + ")"

    def index(self, count: int | None, view: str, sc: Scope, depth: int) -> str:
        """An index into an array of count elements, or into the view named;
        usually in bounds, sometimes not."""
        r = self.r
        pick = r.random()
        if count is not None and pick < 0.75:
            k = r.randrange(count)
            return r.choice(
                [str(k), f"usize({k})", f"i32({k})", f"u8({min(k, 255)})", str(k)]
            )
        if count is None and pick < 0.6:
            return r.choice(["0", "1", f"usize(i64(#{view}) - 1)", "i32(0)"])
        if pick < 0.85:
            edge = count if count is not None else f"#{view}"
            return r.choice([str(edge), "-1", "4294967296", "usize(-1 +% 0)"])
        return self.expr(r.choice(NUMERIC), sc, depth - 1, typed=False)

    def element(self, t: str, sc: Scope, depth: int) -> str | None:
        r = self.r
        options: list[tuple[str, int | None]] = list(self.arrays(t))
        if t == U8:
            options += [(v, None) for v in sc.of(VIEW) + sc.of(CVIEW)]
        if not options:
            return None
        name, count = r.choice(options)
        return f"{name}[{self.index(count, name, sc, depth)}]"

    def bounds(self, count: int | None, view: str) -> tuple[str, str]:
        r = self.r
        if count is not None:
            lo = r.randint(0, count)
            hi = r.choice([r.randint(lo, count), count, lo])
            if r.random() < 0.08:
                lo, hi = r.choice([(hi + 1, hi), (0, count + 1), (-1, hi)])
            return str(lo), str(hi)
        n = f"#{view}"
        half = f"usize(i64({n}) // 2)"
        return r.choice(
            [("0", n), ("0", half), (half, n), ("0", "0"), (n, n), ("1", n), ("0", "1")]
        )

    def view(self, t: str, sc: Scope, depth: int, typed: bool) -> str:
        """A view of type t; when typed, a []u8 also serves where a
        []const u8 is expected."""
        r = self.r
        kinds = [t] + ([VIEW] if t == CVIEW and typed else [])
        choices: list[str] = []
        for k in kinds:
            choices += sc.of(k)
        if CVIEW in kinds:
            choices += [self.string()] * 2
            for v in sc.of(CVIEW):
                lo, hi = self.bounds(None, v)
                choices.append(f"{v}:sub({lo}, {hi})")
        if VIEW in kinds:
            for a, count in self.arrays(U8):
                choices.append(f"{a}:view()")
                lo, hi = self.bounds(count, a)
                choices.append(f"{a}{self.ws(False)}:{self.ws(False)}sub({lo},{hi})")
            for v in sc.of(VIEW):
                lo, hi = self.bounds(None, v)
                choices.append(f"{v}:sub({lo}, {hi})")
        if depth > 0 and r.random() < 0.15:
            c = self.call(r.choice(kinds), sc, depth)
            if c is not None:
                return c
        return r.choice(choices)

    def unsigned(self, t: str, sc: Scope, depth: int, typed: bool) -> str:
        r = self.r
        if depth <= 0 or r.random() < 0.35:
            choices = ["conv"] + ["var"] * bool(self.values(t, sc)) + ["lit"] * typed
            if t == U8 and self.element(U8, sc, depth) is not None:
                choices.append("elem")
            if t == USIZE:
                choices.append("len")
            kind = r.choice(choices)
            if kind == "lit":
                return self.literal(t)
            if kind == "var":
                return r.choice(self.values(t, sc))
            if kind == "elem":
                e = self.element(U8, sc, depth)
                assert e is not None
                return e
            if kind == "len":
                names = [a for a, _ in self.arrays(U8) + self.arrays(I32)]
                names += sc.of(VIEW) + sc.of(CVIEW)
                if names and r.random() < 0.7:
                    return "#" + r.choice(names)
                return "#" + self.paren(self.view(r.choice(VIEWS), sc, 0, False))
            return t + "(" + r.choice(["0", "1", "-3", "255", "256"]) + ")"
        if r.random() < 0.15:
            c = self.call(t, sc, depth)
            if c is not None:
                return c
        other = r.choice(NUMERIC)
        return t + "(" + self.expr(other, sc, depth - 1, typed=False) + ")"

    def expr(self, t: str, sc: Scope, depth: int, typed: bool) -> str:
        r = self.r
        if t == BOOL:
            return self.boolean(sc, depth)
        if t in VIEWS:
            return self.view(t, sc, depth, typed)
        if t in (U8, USIZE):
            return self.unsigned(t, sc, depth, typed)
        names = self.values(t, sc)
        leaf = depth <= 0 or r.random() < 0.25
        if leaf:
            choices: list[str] = []
            if typed or t == I64:
                choices.append("lit")
            if names:
                choices.append("var")
            if self.arrays(t):
                choices.append("elem")
            choices.append("conv")
            kind = r.choice(choices)
            if kind == "lit":
                return self.literal(t)
            if kind == "var":
                return r.choice(names)
            if kind == "elem":
                e = self.element(t, sc, depth)
                assert e is not None
                return e
            return t + "(" + r.choice(["0", "1", "-3", "2147483647"]) + ")"
        pick = r.random()
        if pick < 0.12:
            c = self.call(t, sc, depth)
            if c is not None:
                return c
        if pick < 0.2:
            other = r.choice(NUMERIC)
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
            other = r.choice(NUMERIC)
            if r.random() < 0.7:
                count = str(r.choice([0, 1, 2, 3, 7, 15, 31, 0, 1, 4, 32, 64, -1]))
                if other == I32 or (other in (U8, USIZE) and count != "-1"):
                    count = other + "(" + count + ")"
            else:
                count = self.operand(self.expr(other, sc, depth - 1, typed=False))
            return f"{left} {r.choice(['<<', '>>'])} {count}"
        op = r.choice(["+", "-", "*", "+%", "-%", "*%", "//", "%", "&", "|", "~"])
        left = self.operand(self.expr(t, sc, depth - 1, typed))
        right = self.operand(self.expr(t, sc, depth - 1, typed=True))
        return f"{left}{self.ws()}{op}{self.ws()}{right}"

    def boolean(self, sc: Scope, depth: int) -> str:
        r = self.r
        names = self.values(BOOL, sc)
        if depth <= 0 or r.random() < 0.2:
            if self.arrays(BOOL) and r.random() < 0.2:
                e = self.element(BOOL, sc, depth)
                assert e is not None
                return e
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
        t = r.choice(NUMERIC + INTS)
        left = self.operand(self.expr(t, sc, depth - 1, typed=False))
        right = self.operand(self.expr(t, sc, depth - 1, typed=True))
        return f"{left}{self.ws()}{r.choice(['<', '<=', '>', '>=', '==', '~='])}{self.ws()}{right}"

    def any_type(self) -> str:
        return self.r.choice([I32, I32, I64, I64, BOOL, U8, USIZE, VIEW, CVIEW])

    def statement(self, sc: Scope, depth: int) -> str | None:
        """One of the S3 statements: element and static stores, transfers."""
        r = self.r
        pick = r.random()
        if pick < 0.35:
            targets: list[tuple[str, str, int | None]] = [
                (a, t, c) for a, t, c in self.statics if c is not None
            ]
            targets += [(v, U8, None) for v in sc.of(VIEW)]
            name, t, count = r.choice(targets)
            index = self.index(count, name, sc, 2)
            return f"{name}{self.ws(False)}[{index}] = {self.expr(t, sc, 2, True)}"
        if pick < 0.5:
            scalars = [(n, t) for n, t, c in self.statics if c is None]
            if scalars:
                name, t = r.choice(scalars)
                return f"{name} = {self.expr(t, sc, 3, typed=True)}"
            return None
        if pick < 0.85:
            fd = r.choice(["1", "1", "2", "i32(1)"])
            text = f"sys_write({fd}, {self.view(CVIEW, sc, 2, typed=True)})"
            if r.random() < 0.3 and len(sc.all()) < 60:
                name = self.fresh("w")
                sc.frames[-1].append((name, I64, True))
                return f"local {name} = {text}"
            return text
        if pick < 0.97:
            return f"sys_read(0, {self.view(VIEW, sc, 1, typed=True)})"
        return (
            f"if {self.boolean(sc, 1)} then sys_exit({self.expr(I32, sc, 1, True)}) end"
        )

    def block(
        self, sc: Scope, depth: int, result: str | None, loops: int, must_return: bool
    ) -> list[str]:
        r = self.r
        sc.frames.append([])
        out: list[str] = []
        for _ in range(r.randint(0, 4)):
            pick = r.random()
            if pick < 0.25 and len(sc.all()) < 60:
                t = self.any_type()
                name = self.fresh(
                    r.choice(["v", "x_", "Abc", "_t", "endx", "if_", "localv", "view"])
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
            elif pick < 0.4:
                targets = [(n, t) for n, t, m in sc.all() if m and n not in self.fixed]
                if targets:
                    name, t = r.choice(targets)
                    out.append(f"{name} = " + self.expr(t, sc, 3, typed=True))
            elif pick < 0.5:
                result_type = r.choice([I32, I64, BOOL, U8, USIZE, VIEW, CVIEW, None])
                c = self.call(result_type, sc, 3)
                if c is not None:
                    out.append(c)
            elif pick < 0.65:
                text = self.statement(sc, 3)
                if text is not None:
                    out.append(text)
            elif pick < 0.82 and depth > 0:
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

    def static(self, name: str, t: str, count: int | None) -> str:
        r = self.r
        head = f"systems static {name}{self.ws(False)}:{self.ws(False)}"
        if count is not None:
            inner = r.choice(["", " "]) + str(count) + r.choice(["", " "])
            return head + f"[{inner}]{t} = {{{self.ws(False)}..zero{self.ws(False)}}}"
        if t == BOOL:
            return head + f"{t} = {r.choice(['true', 'false'])}"
        return head + f"{t} ={self.ws()}{self.literal(t)}"

    def params(self) -> list[str]:
        out: list[str] = []
        words = 0
        for _ in range(self.r.randint(0, 6)):
            t = self.any_type()
            size = 2 if t in VIEWS else 1
            if words + size > 6:
                break
            words += size
            out.append(t)
        return out

    def program(self) -> str:
        r = self.r
        self.statics = [(self.fresh("buf"), U8, r.choice([1, 4, 8, 16, 32]))]
        for _ in range(r.randint(0, 5)):
            t = r.choice([I32, I64, BOOL, U8])
            count = r.choice([None, None, 1, 2, 5, 9])
            self.statics.append((self.fresh(r.choice(["s", "arr", "g_"])), t, count))
        self.funcs = []
        count = r.randint(0, 5)
        for i in range(count):
            result = r.choice([I32, I64, BOOL, U8, USIZE, VIEW, CVIEW, None])
            self.funcs.append((f"f{i}_", self.params(), result))
        texts: list[str] = [self.static(*st) for st in self.statics]
        for i, (name, params, result) in enumerate(self.funcs):
            self.callable = list(range(i + 1, count))
            texts.append(self.function(name, params, result))
        self.callable = list(range(count))
        extra = ""
        main_extra = ""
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
        if r.random() < 0.4:
            main_extra += f"local got_ = sys_read(0, {self.statics[0][0]}:view()) "
        main = self.function("main", [], I32, prefix=main_extra)
        texts.append(main)
        r.shuffle(texts)
        return extra + "\n".join(texts) + r.choice(["", "\n", " -- tail", "\n\n"])

    def stdin(self) -> bytes:
        r = self.r
        return bytes(r.randrange(256) for _ in range(r.choice([0, 0, 1, 5, 40])))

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
        if "r_" in prefix:
            sc.frames[0].append(("r_", I64, True))
            sc.frames[0].append(("e_", BOOL, True))
        if "got_" in prefix:
            sc.frames[0].append(("got_", I64, True))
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
                    b'"',
                    b"\\",
                    b"[",
                    b"]",
                    b"#",
                    b":",
                    b"u8",
                    b"usize",
                    b"[]u8",
                    b"const ",
                    b"{..zero}",
                    b":view()",
                    b":sub(0, 1)",
                    b"systems static z: i32 = 1 ",
                    b"systems static za: [3]u8 = {..zero} ",
                    b'sys_write(1, "m") ',
                    b"\\x",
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
    # S3: u8 and usize.
    "u8 max": body("local b: u8 = 255 return i32(b)"),
    "u8 256": body("local b: u8 = 256 return 0"),
    "u8 negative": body("local b: u8 = -1 return 0"),
    "u8 negative zero": body("local b: u8 = -0 return i32(b) + 4"),
    "u8 hex": body("local b: u8 = 0xfF return i32(b)"),
    "u8 bool literal": body("local b: u8 = true return 0"),
    "usize max": body(
        "local n: usize = 18446744073709551615 "
        "if n == 0xFFFFFFFFFFFFFFFF then return 1 end return 0"
    ),
    "usize too big": body("local n: usize = 18446744073709551616 return 0"),
    "usize hex too big": body("local n: usize = 0x10000000000000000 return 0"),
    "usize hex leading zeros": body(
        "local n: usize = 0x00000000000000000001 return i32(n)"
    ),
    "usize negative": body("local n: usize = -1 return 0"),
    "usize negative zero": body("local n: usize = - 0 return i32(n)"),
    "untyped literal is i64": body("local n = 255 local b: u8 = n return 0"),
    "u8 add": body("local b: u8 = 1 return i32(b + b)"),
    "u8 wrapping add": body("local b: u8 = 1 return i32(b +% b)"),
    "u8 bitand": body("local b: u8 = 1 return i32(b & b)"),
    "usize add": body("local n: usize = 1 return i32(n + 1)"),
    "usize shift": body("local n: usize = 1 return i32(n << 1)"),
    "u8 negate": body("local b: u8 = 1 return i32(-b)"),
    "u8 bnot": body("local b: u8 = 1 return i32(~b)"),
    "u8 quot": body("local b: u8 = 4 return i32(quot(b, b))"),
    "u8 order": body(
        "local a: u8 = 200 local b: u8 = 100 "
        "if a > b and b < a and a >= b and b <= a and not (a < b) then return 1 end "
        "return 0"
    ),
    "usize order": body(
        "local a: usize = 0x8000000000000000 local b: usize = 1 "
        "if a > b and b < a and a >= b and b <= a then return 1 end return 0"
    ),
    "usize equality high bits": body(
        "local a: usize = 0xFFFFFFFF00000000 local b: usize = 0 "
        "if a == b then return 1 end if a ~= b then return 2 end return 3"
    ),
    "u8 equals i32": body(
        "local a: u8 = 1 local b: i32 = 1 if a == b then return 1 end return 0"
    ),
    "u8 compare literal": body("local a: u8 = 9 if 10 > a then return 1 end return 0"),
    "u8 shift count": body("local c: u8 = 3 return 1 << c"),
    "usize shift count": body("local c: usize = 3 return 1 << c"),
    "usize huge shift count": body("local c: usize = 0x8000000000000000 return 1 << c"),
    "i64 shift by u8 63": body(
        "local c: u8 = 63 local x: i64 = 1 return i32((x << c) >> 62)"
    ),
    "u8 param and result": b"systems function inc(b: u8): u8 return u8(i32(b) + 1) end\n"
    b"systems function main(): i32 return i32(inc(254)) + i32(inc(inc(0))) end",
    "u8 result overflow": b"systems function inc(b: u8): u8 return u8(i32(b) + 1) end\n"
    b"systems function main(): i32 return i32(inc(255)) end",
    "usize param": b"systems function half(n: usize): usize return usize(i64(n) // 2) end\n"
    b"systems function main(): i32 return i32(half(200)) end",
    # Conversions among all integer types.
    "i32 from usize": body("local n: usize = 2147483647 return i32(n) - 2147483600"),
    "i32 from usize big": body("local n: usize = 2147483648 return i32(n)"),
    "i32 from usize top": body("local n: usize = 0xFFFFFFFFFFFFFFFF return i32(n)"),
    "i64 from usize": body(
        "local n: usize = 0x7FFFFFFFFFFFFFFF return i32(i64(n) >> 56)"
    ),
    "i64 from usize top": body(
        "local n: usize = 0x8000000000000000 return i32(i64(n))"
    ),
    "i64 from u8": body("local b: u8 = 255 return i32(i64(b) + 1)"),
    "u8 from i32 neg": body("local x: i32 = -1 return i32(u8(x))"),
    "u8 from i32 256": body("local x: i32 = 256 return i32(u8(x))"),
    "u8 from i32 255": body("local x: i32 = 255 return i32(u8(x))"),
    "u8 from i64 big": body("return i32(u8(4294967296))"),
    "u8 from i64 neg": body("return i32(u8(-1))"),
    "u8 from usize": body("local n: usize = 0x1000000000000000 return i32(u8(n))"),
    "u8 from usize ok": body("local n: usize = 77 return i32(u8(n))"),
    "u8 from u8": body("local b: u8 = 7 return i32(u8(b))"),
    "usize from i32 neg": body("local x: i32 = -1 return i32(usize(x))"),
    "usize from i32": body(
        "local x: i32 = 2147483647 return i32(usize(x) == 2147483647)"
    ),
    "usize from i64 neg": body("return i32(usize(-1))"),
    "usize from i64 min": body(f"local x: i64 = {MIN64} return i32(usize(x))"),
    "usize from u8": body("local b: u8 = 200 return i32(usize(b))"),
    "u8 from bool": body("return i32(u8(true))"),
    "usize from view": body('return i32(usize("ab"))'),
    "i32 narrowed then widened": body(
        "local x: i64 = -5 local y = i64(i32(x)) return i32(y + 10)"
    ),
    "narrowed i32 as usize": body("local x: i64 = -5 return i32(usize(i32(x)))"),
    # Statics.
    "static scalar": b"systems static count: i64 = 40\n"
    b"systems function bump() count = count + 1 end\n"
    b"systems function main(): i32 bump() bump() return i32(count) end",
    "static inits": b"systems static a: i32 = -5\nsystems static b: i64 = 81985529216486895\n"
    b"systems static c: i64 = -2\nsystems static d: bool = true\n"
    b"systems static e: u8 = 255\nsystems static f: i64 = 0x7FFFFFFF\n"
    b"systems static g: i64 = -2147483648\nsystems static h: i64 = 2147483648\n"
    b"systems function main(): i32 if d and b == 81985529216486895 and c == -2 "
    b"and f == 2147483647 and g == -2147483648 and h == 2147483648 "
    b"then return a + i32(e) end return 0 end",
    "static i32 min": b"systems static a: i32 = -2147483648\n"
    b"systems function main(): i32 if a == -2147483648 then return 1 end return 0 end",
    "static i32 too small": b"systems static a: i32 = -2147483649\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static zero": b"systems static z: i64 = 0\nsystems static y: bool = false\n"
    + PREFIX.encode()
    + b"if y then return 1 end return i32(z) + 3 end",
    "static forward": PREFIX.encode() + b"later = later + 2 return later end\n"
    b"systems static later: i32 = 5",
    "static spaced": b"systems   static\tq : i64 =\n- 7\n"
    + PREFIX.encode()
    + b"return i32(q) + 10 end",
    "static hex": b"systems static q: u8 = 0x80\n"
    + PREFIX.encode()
    + b"return i32(q) end",
    "static negative zero u8": b"systems static q: u8 = -0\n"
    + PREFIX.encode()
    + b"return i32(q) end",
    "static negative u8": b"systems static q: u8 = -1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static u8 256": b"systems static q: u8 = 256\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static usize": b"systems static q: usize = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static view": b"systems static q: []u8 = 1\n" + PREFIX.encode() + b"return 0 end",
    "static expression": b"systems static q: i32 = 1 + 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static paren": b"systems static q: i32 = (1)\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static bool int": b"systems static q: bool = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static no init": b"systems static q: i32\n" + PREFIX.encode() + b"return 0 end",
    "static duplicate": b"systems static q: i32 = 1\nsystems static q: i64 = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static then function": b"systems static g: i32 = 1\n"
    b"systems function g(): i32 return 0 end\n" + PREFIX.encode() + b"return 0 end",
    "function then static": b"systems function g(): i32 return 0 end\n"
    b"systems static g: i32 = 1\n" + PREFIX.encode() + b"return 0 end",
    "static named main": b"systems static main: i32 = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static local clash": b"systems static q: i32 = 1\n"
    + PREFIX.encode()
    + b"local q: i32 = 2 return q end",
    "static param clash": b"systems static q: i32 = 1\n"
    b"systems function g(q: i32): i32 return q end\n"
    + PREFIX.encode()
    + b"return g(1) end",
    "static reserved": b"systems static end: i32 = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static builtin name": b"systems static sys_exit: i32 = 1\n"
    + PREFIX.encode()
    + b"return 0 end",
    "static in body": PREFIX.encode() + b"systems static q: i32 = 1 return 0 end",
    "static glued": b"systems staticq: i32 = 1\n" + PREFIX.encode() + b"return 0 end",
    "static bool assign": b"systems static f: bool = false\n"
    + PREFIX.encode()
    + b"f = 1 < 2 if f then return 6 end return 0 end",
    "static wrong type assign": b"systems static f: u8 = 0\n"
    + PREFIX.encode()
    + b"local x: i32 = 1 f = x return 0 end",
    "statics 4096": "".join(
        f"systems static s{i}: u8 = 1\n" for i in range(4096)
    ).encode()
    + PREFIX.encode()
    + b"return i32(s4095) end",
    "statics 4097": "".join(
        f"systems static s{i}: u8 = 1\n" for i in range(4097)
    ).encode()
    + PREFIX.encode()
    + b"return 0 end",
    # Arrays.
    "array zeroed": b"systems static a: [3]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(a[0] + a[2]) + 5 end",
    "array spaced": b"systems static a : [ 3 ] i32 = { .. zero }\n"
    + PREFIX.encode()
    + b"a[2] = -4 return a[2] + 9 end",
    "array element types": b"systems static a: [4]i32 = {..zero}\n"
    b"systems static b: [4]i64 = {..zero}\nsystems static c: [4]bool = {..zero}\n"
    b"systems static d: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"a[3] = -2147483648 b[3] = -81985529216486895 c[3] = true d[3] = 255 "
    b"a[0] = 1 b[0] = 2 d[0] = 3 "
    b"if a[3] == -2147483648 and b[3] == -81985529216486895 and c[3] and not c[2] "
    b"then return i32(d[3]) - a[0] - i32(b[0]) - i32(d[0]) end return 0 end",
    "array count 0": b"systems static a: [0]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array count hex": b"systems static a: [0x4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array count glued": b"systems static a: [4x]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array count empty": b"systems static a: []u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array count too big": b"systems static a: [2147483648]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array count past data": b"systems static a: [2147483647]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array 1 GiB": b"systems static a: [1073741824]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"a[1073741823] = 7 if #a == 1073741824 then return i32(a[1073741823]) end "
    b"return 0 end",
    "array 1 GiB + 1": b"systems static a: [1073741825]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "data limit with alignment": b"systems static b: u8 = 1\n"
    b"systems static a: [134217728]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "data limit exact": b"systems static a: [134217728]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"a[134217727] = -1 return i32(a[134217727]) + 2 end",
    "array usize": b"systems static a: [4]usize = {..zero}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array init one": b"systems static a: [4]u8 = {..one}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array init list": b"systems static a: [4]u8 = {0}\n"
    + PREFIX.encode()
    + b"return 0 end",
    "array as value": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local x = a return 0 end",
    "array returned": b"systems static a: [4]u8 = {..zero}\n"
    b"systems function g(): []u8 return a end\n" + PREFIX.encode() + b"return 0 end",
    "array assigned": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"a = 1 return 0 end",
    "array compared": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"if a == a then return 1 end return 0 end",
    "array length": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(#a) * 10 + i32(#(a)) + i32(# a) end",
    "length of scalar": b"systems static a: i32 = 1\n"
    + PREFIX.encode()
    + b"return i32(#a) end",
    "length of length": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(##a) end",
    "length is usize": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local n: i64 = #a return 0 end",
    "index at length": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(a[4]) end",
    "index negative": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(a[-1]) end",
    "index i32 negative": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"local x: i64 = -1 return a[i32(x)] end",
    "index narrowed i32": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"local x: i64 = -1 a[3] = 9 return a[i32(x) + 4] end",
    "index 2^32": b"systems static a: [4]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(a[4294967296]) end",
    "index u8": b"systems static a: [4]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"local k: u8 = 3 a[k] = 6 return i32(a[u8(3)]) end",
    "index usize": b"systems static a: [4]bool = {..zero}\n"
    + PREFIX.encode()
    + b"local k: usize = 2 a[k] = true if a[2] then return 1 end return 0 end",
    "index bool": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(a[true]) end",
    "index scalar static": b"systems static a: u8 = 1\n"
    + PREFIX.encode()
    + b"return i32(a[0]) end",
    "index unknown": body("return i32(nope[0])"),
    "store unknown": body("nope[0] = 1 return 0"),
    "store index before value": b"systems static a: [4]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"local z: i64 = 0 a[5] = 1 // z return 0 end",
    "store value trap": b"systems static a: [4]i64 = {..zero}\n"
    + PREFIX.encode()
    + b"local z: i64 = 0 a[1] = 1 // z return 0 end",
    "store wrong type": b"systems static a: [2]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"a[0] = true return 0 end",
    "store i64 into i32 array": b"systems static a: [2]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"local x: i64 = 1 a[0] = x return 0 end",
    "index expression trap": b"systems static a: [2]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"return a[2147483647 + 1] end",
    # Views.
    "view of u8 array": b"systems static buf: [8]u8 = {..zero}\n"
    b"systems function fill(v: []u8, b: u8) local i: usize = 0 "
    b"while i < #v do v[i] = b i = usize(i64(i) + 1) end end\n"
    + PREFIX.encode()
    + b"fill(buf:sub(2, 5), 9) local w: []u8 = buf:view() "
    b"return i32(w[2]) + i32(w[4]) * 10 + i32(w[5]) * 100 end",
    "view of i32 array": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() return 0 end",
    "sub of i32 array": b"systems static a: [4]i32 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(0, 1) return 0 end",
    "view of view": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() local w = v:view() return 0 end",
    "view with argument": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view(1) return 0 end",
    "unknown method": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:len() return 0 end",
    "method of scalar": b"systems static a: u8 = 1\n"
    + PREFIX.encode()
    + b"local v = a:view() return 0 end",
    "method spaced": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a : sub ( 1 , 3 ) return i32(#v) end",
    "method statement": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"a:view() return 0 end",
    "sub nested": b"systems static a: [10]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(2, 9) local w = v:sub(3, 5) w[1] = 42 "
    b"return i32(a[6]) + i32(#w) * 100 end",
    "sub empty": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(4, 4) return i32(#v) + 1 end",
    "sub hi past end": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(0, 5) return 0 end",
    "sub lo past hi": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(3, 2) return 0 end",
    "sub negative lo": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(-1, 2) return 0 end",
    "sub view past end": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(1, 3) local w = v:sub(0, 3) return 0 end",
    "sub view lo past hi": PREFIX.encode()
    + b'local v = "abc" local w = v:sub(2, 1) return 0 end',
    "sub bool bound": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:sub(0, true) return 0 end",
    "sub bound order": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local z: i64 = 0 local v = a:sub(1 // z, 2147483647 * 2) return 0 end",
    "sub keeps constness": PREFIX.encode()
    + b'local v = "abc" local w = v:sub(1, 2) w[0] = 1 return 0 end',
    "view compared": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() if v == v then return 1 end return 0 end",
    "view arithmetic": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() local w = v + v return 0 end",
    "view as const": b"systems static a: [4]u8 = {..zero}\n"
    b"systems function n(s: []const u8): usize return #s end\n"
    + PREFIX.encode()
    + b'return i32(n(a:view())) + i32(n("xy")) * 10 end',
    "const as view": b"systems function n(s: []u8): usize return #s end\n"
    + PREFIX.encode()
    + b'return i32(n("xy")) end',
    "const local from view": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local c: []const u8 = a:view() c[0] = 1 return 0 end",
    "const local reads view": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local c: []const u8 = a:view() a[1] = 5 return i32(c[1]) end",
    "view local assign": b"systems static a: [6]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() local n: i32 = 0 while #v > 0 do v[0] = u8(n) "
    b"v = v:sub(1, #v) n = n + 1 end return i32(a[5]) * 10 + n end",
    "const local assign view": b"systems static a: [6]u8 = {..zero}\n"
    + PREFIX.encode()
    + b'local c: []const u8 = "abc" c = a:view() return i32(#c) end',
    "view local assign const": b"systems static a: [6]u8 = {..zero}\n"
    + PREFIX.encode()
    + b'local v = a:view() v = "abc" return 0 end',
    "store through view param": b"systems static a: [4]u8 = {..zero}\n"
    b"systems function put(v: []u8) v[0] = 65 end\n"
    + PREFIX.encode()
    + b"put(a:sub(2, 4)) return i32(a[2]) end",
    "assign view param": b"systems function put(v: []u8) v = v end\n"
    + PREFIX.encode()
    + b"return 0 end",
    "store through const param": b"systems function put(v: []const u8) v[0] = 65 end\n"
    + PREFIX.encode()
    + b"return 0 end",
    "store u8 into view wrong type": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local v = a:view() local x: i32 = 1 v[0] = x return 0 end",
    "view result": b"systems static a: [8]u8 = {..zero}\n"
    b"systems function mid(): []u8 return a:sub(2, 6) end\n"
    + PREFIX.encode()
    + b"local v = mid() v[3] = 11 return i32(a[5]) + i32(#mid()) * 100 end",
    "const view result": b'systems function name(): []const u8 return "lub" end\n'
    + PREFIX.encode()
    + b"return i32(name()[0]) end",
    "const result to view": b'systems function name(): []u8 return "lub" end\n'
    + PREFIX.encode()
    + b"return 0 end",
    "length of call": b'systems function name(): []const u8 return "lub0" end\n'
    + PREFIX.encode()
    + b"return i32(#name()) end",
    "view param words": b"systems static a: [9]u8 = {..zero}\n"
    b"systems function f(x: []u8, y: []u8, z: []const u8): i32 "
    b"x[0] = 1 y[0] = 2 return i32(#x) * 100 + i32(#y) * 10 + i32(#z) end\n"
    + PREFIX.encode()
    + b'local r = f(a:sub(0, 3), a:sub(4, 6), "abcd") '
    b"return r - 300 + i32(a[0]) * 1000 + i32(a[4]) * 2000 end",
    "view param words 7": b"systems function f(x: []u8, y: []u8, z: []u8, w: i32) end\n"
    + PREFIX.encode()
    + b"return 0 end",
    "view param after five": b"systems function f(a: i32, b: i32, c: i32, d: i32, "
    b"e: i32, s: []u8) end\n" + PREFIX.encode() + b"return 0 end",
    "mixed param order": b"systems static a: [9]u8 = {..zero}\n"
    b"systems function f(p: i32, s: []const u8, q: i64, t: []u8): i64 "
    b"return i64(p) * 1000 + i64(#s) * 100 + q * 10 + i64(#t) end\n"
    + PREFIX.encode()
    + b'return i32(f(3, "ab", 4, a:sub(0, 5)) - 3000) end',
    "view in block then scalar": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"if true then local v = a:view() v[0] = 3 end "
    b"local x: i64 = -1 local y: i64 = -2 local w = a:view() "
    b"return i32(w[0]) + i32(x) + i32(y) + i32(#w) end",
    "view locals 128": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + " ".join(f"local v{i} = a:sub({i % 4}, 4)" for i in range(128)).encode()
    + b" return i32(#v127) end",
    "view locals 129": b"systems static a: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + " ".join(f"local v{i} = a:view()" for i in range(129)).encode()
    + b" return 0 end",
    "index call result": b"systems static a: [4]u8 = {..zero}\n"
    b"systems function g(): []u8 return a:view() end\n"
    + PREFIX.encode()
    + b"return i32(g()[0]) end",
    "view index at length": PREFIX.encode() + b'local v = "abc" return i32(v[3]) end',
    "view index negative": PREFIX.encode() + b'local v = "abc" return i32(v[-1]) end',
    "view index type": PREFIX.encode()
    + b'local v = "abc" local b: i32 = v[0] return 0 end',
    "view index i32": PREFIX.encode()
    + b'local v = "abc" local k: i32 = 2 return i32(v[k]) end',
    # Strings.
    "string index": PREFIX.encode() + b'local s = "abc" return i32(s[1]) end',
    "string length": PREFIX.encode() + b'return i32(#"hello") end',
    "empty string": PREFIX.encode() + b'local s = "" return i32(#s) + 2 end',
    "string escapes": PREFIX.encode()
    + b'sys_write(1, "\\x41\\65\\t\\\\\\"\\\'\\n\\r\\0\\255\\0659\\xfF\\x00") return 0 end',
    "string raw bytes": PREFIX.encode()
    + b'sys_write(1, "\xe9\x80\xff\t\x01") return 0 end',
    "string bad escape": PREFIX.encode() + b'local s = "\\q" return 0 end',
    "string short hex": PREFIX.encode() + b'local s = "\\x4" return 0 end',
    "string hex at end": PREFIX.encode() + b'local s = "\\x',
    "string escape at end": PREFIX.encode() + b'local s = "\\',
    "string decimal 256": PREFIX.encode() + b'local s = "\\256" return 0 end',
    "string newline": PREFIX.encode() + b'local s = "a\nb" return 0 end',
    "string cr": PREFIX.encode() + b'local s = "a\rb" return 0 end',
    "string escaped newline": PREFIX.encode() + b'local s = "a\\\nb" return 0 end',
    "string unterminated": PREFIX.encode() + b'local s = "abc',
    "string to view": PREFIX.encode() + b'local v: []u8 = "a" return 0 end',
    "string compared": PREFIX.encode()
    + b'if "a" == "a" then return 1 end return 0 end',
    "string statement": PREFIX.encode() + b'"abc" return 0 end',
    "string indexed directly": PREFIX.encode() + b'return i32("abc"[0]) end',
    "string hides function": PREFIX.encode()
    + b'sys_write(1, "systems function main(): i32") return 0 end',
    "string hides static": PREFIX.encode()
    + b'sys_write(1, "x systems static q: i32 = 1") return 0 end\n'
    b"systems static q: i64 = 3",
    "string escaped quote": PREFIX.encode()
    + b'sys_write(1, "a\\"systems function main(): i32 return 0 end") return 0 end',
    "string comment": PREFIX.encode() + b'sys_write(1, "--[[ x") return 0 end',
    "string skim at newline": PREFIX.encode()
    + b'local s = "unterminated\nsystems function g(): i32 return 0 end return 0 end',
    "string skim backslash newline": b'systems function g(): i32 local s = "a\\\n'
    b"systems function h(): i32 return 0 end\n" + PREFIX.encode() + b"return 0 end",
    # Built-ins.
    "write stdout": PREFIX.encode() + b'sys_write(1, "hello\\n") return 0 end',
    "write stderr": PREFIX.encode() + b'sys_write(2, "e") return 1 end',
    "write result": PREFIX.encode()
    + b'local n = sys_write(1, "abc") return i32(n) end',
    "write empty": PREFIX.encode() + b'return i32(sys_write(1, "")) + 5 end',
    "write view": b"systems static a: [3]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"a[0] = 108 a[1] = 117 a[2] = 98 sys_write(1, a:view()) return 0 end",
    "read echo": b"systems static buf: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"local total: i64 = 0 while true do local n = sys_read(0, buf:view()) "
    b"if n <= 0 then break end sys_write(1, buf:sub(0, n)) total = total + n end "
    b"return i32(total) end",
    "read eof": b"systems static buf: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(sys_read(0, buf:view())) + 7 end",
    "read empty view": b"systems static buf: [4]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"return i32(sys_read(0, buf:sub(2, 2))) + 7 end",
    "read into middle": b"systems static buf: [6]u8 = {..zero}\n"
    + PREFIX.encode()
    + b"sys_read(0, buf:sub(1, 4)) sys_write(1, buf:view()) return 0 end",
    "read const": PREFIX.encode() + b'return i32(sys_read(0, "abc")) end',
    "exit": PREFIX.encode() + b"sys_exit(3) return 0 end",
    "exit after write": PREFIX.encode()
    + b'sys_write(1, "out") sys_exit(7) return 0 end',
    "exit wraps": PREFIX.encode() + b"sys_exit(261) return 0 end",
    "exit negative": PREFIX.encode() + b"sys_exit(-1) return 0 end",
    "exit from callee": b"systems function stop() sys_exit(9) end\n"
    + PREFIX.encode()
    + b"stop() return 1 end",
    "exit in expression": PREFIX.encode() + b"local x = sys_exit(1) return 0 end",
    "trap after write": PREFIX.encode()
    + b'sys_write(1, "abc") local z: i32 = 0 return 1 // z end',
    "builtin local": PREFIX.encode() + b"local sys_read: i32 = 1 return 0 end",
    "builtin function": b"systems function sys_write(): i32 return 0 end\n"
    + PREFIX.encode()
    + b"return 0 end",
    "builtin value": PREFIX.encode() + b"local f = sys_read return 0 end",
    "builtin assigned": PREFIX.encode() + b"sys_exit = 1 return 0 end",
    "builtin arity": PREFIX.encode() + b"sys_write(1) return 0 end",
    "builtin fd type": PREFIX.encode()
    + b'local fd: i64 = 1 sys_write(fd, "x") return 0 end',
    "builtin spaced": PREFIX.encode() + b'sys_write ( 1 , "ok" ) return 0 end',
    "builtin-like name": b"systems function sys_writer(): i32 return 4 end\n"
    + PREFIX.encode()
    + b"return sys_writer() end",
}

# Standard input for the edge cases that read it.
INPUTS: dict[str, bytes] = {
    "read echo": b"hello, lub0\n\x00\xff",
    "read into middle": b"xyzzy",
    "read empty view": b"ignored",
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
            feed = INPUTS.get(name, b"")
            want = reference(src, feed)
            got = compile_and_run(lub0, work, src, want[0] == "run", feed)
            if want[0] in ("loop", "deep"):
                failures.append((name, src[:120], want, ("edge cases must terminate",)))
            elif want != got:
                failures.append((name, src[:120], want, got))
        rng = random.Random(seed)
        gen = Gen(rng)
        ran = compiled = 0
        for i in range(count):
            src = gen.program().encode("latin-1")
            feed = gen.stdin()
            if rng.random() < 0.4:
                src = mutate(rng, src)
            want = reference(src, feed)
            execute = want[0] == "run"
            got = compile_and_run(lub0, work, src, execute, feed)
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
