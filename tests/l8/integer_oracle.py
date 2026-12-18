"""Generated integer cases for every width, checked against a Python model.

The model below is written from docs/spec/systems-types.md (Operators and
Conversions), not from lub1. It is a second, generated check beside the
hand-worked outcome tables that check_systems.py reads.
"""

import argparse
from pathlib import Path
import random
import subprocess
import tempfile

TYPES = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True), "i64": (64, True),
    "isize": (64, True), "u8": (8, False), "u16": (16, False), "u32": (32, False),
    "u64": (64, False), "usize": (64, False),
}
BINARY = ["+", "-", "*", "+%", "-%", "*%", "//", "%", "&", "|", "~", "<<", ">>"]
CALLS = ["quot", "rem"]
COMPARE = ["==", "~=", "<", "<=", ">", ">="]


class Trap(Exception):
    pass


def bounds(ty):
    bits, signed = TYPES[ty]
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def wrap(ty, value):
    bits, signed = TYPES[ty]
    value &= (1 << bits) - 1
    if signed and value >> (bits - 1):
        value -= 1 << bits
    return value


def checked(ty, value, kind="overflow"):
    low, high = bounds(ty)
    if not low <= value <= high:
        raise Trap(kind)
    return value


def floor_div(a, b):
    return a // b


def trunc_div(a, b):
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def binary(op, ty, a, b):
    bits, _ = TYPES[ty]
    if op in ("+", "-", "*"):
        return checked(ty, {"+": a + b, "-": a - b, "*": a * b}[op])
    if op in ("+%", "-%", "*%"):
        return wrap(ty, {"+%": a + b, "-%": a - b, "*%": a * b}[op])
    if op in ("//", "%", "quot", "rem"):
        if b == 0:
            raise Trap("zero divisor")
        if op == "//":
            return checked(ty, floor_div(a, b))
        if op == "%":
            return a - b * floor_div(a, b)
        q = trunc_div(a, b)
        checked(ty, q)
        return q if op == "quot" else a - b * q
    if op in ("&", "|", "~"):
        mask = (1 << bits) - 1
        x, y = a & mask, b & mask
        return wrap(ty, {"&": x & y, "|": x | y, "~": x ^ y}[op])
    if op in ("<<", ">>"):
        if not 0 <= b < bits:
            raise Trap("shift count")
        return wrap(ty, a << b) if op == "<<" else a >> b
    raise AssertionError(op)


def compare(op, a, b):
    return {"==": a == b, "~=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def operand(ty, value):
    literal = value if value < (1 << 63) else value - (1 << 64)
    return f"({literal} as {ty})"


def interesting(ty, rng):
    low, high = bounds(ty)
    pool = [low, low + 1, -1, 0, 1, 2, 3, 7, high - 1, high]
    for bits in (7, 8, 15, 16, 31, 32, 63):
        pool += [(1 << bits) - 1, 1 << bits, -(1 << bits)]
    pool = [v for v in pool if low <= v <= high]
    if rng.random() < 0.5:
        return rng.choice(pool)
    return rng.randint(low, high)


def generate(rng, count):
    cases = []
    while len(cases) < count:
        ty = rng.choice(sorted(TYPES))
        a = interesting(ty, rng)
        choice = rng.random()
        if choice < 0.6:
            op = rng.choice(BINARY + CALLS)
            if op in ("<<", ">>"):
                count_ty = rng.choice(sorted(TYPES))
                b = rng.choice([0, 1, 3, TYPES[ty][0] - 1, TYPES[ty][0], 64, -1])
                if not bounds(count_ty)[0] <= b <= bounds(count_ty)[1]:
                    continue
                text = f"{operand(ty, a)} {op} {operand(count_ty, b)}"
            else:
                b = interesting(ty, rng)
                if op in CALLS:
                    text = f"{op}({operand(ty, a)}, {operand(ty, b)})"
                else:
                    text = f"{operand(ty, a)} {op} {operand(ty, b)}"
            try:
                cases.append((text, ty, binary(op, ty, a, b)))
            except Trap as trap:
                cases.append((text, ty, trap))
        elif choice < 0.75:
            text = f"-{operand(ty, a)}"
            try:
                cases.append((text, ty, checked(ty, -a)))
            except Trap as trap:
                cases.append((text, ty, trap))
        elif choice < 0.8:
            cases.append((f"~{operand(ty, a)}", ty, wrap(ty, ~a)))
        elif choice < 0.9:
            to = rng.choice(sorted(TYPES))
            text = f"{to}({operand(ty, a)})"
            try:
                cases.append((text, to, checked(to, a, "conversion range")))
            except Trap as trap:
                cases.append((text, to, trap))
        else:
            op = rng.choice(COMPARE)
            b = interesting(ty, rng)
            cases.append((f"{operand(ty, a)} {op} {operand(ty, b)}", "bool", compare(op, a, b)))
    return cases


def run(compiler, source, image):
    built = subprocess.run([compiler], input=source.encode(), capture_output=True, timeout=30)
    if built.returncode or built.stderr:
        raise AssertionError((source[:400], built))
    image.write_bytes(built.stdout)
    image.chmod(0o700)
    return subprocess.run([image], capture_output=True, timeout=30)


def expected_text(ty, value):
    if ty == "bool":
        return "true" if value else "false"
    return operand(ty, value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--seed", type=int, default=8)
    parser.add_argument("--cases", type=int, default=4000)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    cases = generate(rng, args.cases)
    values = [c for c in cases if not isinstance(c[2], Trap)]
    traps = [c for c in cases if isinstance(c[2], Trap)]
    with tempfile.TemporaryDirectory() as raw:
        image = Path(raw) / "case"
        for start in range(0, len(values), 200):
            batch = values[start:start + 200]
            lines = ["--!lub", "systems function main(): i32"]
            for n, (text, ty, value) in enumerate(batch, 1):
                lines.append(f"  if ({text}) ~= {expected_text(ty, value)} then return {n} end")
            lines += ["  return 0", "end", ""]
            result = run(args.compiler, "\n".join(lines), image)
            if result.returncode:
                failed = batch[result.returncode - 1] if result.returncode <= len(batch) else None
                raise AssertionError((failed, result))
        for text, ty, trap in traps:
            source = f"--!lub\nsystems function main(): i32\n  local v: {ty} = {text}\n  return 0\nend\n"
            result = run(args.compiler, source, image)
            label = str(trap)
            wanted = f"{ty} overflow" if label == "overflow" else label
            if result.returncode != 134 or not result.stderr.startswith(f"lub1: {wanted}".encode()):
                raise AssertionError((text, ty, label, result))
    print(f"L8: {len(values)} generated integer results and {len(traps)} generated traps "
          f"match the model (seed {args.seed})")


if __name__ == "__main__":
    main()
