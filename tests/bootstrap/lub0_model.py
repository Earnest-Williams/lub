"""Reference model of the S3 bootstrap subset (docs/spec/bootstrap-subset.md).

A Python parser, type checker and interpreter written from the
specification, used as a differential oracle for the assembly seed.
reference() returns ("reject", "syntax"|"limit"), ("run", exit_status,
stdout_bytes, stderr_bytes), ("loop",) when a program exceeds the step
budget, ("deep",) when it recurses deeper than the model follows, or
("unmodelled",) when it uses a file descriptor or a transfer size that the
model does not simulate.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

SOURCE_MAX = 1_048_575
FUNCTIONS_MAX = 4096
LOCALS_MAX = 128
STATICS_MAX = 4096
DATA_MAX = 1 << 30
BLOCKS_MAX = 64
DEPTH_MAX = 128
PARAMS_MAX = 6
WORDS_MAX = 6
COUNT_MAX = 0x7FFFFFFF
TRANSFER_MAX = 1 << 20
MASK64 = (1 << 64) - 1

I32, I64, BOOL, U8, USIZE = "i32", "i64", "bool", "u8", "usize"
VIEW, CVIEW = "[]u8", "[]const u8"
ARRAY = "array"
TYPES = (I32, I64, BOOL, U8, USIZE)
SIGNED = (I32, I64)
INTEGERS = (I32, I64, U8, USIZE)
EQUATABLE = (I32, I64, BOOL, U8, USIZE)
VIEWS = (VIEW, CVIEW)
ELEMENTS = (I32, I64, BOOL, U8)
SIZE = {I32: 4, I64: 8, BOOL: 1, U8: 1}
RANGE = {
    I32: (-(1 << 31), (1 << 31) - 1),
    I64: (-(1 << 63), (1 << 63) - 1),
    U8: (0, 255),
    USIZE: (0, MASK64),
}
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
ESCAPES = {"n": 10, "r": 13, "t": 9, "\\": 92, '"': 34, "'": 39}
HEX = "0123456789abcdefABCDEF"


class Reject(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Trap(Exception):
    def __init__(self, check: str, offset: int) -> None:
        super().__init__(check)
        self.check, self.offset = check, offset


class Return(Exception):
    def __init__(self, value: Value | None) -> None:
        super().__init__(value)
        self.value = value


class Exit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class Break(Exception):
    pass


class Deep(Exception):
    pass


class Unmodelled(Exception):
    pass


def syntax() -> Reject:
    return Reject("syntax")


def is_digit(c: str) -> bool:
    return "0" <= c <= "9" and len(c) == 1


def is_id(c: str) -> bool:
    return c == "_" or c.isascii() and c.isalnum()


def fits(value: int, t: str) -> bool:
    low, high = RANGE[t]
    return low <= value <= high


def wrap(value: int, t: str) -> int:
    w = WIDTH[t]
    value &= (1 << w) - 1
    return value - (1 << w) if value >> (w - 1) else value


def integer(v: Value) -> int:
    assert not isinstance(v, View)
    return int(v)


class Store:
    """Zero-filled storage of an array static, or a string literal's bytes."""

    def __init__(self, zero: int | bool, data: bytes = b"") -> None:
        self.zero = zero
        self.cells: dict[int, int | bool] = dict(enumerate(data))

    def get(self, i: int) -> int | bool:
        return self.cells.get(i, self.zero)

    def set(self, i: int, value: int | bool) -> None:
        self.cells[i] = value


@dataclass(frozen=True)
class View:
    store: Store
    off: int
    n: int


Value = int | bool | View


@dataclass
class Node:
    kind: str
    type: str | None = None
    op: str = ""
    off: int = 0
    value: int = 0
    args: list[Node] = field(default_factory=list)
    name: str = ""
    data: bytes = b""


@dataclass
class Stmt:
    kind: str
    name: str = ""
    expr: Node | None = None
    body: list[Stmt] = field(default_factory=list)
    arms: list[tuple[Node, list[Stmt]]] = field(default_factory=list)
    other: list[Stmt] | None = None
    index: Node | None = None
    where: str = ""
    off: int = 0


@dataclass
class Function:
    name: str
    params: list[tuple[str, str]]
    result: str | None
    body: list[Stmt] = field(default_factory=list)


