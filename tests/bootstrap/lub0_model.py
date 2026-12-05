"""Reference model of the S2 bootstrap subset (docs/spec/bootstrap-subset.md).

A Python parser, type checker and interpreter written from the
specification, used as a differential oracle for the assembly seed.
reference() returns ("reject", "syntax"|"limit"), ("run", exit_status,
stderr_bytes), ("loop",) when a program exceeds the step budget, or
("deep",) when it recurses deeper than the model follows.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

SOURCE_MAX = 1_048_575
FUNCTIONS_MAX = 4096
SLOTS_MAX = 128
BLOCKS_MAX = 64
DEPTH_MAX = 128
PARAMS_MAX = 6

I32, I64, BOOL = "i32", "i64", "bool"
TYPES = (I32, I64, BOOL)
WIDTH = {I32: 32, I64: 64}
RESERVED = frozenset(
    """and break do else elseif end false for function goto if in local nil
    not or repeat return then true until while continue export type typeof
    systems static struct unsafe as error try defer errdefer
    bool i8 i16 i32 i64 u8 u16 u32 u64 isize usize f32 f64
    quot rem zero size align offset static_assert must bitcast fma view_from
    sys_read sys_write sys_exit""".split()
)
CMPOPS = ("==", "~=", "<=", ">=", "<", ">")
BLOCK_ENDS = ("end", "else", "elseif")


class Reject(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Trap(Exception):
    def __init__(self, check: str, offset: int) -> None:
        super().__init__(check)
        self.check, self.offset = check, offset


class Return(Exception):
    def __init__(self, value: int | bool | None) -> None:
        super().__init__(value)
        self.value = value


class Break(Exception):
    pass


class Deep(Exception):
    pass


def syntax() -> Reject:
    return Reject("syntax")


def is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def is_id(c: str) -> bool:
    return c == "_" or c.isascii() and c.isalnum()


def fits(value: int, t: str) -> bool:
    w = WIDTH[t]
    return -(1 << (w - 1)) <= value < (1 << (w - 1))


def wrap(value: int, t: str) -> int:
    w = WIDTH[t]
    value &= (1 << w) - 1
    return value - (1 << w) if value >> (w - 1) else value


@dataclass
class Node:
    kind: str
    type: str | None = None
    op: str = ""
    off: int = 0
    value: int = 0
    args: list[Node] = field(default_factory=list)
    name: str = ""


@dataclass
class Stmt:
    kind: str
    name: str = ""
    expr: Node | None = None
    body: list[Stmt] = field(default_factory=list)
    arms: list[tuple[Node, list[Stmt]]] = field(default_factory=list)
    other: list[Stmt] | None = None


@dataclass
class Function:
    name: str
    params: list[tuple[str, str]]
    result: str | None
    body: list[Stmt] = field(default_factory=list)


class Parser:
    def __init__(self, src: bytes) -> None:
        if len(src) > SOURCE_MAX:
            raise Reject("limit")
        self.s = src.decode("latin-1")
        self.i = 0
        self.functions: dict[str, Function] = {}
        self.scopes: list[list[tuple[str, str, bool]]] = []
        self.depth = 0
        self.blocks = 0
        self.loops = 0

    # Lexical helpers.
    def at(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if j < len(self.s) else ""

    def skip(self) -> None:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c == " " or "\t" <= c <= "\r":
                self.i += 1
            elif s.startswith("--", self.i):
                j = self.i + 2
                if j < len(s) and s[j] == "[":
                    k = j + 1
                    while k < len(s) and s[k] == "=":
                        k += 1
                    if k < len(s) and s[k] == "[":
                        raise syntax()
                while j < len(s) and s[j] not in "\n\r":
                    j += 1
                self.i = j
            else:
                return

    def peek_word(self) -> str | None:
        self.skip()
        j = self.i
        if j < len(self.s) and is_id(self.s[j]) and not is_digit(self.s[j]):
            while j < len(self.s) and is_id(self.s[j]):
                j += 1
            return self.s[self.i : j]
        return None

    def word(self) -> str:
        w = self.peek_word()
        if w is None:
            raise syntax()
        self.i += len(w)
        return w

    def name(self) -> str:
        w = self.word()
        if w in RESERVED:
            raise syntax()
        return w

    def accept(self, tok: str) -> bool:
        self.skip()
        if not self.s.startswith(tok, self.i):
            return False
        end = self.i + len(tok)
        if is_id(tok[0]) and end < len(self.s) and is_id(self.s[end]):
            return False
        self.i = end
        return True

    def expect(self, tok: str) -> None:
        if not self.accept(tok):
            raise syntax()

    def type_name(self) -> str:
        w = self.word()
        if w not in TYPES:
            raise syntax()
        return w

    # Signatures: a skim over the whole chunk before any body is parsed.
    def prepass(self) -> None:
        s = self.s
        while True:
            self.skip()
            if self.i >= len(s):
                break
            if is_id(s[self.i]):
                j = self.i
                while j < len(s) and is_id(s[j]):
                    j += 1
                word, self.i = s[self.i : j], j
                if word == "systems":
                    self.header(register=True)
            else:
                self.i += 1
        if self.functions.get("main") != Function("main", [], I32):
            raise syntax()
        self.i = 0

    def header(self, register: bool) -> Function:
        self.expect("function")
        name = self.name()
        if register:
            if name in self.functions:
                raise syntax()
            if len(self.functions) >= FUNCTIONS_MAX:
                raise Reject("limit")
        self.expect("(")
        params: list[tuple[str, str]] = []
        if not self.accept(")"):
            while True:
                if len(params) >= PARAMS_MAX:
                    raise syntax()
                pname = self.name()
                self.expect(":")
                params.append((pname, self.type_name()))
                if self.accept(")"):
                    break
                self.expect(",")
        result = self.type_name() if self.accept(":") else None
        f = Function(name, params, result)
        if register:
            self.functions[name] = f
        return f

    # Scopes.
    def visible(self) -> list[tuple[str, str, bool]]:
        return [v for sc in self.scopes for v in sc]

    def bind(self, name: str, t: str, mutable: bool) -> None:
        if name in self.functions or any(v[0] == name for v in self.visible()):
            raise syntax()
        if len(self.visible()) >= SLOTS_MAX:
            raise Reject("limit")
        self.scopes[-1].append((name, t, mutable))

    def find(self, name: str) -> tuple[str, str, bool]:
        for v in self.visible():
            if v[0] == name:
                return v
        raise syntax()

    # Items.
    def chunk(self) -> dict[str, Function]:
        self.prepass()
        while True:
            self.skip()
            if self.i >= len(self.s):
                return self.functions
            self.expect("systems")
            f = self.functions[self.header(register=False).name]
            self.scopes = [[]]
            for pname, ptype in f.params:
                self.bind(pname, ptype, mutable=False)
            f.body = self.statements(f, top=True)
            if f.result is not None and (not f.body or f.body[-1].kind != "return"):
                raise syntax()
            self.expect("end")

    def statements(self, f: Function, top: bool) -> list[Stmt]:
        out: list[Stmt] = []
        while True:
            w = self.peek_word()
            if w in BLOCK_ENDS or w is None:
                return out
            self.i += len(w)
            if w == "return":
                nxt = self.peek_word()
                if nxt in BLOCK_ENDS:
                    if f.result is not None:
                        raise syntax()
                    out.append(Stmt("return"))
                else:
                    if f.result is None:
                        raise syntax()
                    out.append(Stmt("return", expr=self.expr(f.result)))
                self.must_end()
                return out
            if w == "break":
                if self.loops == 0:
                    raise syntax()
                out.append(Stmt("break"))
                self.must_end()
                return out
            if w == "local":
                name = self.name()
                if name in self.functions or any(v[0] == name for v in self.visible()):
                    raise syntax()
                if len(self.visible()) >= SLOTS_MAX:
                    raise Reject("limit")
                declared = self.type_name() if self.accept(":") else None
                self.expect("=")
                e = self.expr(declared)
                assert e.type is not None
                self.scopes[-1].append((name, e.type, True))
                out.append(Stmt("local", name, e))
            elif w == "if":
                arms = [(self.expr(BOOL), self.then_block(f, "then"))]
                other = None
                while True:
                    k = self.word()
                    if k == "elseif":
                        arms.append((self.expr(BOOL), self.then_block(f, "then")))
                    elif k == "else":
                        other = self.block(f)
                        self.expect("end")
                        break
                    elif k == "end":
                        break
                    else:
                        raise syntax()
                out.append(Stmt("if", arms=arms, other=other))
            elif w == "while":
                cond = self.expr(BOOL)
                self.loops += 1
                body = self.then_block(f, "do")
                self.loops -= 1
                self.expect("end")
                out.append(Stmt("while", expr=cond, body=body))
            elif w in RESERVED:
                raise syntax()
            elif self.accept("("):
                if w not in self.functions:
                    raise syntax()
                out.append(Stmt("call", expr=self.call_args(w, 0)))
            else:
                _, t, mutable = self.find(w)
                if not mutable:
                    raise syntax()
                self.expect("=")
                out.append(Stmt("assign", w, self.expr(t)))

    def must_end(self) -> None:
        if self.peek_word() not in BLOCK_ENDS:
            raise syntax()

    def then_block(self, f: Function, keyword: str) -> list[Stmt]:
        self.expect(keyword)
        return self.block(f)

    def block(self, f: Function) -> list[Stmt]:
        self.blocks += 1
        if self.blocks > BLOCKS_MAX:
            raise Reject("limit")
        self.scopes.append([])
        body = self.statements(f, top=False)
        self.scopes.pop()
        self.blocks -= 1
        return body

    # Expressions. Each level returns a node whose type is known.
    def expr(self, expected: str | None) -> Node:
        n = self.p_or(expected)
        if expected is not None and n.type != expected:
            raise syntax()
        return n

    def need(self, n: Node, *types: str) -> None:
        if n.type not in types:
            raise syntax()

    def logic(self, expected: str | None, word: str, sub: str) -> Node:
        step = getattr(self, sub)
        left: Node = step(expected)
        while self.accept(word):
            self.need(left, BOOL)
            right: Node = step(BOOL)
            self.need(right, BOOL)
            left = Node(word, BOOL, args=[left, right])
        return left

    def p_or(self, expected: str | None) -> Node:
        return self.logic(expected, "or", "p_and")

    def p_and(self, expected: str | None) -> Node:
        return self.logic(expected, "and", "p_cmp")

    def p_cmp(self, expected: str | None) -> Node:
        left = self.p_bor(None if expected in (None, BOOL) else expected)
        while True:
            self.skip()
            op = next((o for o in CMPOPS if self.s.startswith(o, self.i)), None)
            if op is None:
                return left
            self.i += len(op)
            if op in ("==", "~="):
                self.need(left, I32, I64, BOOL)
            else:
                self.need(left, I32, I64)
            right = self.p_bor(left.type)
            if right.type != left.type:
                raise syntax()
            left = Node("cmp", BOOL, op, args=[left, right])

    def binary(self, expected: str | None, ops: tuple[str, ...], sub: str) -> Node:
        step = getattr(self, sub)
        left: Node = step(expected)
        while True:
            self.skip()
            op = next((o for o in ops if self.s.startswith(o, self.i)), None)
            if op == "~" and self.at(1) == "=":
                op = None
            if op is None:
                return left
            off = self.i
            self.i += len(op)
            self.need(left, I32, I64)
            shift = op in ("<<", ">>")
            right: Node = step(None if shift else left.type)
            if shift:
                self.need(right, I32, I64)
            elif right.type != left.type:
                raise syntax()
            left = Node("bin", left.type, op, off, args=[left, right])

    def p_bor(self, expected: str | None) -> Node:
        return self.binary(expected, ("|",), "p_bxor")

    def p_bxor(self, expected: str | None) -> Node:
        return self.binary(expected, ("~",), "p_band")

    def p_band(self, expected: str | None) -> Node:
        return self.binary(expected, ("&",), "p_shift")

    def p_shift(self, expected: str | None) -> Node:
        return self.binary(expected, ("<<", ">>"), "p_add")

    def p_add(self, expected: str | None) -> Node:
        return self.binary(expected, ("+%", "-%", "+", "-"), "p_mul")

    def p_mul(self, expected: str | None) -> Node:
        return self.binary(expected, ("*%", "*", "//", "%"), "p_unary")

    def p_unary(self, expected: str | None) -> Node:
        self.depth += 1
        if self.depth > DEPTH_MAX:
            raise Reject("limit")
        self.skip()
        c, off = self.at(), self.i
        if c == "-":
            self.i += 1
            self.skip()
            if is_digit(self.at()):
                n = self.literal(expected, negative=True)
            else:
                inner = self.p_unary(expected)
                self.need(inner, I32, I64)
                n = Node("neg", inner.type, "-", off, args=[inner])
        elif c == "~" and self.at(1) != "=":
            self.i += 1
            inner = self.p_unary(expected)
            self.need(inner, I32, I64)
            n = Node("bnot", inner.type, args=[inner])
        elif self.accept("not"):
            inner = self.p_unary(BOOL)
            self.need(inner, BOOL)
            n = Node("not", BOOL, args=[inner])
        else:
            n = self.primary(expected)
        self.depth -= 1
        return n

    def literal(self, expected: str | None, negative: bool) -> Node:
        s, j = self.s, self.i
        if s.startswith(("0x", "0X"), j):
            k = j + 2
            while k < len(s) and s[k] in "0123456789abcdefABCDEF":
                k += 1
            if k == j + 2:
                raise syntax()
            value = int(s[j + 2 : k], 16)
        else:
            k = j
            while k < len(s) and is_digit(s[k]):
                k += 1
            value = int(s[j:k])
        if k < len(s) and (is_id(s[k]) or s[k] == "."):
            raise syntax()
        self.i = k
        if negative:
            value = -value
        t = I64 if expected is None else expected
        if t == BOOL or not fits(value, t):
            raise syntax()
        return Node("lit", t, value=value)

    def primary(self, expected: str | None) -> Node:
        c, off = self.at(), self.i
        if c == "(":
            self.i += 1
            n = self.p_or(expected)
            self.expect(")")
            return n
        if is_digit(c):
            return self.literal(expected, negative=False)
        w = self.word()
        if w in ("true", "false"):
            return Node("lit", BOOL, value=int(w == "true"))
        if w in (I32, I64):
            self.expect("(")
            inner = self.p_or(None)
            self.need(inner, I32, I64)
            self.expect(")")
            return Node("conv", w, w, off, args=[inner])
        if w in ("quot", "rem"):
            self.expect("(")
            a = self.p_or(expected)
            self.need(a, I32, I64)
            self.expect(",")
            b = self.p_or(a.type)
            if b.type != a.type:
                raise syntax()
            self.expect(")")
            return Node("bin", a.type, w, off, args=[a, b])
        if w in RESERVED:
            raise syntax()
        if self.accept("("):
            f = self.functions.get(w)
            if f is None or f.result is None:
                raise syntax()
            return self.call_args(w, 0)
        _, t, _ = self.find(w)
        return Node("var", t, name=w)

    def call_args(self, name: str, off: int) -> Node:
        f = self.functions[name]
        args: list[Node] = []
        if not self.accept(")"):
            while True:
                if len(args) >= len(f.params):
                    raise syntax()
                args.append(self.expr(f.params[len(args)][1]))
                if self.accept(")"):
                    break
                self.expect(",")
        if len(args) != len(f.params):
            raise syntax()
        return Node("call", f.result, name=name, args=args, off=off)


class Machine:
    def __init__(self, functions: dict[str, Function], budget: int) -> None:
        self.functions = functions
        self.budget = budget
        self.frames = 0

    def tick(self) -> None:
        self.budget -= 1
        if self.budget < 0:
            raise TimeoutError

    def call(self, name: str, args: list[int | bool]) -> int | bool | None:
        f = self.functions[name]
        self.frames += 1
        if self.frames > 200:
            raise Deep
        env: dict[str, int | bool] = {p[0]: a for p, a in zip(f.params, args)}
        try:
            self.block(f.body, env)
            value: int | bool | None = None
        except Return as r:
            value = r.value
        self.frames -= 1
        return value

    def block(self, body: list[Stmt], env: dict[str, int | bool]) -> None:
        for st in body:
            self.tick()
            if st.kind in ("local", "assign"):
                assert st.expr is not None
                env[st.name] = self.ev(st.expr, env)
            elif st.kind == "return":
                raise Return(None if st.expr is None else self.ev(st.expr, env))
            elif st.kind == "break":
                raise Break
            elif st.kind == "call":
                assert st.expr is not None
                self.call(st.expr.name, [self.ev(a, env) for a in st.expr.args])
            elif st.kind == "if":
                for cond, arm in st.arms:
                    if self.ev(cond, env):
                        self.block(arm, env)
                        break
                else:
                    if st.other is not None:
                        self.block(st.other, env)
            elif st.kind == "while":
                assert st.expr is not None
                try:
                    while self.ev(st.expr, env):
                        self.tick()
                        self.block(st.body, env)
                except Break:
                    pass

    def ev(self, n: Node, env: dict[str, int | bool]) -> int | bool:
        k = n.kind
        if k == "lit":
            return bool(n.value) if n.type == BOOL else n.value
        if k == "var":
            return env[n.name]
        if k == "call":
            r = self.call(n.name, [self.ev(a, env) for a in n.args])
            assert r is not None
            return r
        if k == "and":
            return bool(self.ev(n.args[0], env)) and bool(self.ev(n.args[1], env))
        if k == "or":
            return bool(self.ev(n.args[0], env)) or bool(self.ev(n.args[1], env))
        if k == "not":
            return not self.ev(n.args[0], env)
        x = int(self.ev(n.args[0], env))
        t = n.type
        assert t is not None
        if k == "neg":
            return self.check(-x, t, "-", n.off)
        if k == "bnot":
            return ~x
        if k == "conv":
            if not fits(x, n.op):
                raise Trap(f"conversion range '{n.op}'", n.off)
            return x
        y = int(self.ev(n.args[1], env))
        if k == "cmp":
            return {
                "<": x < y,
                "<=": x <= y,
                ">": x > y,
                ">=": x >= y,
                "==": x == y,
                "~=": x != y,
            }[n.op]
        return self.binop(n.op, x, y, t, n.off)

    def check(self, v: int, t: str, op: str, off: int) -> int:
        if not fits(v, t):
            raise Trap(f"{t} overflow '{op}'", off)
        return v

    def binop(self, op: str, x: int, y: int, t: str, off: int) -> int:
        if op in ("+", "-", "*"):
            v = x + y if op == "+" else x - y if op == "-" else x * y
            return self.check(v, t, op, off)
        if op in ("+%", "-%", "*%"):
            v = x + y if op == "+%" else x - y if op == "-%" else x * y
            return wrap(v, t)
        if op in ("//", "%", "quot", "rem"):
            if y == 0:
                raise Trap(f"zero divisor '{op}'", off)
            if op == "//":
                return self.check(x // y, t, op, off)
            if op == "%":
                return x % y
            q = abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)
            self.check(q, t, op, off)
            return q if op == "quot" else x - y * q
        if op in ("<<", ">>"):
            if not 0 <= y < WIDTH[t]:
                raise Trap(f"shift count '{op}'", off)
            return wrap(x << y, t) if op == "<<" else x >> y
        return {"&": x & y, "|": x | y, "~": x ^ y}[op]


def reference(src: bytes, budget: int = 200_000) -> tuple[object, ...]:
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 50_000))
    try:
        functions = Parser(src).chunk()
    except Reject as r:
        return ("reject", r.kind)
    m = Machine(functions, budget)
    try:
        status = m.call("main", [])
    except Trap as t:
        return ("run", 134, f"lub0: {t.check} at byte {t.offset}\n".encode())
    except TimeoutError:
        return ("loop",)
    except Deep:
        return ("deep",)
    assert isinstance(status, int)
    return ("run", status & 0xFF, b"")
