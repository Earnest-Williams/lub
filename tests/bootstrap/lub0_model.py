"""Reference model of lub0's documented subset (bootstrap/README.md).

A Python parser and interpreter written from the README's description, used
as a differential oracle for the assembly seed. reference() returns
("reject", "syntax"|"limit"), ("run", exit_status, stderr_bytes) or
("loop",) when a program exceeds the step budget.
"""
from __future__ import annotations

from dataclasses import dataclass

INT_MIN, INT_MAX = -(2**31), 2**31 - 1
RESERVED = {
    "local", "return", "end", "function", "systems", "i32", "if", "else",
    "elseif", "then", "while", "do", "for", "in", "repeat", "until", "break",
    "and", "or", "not", "true", "false", "nil", "goto",
}
RELOPS = ("<=", ">=", "==", "~=", "<", ">")


class Reject(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Trap(Exception):
    def __init__(self, op: str, offset: int) -> None:
        super().__init__(op)
        self.op, self.offset = op, offset


class Ret(Exception):
    def __init__(self, value: int) -> None:
        super().__init__(value)
        self.value = value


def is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def is_id(c: str) -> bool:
    return c == "_" or c.isascii() and c.isalnum()


@dataclass
class Node:
    kind: str
    a: object = None
    b: object = None
    c: object = None
    off: int = 0


class Parser:
    def __init__(self, src: bytes) -> None:
        if len(src) > 65535:
            raise Reject("limit")
        self.s = src.decode("latin-1")
        self.i = 0
        self.scopes: list[list[str]] = [[]]
        self.depth = 0
        self.blocks = 0

    # Lexical helpers.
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
                        raise Reject("syntax")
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
            return self.s[self.i:j]
        return None

    def word(self) -> str:
        w = self.peek_word()
        if w is None:
            raise Reject("syntax")
        self.i += len(w)
        return w

    def expect(self, tok: str) -> None:
        self.skip()
        if not self.s.startswith(tok, self.i):
            raise Reject("syntax")
        self.i += len(tok)
        if is_id(tok[0]) and self.i < len(self.s) and is_id(self.s[self.i]):
            raise Reject("syntax")

    def visible(self) -> list[str]:
        return [n for sc in self.scopes for n in sc]

    # Grammar.
    def chunk(self) -> list[Node]:
        for tok in ("systems", "function", "main", "(", ")", ":", "i32"):
            self.expect(tok)
        body = self.statements(top=True)
        self.expect("end")
        self.skip()
        if self.i != len(self.s):
            raise Reject("syntax")
        return body

    def statements(self, top: bool) -> list[Node]:
        out: list[Node] = []
        while True:
            w = self.word()
            if w == "return":
                e = self.expr()
                out.append(Node("return", e))
                if top:
                    return out
                nxt = self.peek_word()
                if nxt not in ("end", "else"):
                    raise Reject("syntax")
                return out
            if w in ("end", "else"):
                if top:
                    raise Reject("syntax")
                self.i -= len(w)
                return out
            if w == "local":
                name = self.word()
                if name in RESERVED or name in self.visible():
                    raise Reject("syntax")
                if len(self.visible()) >= 64:
                    raise Reject("limit")
                self.expect(":")
                self.expect("i32")
                self.expect("=")
                e = self.expr()
                self.scopes[-1].append(name)
                out.append(Node("local", name, e))
            elif w == "if":
                cond = self.cond()
                self.expect("then")
                then = self.block()
                other = None
                if self.word() == "else":
                    other = self.block()
                    if self.word() != "end":
                        raise Reject("syntax")
                out.append(Node("if", cond, then, other))
            elif w == "while":
                cond = self.cond()
                self.expect("do")
                body = self.block()
                if self.word() != "end":
                    raise Reject("syntax")
                out.append(Node("while", cond, body))
            else:
                if w not in self.visible():
                    raise Reject("syntax")
                self.expect("=")
                out.append(Node("assign", w, self.expr()))

    def block(self) -> list[Node]:
        self.blocks += 1
        if self.blocks > 64:
            raise Reject("limit")
        self.scopes.append([])
        body = self.statements(top=False)
        self.scopes.pop()
        self.blocks -= 1
        return body

    def cond(self) -> Node:
        left = self.expr()
        self.skip()
        for op in RELOPS:
            if self.s.startswith(op, self.i):
                self.i += len(op)
                return Node("cmp", op, left, self.expr())
        raise Reject("syntax")

    def expr(self) -> Node:
        left = self.term()
        while True:
            self.skip()
            if self.i < len(self.s) and self.s[self.i] in "+-":
                op, off = self.s[self.i], self.i
                self.i += 1
                left = Node("bin", op, left, self.term(), off)
            else:
                return left

    def term(self) -> Node:
        left = self.factor()
        while True:
            self.skip()
            if self.i < len(self.s) and self.s[self.i] == "*":
                off = self.i
                self.i += 1
                left = Node("bin", "*", left, self.factor(), off)
            else:
                return left

    def number(self, negative: bool) -> Node:
        j = self.i
        while j < len(self.s) and is_digit(self.s[j]):
            j += 1
        value = int(self.s[self.i:j])
        if j < len(self.s) and is_id(self.s[j]):
            raise Reject("syntax")
        value = -value if negative else value
        if not INT_MIN <= value <= INT_MAX:
            raise Reject("syntax")
        self.i = j
        return Node("lit", value)

    def factor(self) -> Node:
        self.depth += 1
        if self.depth > 128:
            raise Reject("limit")
        self.skip()
        c = self.s[self.i] if self.i < len(self.s) else ""
        if c == "(":
            self.i += 1
            node = self.expr()
            self.expect(")")
        elif c == "-":
            off = self.i
            self.i += 1
            self.skip()
            if self.i < len(self.s) and is_digit(self.s[self.i]):
                node = self.number(negative=True)
            else:
                node = Node("neg", self.factor(), off=off)
        elif is_digit(c):
            node = self.number(negative=False)
        else:
            name = self.word()
            if name not in self.visible():
                raise Reject("syntax")
            node = Node("var", name)
        self.depth -= 1
        return node


def run_block(body: list[Node], env: dict[str, int], budget: list[int]) -> None:
    for st in body:
        budget[0] -= 1
        if budget[0] < 0:
            raise TimeoutError
        if st.kind == "local" or st.kind == "assign":
            env[st.a] = ev(st.b, env)
        elif st.kind == "return":
            raise Ret(ev(st.a, env))
        elif st.kind == "if":
            if ev(st.a, env):
                run_block(st.b, env, budget)
            elif st.c is not None:
                run_block(st.c, env, budget)
        elif st.kind == "while":
            while ev(st.a, env):
                budget[0] -= 1
                if budget[0] < 0:
                    raise TimeoutError
                run_block(st.b, env, budget)


def ev(n: Node, env: dict[str, int]) -> int:
    if n.kind == "lit":
        return n.a
    if n.kind == "var":
        return env[n.a]
    if n.kind == "neg":
        v = -ev(n.a, env)
        if not INT_MIN <= v <= INT_MAX:
            raise Trap("-", n.off)
        return v
    if n.kind == "cmp":
        x, y = ev(n.b, env), ev(n.c, env)
        return {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y,
                "==": x == y, "~=": x != y}[n.a]
    x, y = ev(n.b, env), ev(n.c, env)
    v = x + y if n.a == "+" else x - y if n.a == "-" else x * y
    if not INT_MIN <= v <= INT_MAX:
        raise Trap(n.a, n.off)
    return v


def reference(src: bytes, budget: int = 200000):
    try:
        body = Parser(src).chunk()
    except Reject as r:
        return ("reject", r.kind)
    except IndexError:
        return ("reject", "syntax")
    env: dict[str, int] = {}
    try:
        run_block(body, env, [budget])
    except Ret as r:
        return ("run", r.value & 0xFF, b"")
    except Trap as t:
        return ("run", 134, f"lub0: i32 overflow '{t.op}' at byte {t.offset}\n".encode())
    except TimeoutError:
        return ("loop",)
    raise AssertionError("program fell off the end")