@dataclass
class Static:
    type: str
    count: int | None  # None for a scalar
    init: int


BUILTINS: dict[str, Function] = {
    "sys_read": Function("sys_read", [("fd", I32), ("buffer", VIEW)], I64),
    "sys_write": Function("sys_write", [("fd", I32), ("bytes", CVIEW)], I64),
    "sys_exit": Function("sys_exit", [("status", I32)], None),
}


class Parser:
    def __init__(self, src: bytes) -> None:
        if len(src) > SOURCE_MAX:
            raise Reject("limit")
        self.s = src.decode("latin-1")
        self.i = 0
        self.functions: dict[str, Function] = dict(BUILTINS)
        self.statics: dict[str, Static] = {}
        self.data = 0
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
        if self.accept("["):
            self.expect("]")
            const = self.accept("const")
            self.expect("u8")
            return CVIEW if const else VIEW
        w = self.word()
        if w not in TYPES:
            raise syntax()
        return w

    def element_type(self) -> str:
        t = self.type_name()
        if t not in ELEMENTS:
            raise syntax()
        return t

    # Signatures and statics: a skim over the whole chunk before any body.
    def prepass(self) -> None:
        s = self.s
        while True:
            self.skip()
            if self.i >= len(s):
                break
            c = s[self.i]
            if c == '"':
                self.skim()
            elif is_id(c):
                j = self.i
                while j < len(s) and is_id(s[j]):
                    j += 1
                word, self.i = s[self.i : j], j
                if word == "systems":
                    if self.accept("static"):
                        self.static(register=True)
                    else:
                        self.header(register=True)
            else:
                self.i += 1
        if self.functions.get("main") != Function("main", [], I32):
            raise syntax()
        self.i = 0

    def skim(self) -> None:
        """Pass over a string literal: to its closing quote (consumed), a
        line break or the end of the source, whichever comes first."""
        s, i = self.s, self.i + 1
        while i < len(s):
            c = s[i]
            if c == '"':
                i += 1
                break
            if c in "\n\r":
                break
            i += 1
            if c == "\\":
                if i >= len(s):
                    break
                i += 1
        self.i = i

    def static(self, register: bool) -> None:
        name = self.name()
        if register:
            if name in self.functions or name in self.statics:
                raise syntax()
            if len(self.statics) >= STATICS_MAX:
                raise Reject("limit")
        self.expect(":")
        count: int | None = None
        init = 0
        if self.accept("["):
            self.skip()
            start, count = self.i, 0
            while is_digit(self.at()):
                count = count * 10 + int(self.at())
                if count > COUNT_MAX:
                    raise syntax()
                self.i += 1
            if self.i == start or count == 0 or is_id(self.at()):
                raise syntax()
            self.expect("]")
            t = self.element_type()
            for tok in ("=", "{", "..", "zero", "}"):
                self.expect(tok)
        else:
            t = self.element_type()
            self.expect("=")
            if t == BOOL:
                if not self.accept("true"):
                    self.expect("false")
                    init = 0
                else:
                    init = 1
            else:
                self.skip()
                negative = self.at() == "-"
                if negative:
                    self.i += 1
                    self.skip()
                if not is_digit(self.at()):
                    raise syntax()
                init = self.literal(t, negative).value
        if register:
            size = SIZE[t]
            offset = -(-self.data // size) * size
            self.data = offset + size * (1 if count is None else count)
            if self.data > DATA_MAX:
                raise Reject("limit")
            self.statics[name] = Static(t, count, init)

    def header(self, register: bool) -> Function:
        self.expect("function")
        name = self.name()
        if register:
            if name in self.functions or name in self.statics:
                raise syntax()
            if len(self.functions) >= FUNCTIONS_MAX + len(BUILTINS):
                raise Reject("limit")
        self.expect("(")
        params: list[tuple[str, str]] = []
        words = 0
        if not self.accept(")"):
            while True:
                if len(params) >= PARAMS_MAX:
                    raise syntax()
                pname = self.name()
                self.expect(":")
                t = self.type_name()
                words += 2 if t in VIEWS else 1
                if words > WORDS_MAX:
                    raise syntax()
                params.append((pname, t))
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

    def taken(self, name: str) -> bool:
        return (
            name in self.functions
            or name in self.statics
            or any(v[0] == name for v in self.visible())
        )

    def bind(self, name: str, t: str, mutable: bool) -> None:
        if self.taken(name):
            raise syntax()
        if len(self.visible()) >= LOCALS_MAX:
            raise Reject("limit")
        self.scopes[-1].append((name, t, mutable))

    def lookup(self, name: str) -> tuple[str, str, bool] | None:
        for v in self.visible():
            if v[0] == name:
                return v
        return None

    def array(self, name: str) -> Static:
        st = self.statics.get(name)
        if st is None or st.count is None:
            raise syntax()
        return st

    # Items.
    def chunk(self) -> dict[str, Function]:
        self.prepass()
        while True:
            self.skip()
            if self.i >= len(self.s):
                return self.functions
            self.expect("systems")
            if self.accept("static"):
                self.static(register=False)
                continue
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
                if self.taken(name):
                    raise syntax()
                if len(self.visible()) >= LOCALS_MAX:
                    raise Reject("limit")
                declared = self.type_name() if self.accept(":") else None
                self.expect("=")
                e = self.expr(declared)
                if e.type == ARRAY:
                    raise syntax()
                assert e.type is not None
                self.scopes[-1].append((name, declared or e.type, True))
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
            elif w in RESERVED and w not in BUILTINS:
                raise syntax()
            elif self.accept("("):
                if w not in self.functions:
                    raise syntax()
                out.append(Stmt("call", expr=self.call_args(w, 0)))
            else:
                self.skip()
                off = self.i
                if self.accept("["):
                    out.append(self.element_store(w, off))
                else:
                    out.append(self.assignment(w))

    def assignment(self, w: str) -> Stmt:
        v = self.lookup(w)
        if v is not None:
            if not v[2]:
                raise syntax()
            self.expect("=")
            return Stmt("assign", w, self.expr(v[1]))
        st = self.statics.get(w)
        if st is None or st.count is not None:
            raise syntax()
        self.expect("=")
        return Stmt("sassign", w, self.expr(st.type))

    def element_store(self, w: str, off: int) -> Stmt:
        v = self.lookup(w)
        if v is not None:
            if v[1] != VIEW:
                raise syntax()
            where, elem = "local", U8
        else:
            where, elem = "static", self.array(w).type
        index = self.index()
        self.expect("=")
        value = self.expr(elem)
        return Stmt("store", w, value, index=index, where=where, off=off)

    def index(self) -> Node:
        n = self.p_or(None)
        self.expect("]")
        self.need(n, *INTEGERS)
        return n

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
        """An expression of the expected type; a []u8 is a []const u8."""
        n = self.p_or(expected)
        if expected is not None and n.type != expected:
            if not (expected == CVIEW and n.type == VIEW):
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
                self.need(left, *EQUATABLE)
            else:
                self.need(left, *INTEGERS)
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
            self.need(left, *SIGNED)
            shift = op in ("<<", ">>")
            right: Node = step(None if shift else left.type)
            if shift:
                self.need(right, *INTEGERS)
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
                self.need(inner, *SIGNED)
                n = Node("neg", inner.type, "-", off, args=[inner])
        elif c == "#":
            self.i += 1
            inner = self.p_unary(None)
            self.need(inner, ARRAY, *VIEWS)
            n = Node("len", USIZE, args=[inner])
        elif c == "~" and self.at(1) != "=":
            self.i += 1
            inner = self.p_unary(expected)
            self.need(inner, *SIGNED)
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
            while k < len(s) and s[k] in HEX:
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
        if t not in INTEGERS or not fits(value, t):
            raise syntax()
        return Node("lit", t, value=value)

    def string(self) -> Node:
        s, i = self.s, self.i + 1
        out = bytearray()
        while True:
            if i >= len(s):
                raise syntax()
            c = s[i]
            if c == '"':
                break
            if c in "\n\r":
                raise syntax()
            i += 1
            if c != "\\":
                out.append(ord(c))
                continue
            e = s[i] if i < len(s) else ""
            i += 1
            if e in ESCAPES:
                out.append(ESCAPES[e])
            elif e == "x":
                v = 0
                for _ in range(2):
                    d = s[i] if i < len(s) else ""
                    if d == "" or d not in HEX:
                        raise syntax()
                    v = v * 16 + int(d, 16)
                    i += 1
                out.append(v)
            elif is_digit(e):
                v = int(e)
                for _ in range(2):
                    if i < len(s) and is_digit(s[i]):
                        v = v * 10 + int(s[i])
                        i += 1
                    else:
                        break
                if v > 255:
                    raise syntax()
                out.append(v)
            else:
                raise syntax()
        self.i = i + 1
        return Node("str", CVIEW, data=bytes(out))

    def primary(self, expected: str | None) -> Node:
        c, off = self.at(), self.i
        if c == "(":
            self.i += 1
            n = self.p_or(expected)
            self.expect(")")
            return n
        if c == '"':
            return self.string()
        if is_digit(c):
            return self.literal(expected, negative=False)
        w = self.word()
        if w in ("true", "false"):
            return Node("lit", BOOL, value=int(w == "true"))
        if w in INTEGERS:
            self.expect("(")
            inner = self.p_or(None)
            self.need(inner, *INTEGERS)
            self.expect(")")
            return Node("conv", w, w, off, args=[inner])
        if w in ("quot", "rem"):
            self.expect("(")
            a = self.p_or(expected)
            self.need(a, *SIGNED)
            self.expect(",")
            b = self.p_or(a.type)
            if b.type != a.type:
                raise syntax()
            self.expect(")")
            return Node("bin", a.type, w, off, args=[a, b])
        if w in RESERVED and w not in BUILTINS:
            raise syntax()
        if self.accept("("):
            f = self.functions.get(w)
            if f is None or f.result is None:
                raise syntax()
            return self.call_args(w, 0)
        self.skip()
        bracket = self.i
        if self.accept("["):
            return self.element(w, bracket)
        if self.accept(":"):
            return self.method(w)
        v = self.lookup(w)
        if v is not None:
            return Node("var", v[1], name=w)
        st = self.statics.get(w)
        if st is None:
            raise syntax()
        if st.count is not None:
            return Node("array", ARRAY, name=w)
        return Node("static", st.type, name=w)

    def element(self, w: str, off: int) -> Node:
        v = self.lookup(w)
        if v is not None:
            if v[1] not in VIEWS:
                raise syntax()
            where, t = "local", U8
        else:
            where, t = "static", self.array(w).type
        index = self.index()
        return Node("elem", t, where, off, name=w, args=[index])

    def method(self, w: str) -> Node:
        v = self.lookup(w)
        if v is not None:
            if v[1] not in VIEWS:
                raise syntax()
            where, t = "local", v[1]
        else:
            if self.array(w).type != U8:
                raise syntax()
            where, t = "static", VIEW
        self.skip()
        off = self.i
        m = self.word()
        if m == "view":
            if where != "static":
                raise syntax()
            self.expect("(")
            self.expect(")")
            return Node("view", VIEW, name=w)
        if m != "sub":
            raise syntax()
        self.expect("(")
        lo = self.p_or(None)
        self.need(lo, *INTEGERS)
        self.expect(",")
        hi = self.p_or(None)
        self.need(hi, *INTEGERS)
        self.expect(")")
        return Node("sub", t, where, off, name=w, args=[lo, hi])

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
    def __init__(self, parser: Parser, budget: int, stdin: bytes) -> None:
        self.functions = parser.functions
        self.decls = parser.statics
        self.budget = budget
        self.frames = 0
        self.scalars: dict[str, Value] = {}
        self.arrays: dict[str, Store] = {}
        for name, st in self.decls.items():
            if st.count is None:
                self.scalars[name] = bool(st.init) if st.type == BOOL else st.init
            else:
                self.arrays[name] = Store(False if st.type == BOOL else 0)
        self.stdin, self.position = stdin, 0
        self.stdout, self.stderr = bytearray(), bytearray()

    def tick(self) -> None:
        self.budget -= 1
        if self.budget < 0:
            raise TimeoutError

    def call(self, name: str, args: list[Value]) -> Value | None:
        if name in BUILTINS:
            return self.builtin(name, args)
        f = self.functions[name]
        self.frames += 1
        if self.frames > 200:
            raise Deep
        env: dict[str, Value] = {p[0]: a for p, a in zip(f.params, args)}
        try:
            self.block(f.body, env)
            value: Value | None = None
        except Return as r:
            value = r.value
        self.frames -= 1
        return value

    def builtin(self, name: str, args: list[Value]) -> Value | None:
        fd = args[0]
        assert isinstance(fd, int)
        if name == "sys_exit":
            raise Exit(fd)
        view = args[1]
        assert isinstance(view, View)
        if view.n > TRANSFER_MAX:
            raise Unmodelled
        if name == "sys_read":
            if fd != 0:
                raise Unmodelled
            data = self.stdin[self.position : self.position + view.n]
            self.position += len(data)
            for k, b in enumerate(data):
                view.store.set(view.off + k, b)
            return len(data)
        if fd not in (1, 2):
            raise Unmodelled
        out = self.stdout if fd == 1 else self.stderr
        out.extend(int(view.store.get(view.off + k)) for k in range(view.n))
        return view.n

    def target(self, where: str, name: str, env: dict[str, Value]) -> View:
        if where == "local":
            v = env[name]
            assert isinstance(v, View)
            return v
        count = self.decls[name].count
        assert count is not None
        return View(self.arrays[name], 0, count)

    def index(self, n: Node, base: View, off: int, env: dict[str, Value]) -> int:
        i = integer(self.ev(n, env)) & MASK64
        if i >= base.n:
            raise Trap("index out of bounds", off)
        return i

    def block(self, body: list[Stmt], env: dict[str, Value]) -> None:
        for st in body:
            self.tick()
            if st.kind in ("local", "assign"):
                assert st.expr is not None
                env[st.name] = self.ev(st.expr, env)
            elif st.kind == "sassign":
                assert st.expr is not None
                self.scalars[st.name] = self.ev(st.expr, env)
            elif st.kind == "store":
                assert st.expr is not None and st.index is not None
                base = self.target(st.where, st.name, env)
                i = self.index(st.index, base, st.off, env)
                value = self.ev(st.expr, env)
                assert not isinstance(value, View)
                base.store.set(base.off + i, value)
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

    def ev(self, n: Node, env: dict[str, Value]) -> Value:
        k = n.kind
        if k == "lit":
            return bool(n.value) if n.type == BOOL else n.value
        if k == "var":
            return env[n.name]
        if k == "static":
            return self.scalars[n.name]
        if k == "str":
            return View(Store(0, n.data), 0, len(n.data))
        if k in ("array", "view"):
            return self.target("static", n.name, env)
        if k == "len":
            v = self.ev(n.args[0], env)
            assert isinstance(v, View)
            return v.n
        if k == "elem":
            base = self.target(n.op, n.name, env)
            return base.store.get(base.off + self.index(n.args[0], base, n.off, env))
        if k == "sub":
            base = self.target(n.op, n.name, env)
            lo = integer(self.ev(n.args[0], env)) & MASK64
            hi = integer(self.ev(n.args[1], env)) & MASK64
            if hi > base.n or lo > hi:
                raise Trap("index out of bounds", n.off)
            return View(base.store, base.off + lo, hi - lo)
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
        x = integer(self.ev(n.args[0], env))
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
        y = integer(self.ev(n.args[1], env))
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


def reference(
    src: bytes, stdin: bytes = b"", budget: int = 200_000
) -> tuple[object, ...]:
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 50_000))
    try:
        parser = Parser(src)
        parser.chunk()
    except Reject as r:
        return ("reject", r.kind)
    m = Machine(parser, budget, stdin)
    try:
        status = m.call("main", [])
    except Trap as t:
        report = f"lub0: {t.check} at byte {t.offset}\n".encode()
        return ("run", 134, bytes(m.stdout), bytes(m.stderr) + report)
    except Exit as e:
        return ("run", e.status & 0xFF, bytes(m.stdout), bytes(m.stderr))
    except TimeoutError:
        return ("loop",)
    except Deep:
        return ("deep",)
    except Unmodelled:
        return ("unmodelled",)
    assert isinstance(status, int)
    return ("run", status & 0xFF, bytes(m.stdout), bytes(m.stderr))
