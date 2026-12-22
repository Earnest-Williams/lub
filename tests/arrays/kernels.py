"""Check the systems-tier array kernels (systems/array.lub) against an oracle.

Each case becomes Lub source that calls one kernel on static inputs and
prints the result and the whole output buffer, guard cells included. The
expected line comes from an independent model written from
docs/spec/arrays.md and APL (Dyalog, index origin 0). The spec's worked
cases are included verbatim, and some programs must trap.

usage: kernels.py [SEED]
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import math
import operator
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "systems/array.lub"
I64_MIN, I64_MAX = -(1 << 63), (1 << 63) - 1
GUARD = 6148914691236517205  # 0x5555...; never a result in these cases
CASES = 24

PRELUDE = """
systems static digits: [24]u8 = {..zero}
systems static failed: i64 = 0
systems static last: i64 = 0

systems function put_u64(v: u64)
    local x = v
    local n: usize = 24
    if x == 0 then
        n = n - 1
        digits[n] = 48
    end
    while x > 0 do
        n = n - 1
        digits[n] = u8(48 + x % 10)
        x = x // 10
    end
    sys_write(1, digits:sub(n, 24))
end

systems function put_i64(v: i64)
    sys_write(1, " ")
    if v < 0 then
        sys_write(1, "-")
        put_u64(u64(-(v+1)) + 1)
    else
        put_u64(u64(v))
    end
end

systems function put_i64s(v: []const i64)
    local i: usize = 0
    while i < #v do
        put_i64(v[i])
        i = i + 1
    end
end

systems function put_usizes(v: []const usize)
    local i: usize = 0
    while i < #v do
        put_i64(i64(v[i]))
        i = i + 1
    end
end

systems function put_bytes(v: []const u8)
    local i: usize = 0
    while i < #v do
        put_i64(i64(v[i]))
        i = i + 1
    end
end

systems function put_result()
    if failed == 1 then sys_write(1, " Missing")
    elseif failed == 2 then sys_write(1, " Overflow")
    elseif failed == 3 then sys_write(1, " Domain")
    else put_i64(last) end
end

systems function sub_fn(a: i64, b: i64): i64 return a - b end
systems function add_fn(a: i64, b: i64): i64 return a + b end
systems function max_fn(a: i64, b: i64): i64
    if a > b then return a end
    return b
end

systems function try_sum(src: []const i64)
    failed = 0
    local r = array_sum(src) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
    last = r
end

systems function try_sum_valid(src: []const i64, valid: []const u8)
    failed = 0
    local r = array_sum_valid(src, valid) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
    last = r
end

systems function try_min(src: []const i64)
    failed = 0
    local r = array_min(src) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
    last = r
end

systems function try_max(src: []const i64)
    failed = 0
    local r = array_max(src) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
    last = r
end

systems function try_replicate(counts: []const i64, src: []const i64, out: []i64)
    failed = 0
    local r = array_replicate(counts, src, out) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
    last = i64(r)
end

systems function try_interval(bounds: []const i64, src: []const i64, out: []i64)
    failed = 0
    array_interval_index(bounds, src, out) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
end

systems function try_group_sum(groups: []const usize, values: []const i64, n: usize, sums: []i64)
    failed = 0
    array_group_sum(groups, values, n, sums) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
end

systems function try_group_count(groups: []const usize, n: usize, out: []usize)
    failed = 0
    array_group_count(groups, n, out) catch e
        if e == ArrayError.Missing then failed = 1 end
        if e == ArrayError.Overflow then failed = 2 end
        if e == ArrayError.Domain then failed = 3 end
    end
end
"""


@dataclass
class Program:
    """Cases compiled into one driver, one function per case.

    Each case gets fresh copies of the arrays it uses, because kernels
    write into them. A non-empty array is a static of the case,
    initialised with an array literal; a static has at least one element,
    so an empty array is a local of the case's function.
    """

    name: str
    arrays: dict[str, tuple[str, list[int]]] = field(default_factory=dict)
    statics: list[str] = field(default_factory=list)
    bodies: list[str] = field(default_factory=list)
    expected: list[str] = field(default_factory=list)

    def static(self, kind: str, values: Sequence[int]) -> str:
        label = f"s{len(self.arrays)}"
        self.arrays[label] = (kind, list(values))
        return label

    def case(self, body: str, expected: Sequence[int | str]) -> None:
        label = f"c{len(self.bodies)}"
        tokens = "".join(f" {v}" for v in expected)
        used = sorted(set(re.findall(r"\bs\d+\b", body)), key=lambda s: int(s[1:]))
        locals_: list[str] = []
        for name in used:
            kind, values = self.arrays[name]
            if values:
                items = "{" + ", ".join(map(str, values)) + "}"
                own = f"{label}_{name}"
                self.statics.append(
                    f"systems static {own}: [{len(values)}]{kind} = {items}"
                )
                body = re.sub(rf"\b{name}\b", own, body)
            else:
                locals_.append(f"    local {name}: [0]{kind} = {{..zero}}")
        decls = "\n".join(locals_)
        self.bodies.append(
            f'{decls}\n    sys_write(1, "{label}")\n{body}\n    sys_write(1, "\\n")'
        )
        self.expected.append(f"{label}{tokens}")

    def source(self) -> bytes:
        functions = [
            f"systems function case{i}()\n{body}\nend"
            for i, body in enumerate(self.bodies)
        ]
        calls = "\n".join(f"    case{i}()" for i in range(len(self.bodies)))
        text = "\n".join(
            [
                LIBRARY.read_text(),
                PRELUDE,
                *self.statics,
                *functions,
                f"systems function main(): i32\n{calls}\n    return 0\nend",
                "",
            ]
        )
        return text.encode()


# The oracle ------------------------------------------------------------------


def bits_of(packed: Sequence[int], length: int) -> list[bool]:
    return [bool(packed[i // 8] >> (i % 8) & 1) for i in range(length)]


def pack(bits: Sequence[bool], base: Sequence[int]) -> list[int]:
    out = list(base)
    for i, on in enumerate(bits):
        if on:
            out[i // 8] |= 1 << (i % 8)
        else:
            out[i // 8] &= ~(1 << (i % 8)) & 255
    return out


def bounded(result: Sequence[int], capacity: int, size: int) -> list[int | str]:
    """A bounded kernel's count and buffer: written only when the result fits."""
    buffer: list[int | str] = [GUARD] * size
    if len(result) <= capacity:
        buffer[: len(result)] = result
    return [len(result), *buffer]


def checked(total: int) -> int | str:
    return total if I64_MIN <= total <= I64_MAX else "Overflow"


def reduce_right(f: Callable[[int, int], int], identity: int, v: Sequence[int]) -> int:
    if not v:
        return identity
    r = v[-1]
    for x in reversed(v[:-1]):
        r = f(x, r)
    return r


def f64_key(x: float) -> tuple[int, float]:
    return (1, 0.0) if math.isnan(x) else (0, x)


def interval(bounds: Sequence[int], x: int) -> int:
    return sum(1 for b in bounds if b <= x) - 1


def first_groups(keys: Sequence[int]) -> tuple[list[int], list[int]]:
    seen: dict[int, int] = {}
    groups: list[int] = []
    firsts: list[int] = []
    for i, k in enumerate(keys):
        if k not in seen:
            seen[k] = len(firsts)
            firsts.append(i)
        groups.append(seen[k])
    return groups, firsts


# The cases -------------------------------------------------------------------


def values(rng: random.Random, n: int, spread: int = 9) -> list[int]:
    return [rng.randint(-spread, spread) for _ in range(n)]


def structure(rng: random.Random) -> Program:
    p = Program("structure")
    for _ in range(CASES):
        n = rng.randint(0, 9)
        x = values(rng, n)
        src = p.static("i64", x)
        out = p.static("i64", [GUARD] * (n + 4))
        idx = p.static("usize", [GUARD] * (n + 2))
        p.case(
            f"    array_iota({n}, {idx}:view())\n    put_usizes({idx}:view())",
            [*range(n), GUARD, GUARD],
        )
        p.case(
            f"    array_reverse({src}:view(), {out}:view())\n    put_i64s({out}:view())",
            [*reversed(x), *([GUARD] * 4)],
        )
        k = rng.randint(-25, 25)
        rotated = [x[(i + k) % n] for i in range(n)] if n else []
        p.case(
            f"    array_rotate({k}, {src}:view(), {out}:view())\n    put_i64s({out}:view())",
            [*rotated, *([GUARD] * 4)],
        )
        k = rng.randint(-(n + 4), n + 4)
        # APL overtake pads with 0: at the end for k >= 0, at the front for k < 0.
        taken = (
            (x + [0] * k)[:k] if k >= 0 else [0] * max(0, -k - n) + x[max(0, n + k) :]
        )
        p.case(
            f"    put_i64(i64(array_take({k}, {src}:view(), {out}:view())))\n"
            f"    put_i64s({out}:view())",
            [len(taken), *taken, *([GUARD] * (n + 4 - len(taken)))],
        )
        k = rng.randint(-(n + 2), n + 2)
        dropped = x[k:] if k >= 0 else x[: max(0, n + k)]
        p.case(
            f"    put_i64(i64(array_drop({k}, {src}:view(), {out}:view())))\n"
            f"    put_i64s({out}:view())",
            [len(dropped), *dropped, *([GUARD] * (n + 4 - len(dropped)))],
        )
        y = values(rng, rng.randint(0, 4))
        other = p.static("i64", y)
        both = p.static("i64", [GUARD] * (n + len(y) + 1))
        p.case(
            f"    put_i64(i64(array_cat({src}:view(), {other}:view(), {both}:view())))\n"
            f"    put_i64s({both}:view())",
            [n + len(y), *x, *y, GUARD],
        )
    return p


def reductions(rng: random.Random) -> Program:
    p = Program("reductions")
    sub = operator.sub
    # The spec's worked cases: subtraction over [10, 7, 2].
    s = p.static("i64", [10, 7, 2])
    o = p.static("i64", [GUARD] * 4)
    p.case(f"    put_i64(array_reduce(sub_fn, 0, {s}:view()))", [5])
    p.case(
        f"    array_scan(sub_fn, {s}:view(), {o}:view())\n    put_i64s({o}:view())",
        [10, 3, 5, GUARD],
    )
    big = [
        [I64_MAX, 1, -1],
        [I64_MAX, 1],
        [I64_MIN + 1, -1],
        [I64_MIN + 1, -2],
        [I64_MAX] * 5 + [-I64_MAX] * 5,
        [],
        [I64_MAX, I64_MAX, -I64_MAX, -I64_MAX, 7],
    ]
    for x in big:
        src = p.static("i64", x)
        p.case(
            f"    try_sum({src}:view())\n    put_result()",
            [checked(sum(x)) if x else "Missing"],
        )
    for _ in range(CASES):
        n = rng.randint(0, 8)
        x = values(rng, n)
        src = p.static("i64", x)
        out = p.static("i64", [GUARD] * (n + 1))
        p.case(
            f"    put_i64(array_reduce(sub_fn, 42, {src}:view()))",
            [reduce_right(sub, 42, x)],
        )
        p.case(
            f"    put_i64(array_reduce(max_fn, -1000, {src}:view()))",
            [reduce_right(max, -1000, x)],
        )
        p.case(
            f"    array_scan(sub_fn, {src}:view(), {out}:view())\n    put_i64s({out}:view())",
            [*(reduce_right(sub, 0, x[: k + 1]) for k in range(n)), GUARD],
        )
        p.case(
            f"    array_scan(add_fn, {src}:view(), {out}:view())\n    put_i64s({out}:view())",
            [*(sum(x[: k + 1]) for k in range(n)), GUARD],
        )
        w = [
            rng.choice([I64_MAX, I64_MIN + 1, rng.randint(-9, 9), 1 << 62, -(1 << 62)])
            for _ in range(n)
        ]
        wide = p.static("i64", w)
        p.case(
            f"    try_sum({wide}:view())\n    put_result()",
            [checked(sum(w)) if w else "Missing"],
        )
        mask = [rng.randint(0, 255) for _ in range((n + 7) // 8)]
        valid = p.static("u8", mask)
        present = [v for v, on in zip(w, bits_of(mask, n)) if on]
        p.case(
            f"    try_sum_valid({wide}:view(), {valid}:view())\n    put_result()",
            [checked(sum(present)) if present else "Missing"],
        )
        p.case(
            f"    try_min({src}:view())\n    put_result()",
            [min(x) if x else "Missing"],
        )
        p.case(
            f"    try_max({src}:view())\n    put_result()",
            [max(x) if x else "Missing"],
        )
    return p


def selection(rng: random.Random) -> Program:
    p = Program("selection")
    # The spec's worked cases: bits [1, 0, 1] give [0, 2]; capacity one
    # reports two and leaves the output and its guards alone.
    bits = p.static("u8", [5])
    for capacity in (2, 1, 0):
        out = p.static("usize", [GUARD] * (capacity + 1))
        p.case(
            f"    put_i64(i64(array_where({bits}:view(), 3, {out}:sub(0, {capacity}))))\n"
            f"    put_usizes({out}:view())",
            bounded([0, 2], capacity, capacity + 1),
        )
    for _ in range(CASES * 2):
        n = rng.randint(0, 20)
        packed = [rng.randint(0, 255) for _ in range((n + 7) // 8 + rng.randint(0, 1))]
        on = bits_of(packed, n)
        where = [i for i in range(n) if on[i]]
        capacity = rng.randint(max(0, len(where) - 2), len(where) + 1)
        b = p.static("u8", packed)
        out = p.static("usize", [GUARD] * (capacity + 1))
        p.case(
            f"    put_i64(i64(array_where({b}:view(), {n}, {out}:sub(0, {capacity}))))\n"
            f"    put_usizes({out}:view())",
            bounded(where, capacity, capacity + 1),
        )
        x = values(rng, n)
        src = p.static("i64", x)
        kept = [v for v, keep in zip(x, on) if keep]
        cells = p.static("i64", [GUARD] * (capacity + 1))
        p.case(
            f"    put_i64(i64(array_compress({b}:view(), {src}:view(), {cells}:sub(0, {capacity}))))\n"
            f"    put_i64s({cells}:view())",
            bounded(kept, capacity, capacity + 1),
        )
        m = rng.randint(0, 6)
        counts = [rng.randint(0, 3) for _ in range(m)]
        if rng.random() < 0.15 and m:
            counts[rng.randrange(m)] = -1
        y = values(rng, m)
        c = p.static("i64", counts)
        ys = p.static("i64", y)
        repeated = [v for v, k in zip(y, counts) for _ in range(max(k, 0))]
        capacity = rng.randint(max(0, len(repeated) - 2), len(repeated) + 1)
        rep = p.static("i64", [GUARD] * (capacity + 1))
        if any(k < 0 for k in counts):
            expected: list[int | str] = ["Domain", *([GUARD] * (capacity + 1))]
        else:
            expected = bounded(repeated, capacity, capacity + 1)
        p.case(
            f"    try_replicate({c}:view(), {ys}:view(), {rep}:sub(0, {capacity}))\n"
            f"    put_result()\n    put_i64s({rep}:view())",
            expected,
        )
    return p


def order(rng: random.Random) -> Program:
    p = Program("order")
    pair = p.static("i64", [20, 10])
    perm = p.static("usize", [GUARD] * 3)
    work = p.static("usize", [GUARD] * 3)
    p.case(
        f"    array_grade({pair}:view(), {perm}:view(), {work}:view())\n"
        f"    put_usizes({perm}:view())",
        [1, 0, GUARD],
    )
    for _ in range(CASES):
        n = rng.randint(0, 17)
        x = values(rng, n, 3)  # many ties, so stability shows
        src = p.static("i64", x)
        out = p.static("usize", [GUARD] * (n + 1))
        tmp = p.static("usize", [GUARD] * n)
        up = sorted(range(n), key=lambda i: x[i])
        down = sorted(range(n), key=lambda i: -x[i])
        p.case(
            f"    array_grade({src}:view(), {out}:view(), {tmp}:view())\n"
            f"    put_usizes({out}:view())",
            [*up, GUARD],
        )
        p.case(
            f"    array_grade_down({src}:view(), {out}:view(), {tmp}:view())\n"
            f"    put_usizes({out}:view())",
            [*down, GUARD],
        )
        # Floats: -0 equals +0, every NaN equals every NaN and sorts last.
        pool = [
            ("nan", math.nan),
            ("-0.0", -0.0),
            ("0.0", 0.0),
            ("1.5", 1.5),
            ("-2.0", -2.0),
            ("inf", math.inf),
            ("-inf", -math.inf),
            ("3.0", 3.0),
        ]
        chosen = [rng.choice(pool) for _ in range(n)]
        lits = {
            "nan": "nought / nought",
            "inf": "1.0 / nought",
            "-inf": "-1.0 / nought",
        }
        items = ", ".join(lits.get(t, t) for t, _ in chosen) or ""
        fx = [v for _, v in chosen]
        up = sorted(range(n), key=lambda i: f64_key(fx[i]))
        down = sorted(range(n), key=lambda i: (-f64_key(fx[i])[0], -f64_key(fx[i])[1]))
        if n:
            array = (
                f"    local nought: f64 = 0.0\n    local fs: [{n}]f64 = {{{items}}}\n"
            )
        else:
            array = "    local fs: [0]f64 = {..zero}\n"
        p.case(
            f"{array}    array_grade_f64(fs:view(), {out}:view(), {tmp}:view())\n"
            f"    put_usizes({out}:view())",
            [*up, GUARD],
        )
        p.case(
            f"{array}    array_grade_down_f64(fs:view(), {out}:view(), {tmp}:view())\n"
            f"    put_usizes({out}:view())",
            [*down, GUARD],
        )
        m = rng.randint(0, 6)
        bounds = sorted(values(rng, m, 6))
        if rng.random() < 0.2 and m > 1:
            bounds[0], bounds[-1] = bounds[-1] + 1, bounds[0]
        bs = p.static("i64", bounds)
        res = p.static("i64", [GUARD] * (n + 1))
        if any(bounds[i] < bounds[i - 1] for i in range(1, m)):
            expected: list[int | str] = ["Domain", *([GUARD] * (n + 1))]
        else:
            expected = [0, *(interval(bounds, v) for v in x), GUARD]
        p.case(
            f"    try_interval({bs}:view(), {src}:view(), {res}:view())\n"
            f"    last = 0\n    put_result()\n    put_i64s({res}:view())",
            expected,
        )
    return p


def sets(rng: random.Random) -> Program:
    p = Program("sets")
    for _ in range(CASES):
        n, m = rng.randint(0, 10), rng.randint(0, 10)
        a, b = values(rng, n, 4), values(rng, m, 4)
        sa, sb = p.static("i64", a), p.static("i64", b)
        idx = p.static("usize", [GUARD] * (m + 1))
        p.case(
            f"    array_index_of({sa}:view(), {sb}:view(), {idx}:view())\n"
            f"    put_usizes({idx}:view())",
            [*((a.index(v) if v in a else n) for v in b), GUARD],
        )
        base = [rng.randint(0, 255) for _ in range((n + 7) // 8 + 1)]
        bm = p.static("u8", base)
        p.case(
            f"    array_member({sa}:view(), {sb}:view(), {bm}:view())\n"
            f"    put_bytes({bm}:view())",
            pack([v in b for v in a], base),
        )
        bu = p.static("u8", base)
        p.case(
            f"    array_unique_mask({sa}:view(), {bu}:view())\n    put_bytes({bu}:view())",
            pack([v not in a[:i] for i, v in enumerate(a)], base),
        )
        results = {
            "unique": [v for i, v in enumerate(a) if v not in a[:i]],
            "union": a + [v for v in b if v not in a],
            "intersect": [v for v in a if v in b],
            "without": [v for v in a if v not in b],
        }
        for name, result in results.items():
            capacity = rng.randint(max(0, len(result) - 2), len(result) + 1)
            out = p.static("i64", [GUARD] * (capacity + 1))
            args = f"{sa}:view()" if name == "unique" else f"{sa}:view(), {sb}:view()"
            p.case(
                f"    put_i64(i64(array_{name}({args}, {out}:sub(0, {capacity}))))\n"
                f"    put_i64s({out}:view())",
                bounded(result, capacity, capacity + 1),
            )
    return p


def grouping(rng: random.Random) -> Program:
    p = Program("grouping")
    for case in range(CASES):
        n = rng.randint(0, 12)
        keys = values(rng, n, 3)
        vals = [rng.choice([rng.randint(-50, 50), I64_MAX, -I64_MAX]) for _ in range(n)]
        groups, firsts = first_groups(keys)
        k = p.static("i64", keys)
        v = p.static("i64", vals)
        g = p.static("usize", [GUARD] * (n + 1))
        f = p.static("usize", [GUARD] * (n + 1))
        p.case(
            f"    local counted = array_key({k}:view(), {g}:view(), {f}:view())\n"
            f"    put_i64(i64(counted))\n    put_usizes({g}:view())\n    put_usizes({f}:view())",
            [len(firsts), *groups, GUARD, *firsts, *([GUARD] * (n + 1 - len(firsts)))],
        )
        sums = [
            sum(x for x, gr in zip(vals, groups) if gr == j) for j in range(len(firsts))
        ]
        count = len(firsts)
        s = p.static("i64", [GUARD] * (count + 1))
        gs = p.static("usize", groups)
        bad = [checked(t) for t in sums]
        if "Overflow" in bad:
            # Sums are written group by group, so those before the failing
            # one are already written.
            stop = bad.index("Overflow")
            expected: list[int | str] = [
                "Overflow",
                *sums[:stop],
                *([GUARD] * (count + 1 - stop)),
            ]
        else:
            expected = [0, *sums, GUARD]
        p.case(
            f"    try_group_sum({gs}:view(), {v}:view(), {count}, {s}:view())\n"
            f"    last = 0\n    put_result()\n    put_i64s({s}:view())",
            expected,
        )
        c = p.static("usize", [GUARD] * (count + 1))
        p.case(
            f"    try_group_count({gs}:view(), {count}, {c}:view())\n"
            f"    last = 0\n    put_result()\n    put_usizes({c}:view())",
            [0, *(groups.count(j) for j in range(count)), GUARD],
        )
        if n and case % 4 == 0:
            # A group number past the count is Domain, before anything is written.
            c2 = p.static("usize", [GUARD] * (count + 1))
            p.case(
                f"    try_group_count({gs}:view(), {count - 1}, {c2}:view())\n"
                f"    last = 0\n    put_result()\n    put_usizes({c2}:view())",
                ["Domain", *([GUARD] * (count + 1))],
            )
    return p


# Running -----------------------------------------------------------------------


def run(
    command: list[str | Path], data: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, input=data, capture_output=True, timeout=60)


def build(compiler: Path, source: bytes, image: Path) -> None:
    made = run([compiler], source)
    if made.returncode:
        words = made.stderr.split()
        at = int(words[-1]) if words and words[-1].isdigit() else 0
        raise AssertionError(
            ("compile", made.stderr[-300:], source[max(0, at - 200) : at + 80])
        )
    image.write_bytes(made.stdout)
    image.chmod(0o700)


def check(compiler: Path, work: Path, program: Program) -> int:
    image = work / program.name
    build(compiler, program.source(), image)
    ran = run([image])
    got = ran.stdout.decode().splitlines()
    if ran.returncode or ran.stderr or got != program.expected:
        for want, have in zip(program.expected, got):
            if want != have:
                raise AssertionError((program.name, "want", want, "got", have))
        raise AssertionError(
            (program.name, ran.returncode, ran.stderr[-400:], len(got))
        )
    return len(program.expected)


TRAPS = [
    (
        "an output shorter than the input",
        "local s: [3]i64 = {1, 2, 3}\n"
        "    local o: [2]i64 = {..zero}\n    array_reverse(s:view(), o:view())",
    ),
    (
        "a bitmap shorter than its length",
        "local b: [1]u8 = {255}\n"
        "    local o: [16]usize = {..zero}\n    local n = array_where(b:view(), 9, o:view())",
    ),
    (
        "counts and cells of different lengths",
        "local c: [2]i64 = {1, 1}\n"
        "    local s: [3]i64 = {1, 2, 3}\n    local o: [8]i64 = {..zero}\n"
        "    try_replicate(c:view(), s:view(), o:view())",
    ),
    (
        "a grade without enough scratch",
        "local s: [3]i64 = {3, 2, 1}\n"
        "    local o: [3]usize = {..zero}\n    local w: [2]usize = {..zero}\n"
        "    array_grade(s:view(), o:view(), w:view())",
    ),
    (
        "a checked callback overflow inside reduce",
        "local s: [2]i64 = {9223372036854775807, 1}\n"
        "    local r = array_reduce(add_fn, 0, s:view())",
    ),
]


def main() -> None:
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 20261222
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        compiler = work / "lub1"
        built = run(["sh", ROOT / "tools/build_lub1.sh", compiler])
        if built.returncode:
            raise AssertionError(("build", built.stderr[-600:]))
        eidolon = work / "lub1-eidolon"
        built = run(["sh", ROOT / "tools/build_lub1_eidolon.sh", eidolon])
        if built.returncode:
            raise AssertionError(("build for Eidolon", built.stderr[-600:]))
        total = 0
        for make in (structure, reductions, selection, order, sets, grouping):
            program = make(rng)
            total += check(compiler, work, program)
            # The same program builds for Eidolon, reproducibly.
            first, second = run([eidolon], program.source()), run(
                [eidolon], program.source()
            )
            if (
                first.returncode
                or not first.stdout.startswith(b"\x7fELF")
                or first.stdout != second.stdout
            ):
                raise AssertionError(
                    ("Eidolon build", program.name, first.stderr[-300:])
                )
        for what, body in TRAPS:
            source = "\n".join(
                [
                    LIBRARY.read_text(),
                    PRELUDE,
                    f"systems function main(): i32\n    {body}\n    return 0\nend",
                    "",
                ]
            )
            image = work / "trap"
            build(compiler, source.encode(), image)
            ran = run([image])
            if ran.returncode != 134 or b"lub1:" not in ran.stderr:
                raise AssertionError((what, ran.returncode, ran.stderr))
        print(
            f"array kernels: {total} cases against the oracle (seed {seed}), "
            f"{len(TRAPS)} traps and reproducible Eidolon builds passed"
        )


if __name__ == "__main__":
    main()
