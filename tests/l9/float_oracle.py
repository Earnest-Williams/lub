"""Generated f32 and f64 cases checked against a Python model.

The model uses Python floats (binary64), math.fmod and exact integer and
fraction arithmetic for binary32 rounding. It is written from
docs/spec/systems-types.md, not from lub1.
"""

import argparse
from fractions import Fraction
import math
from pathlib import Path
import random
import struct
import subprocess
import tempfile

INF = float("inf")


def bits64(x):
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def from64(b):
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def bits32(x):
    """Bits of a binary64 value that is exactly a binary32 value (or inf/NaN)."""
    if math.isnan(x):
        return 0x7FC00000
    if math.isinf(x):
        return 0x7F800000 if x > 0 else 0xFF800000
    return struct.unpack("<I", struct.pack("<f", x))[0]


def from32(b):
    return struct.unpack("<f", struct.pack("<I", b))[0]


def round_fraction(value, p, emax):
    """Round an exact rational to binary(p, emax), ties to even; returns a Python float."""
    if value == 0:
        return 0.0
    sign = -1.0 if value < 0 else 1.0
    value = abs(value)
    emin = 1 - emax
    e = value.numerator.bit_length() - value.denominator.bit_length()
    if Fraction(2) ** e > value:
        e -= 1
    if Fraction(2) ** (e + 1) <= value:
        e += 1
    e = max(e, emin)
    unit = Fraction(2) ** (e - p + 1)
    q, r = divmod(value, unit)
    q = int(q)
    if r > unit / 2 or (r == unit / 2 and q % 2 == 1):
        q += 1
    result = q * unit
    if result >= Fraction(2) ** (emax + 1):
        return sign * INF
    return sign * float(result)


def to32(x):
    if math.isnan(x) or math.isinf(x) or x == 0:
        return x
    return round_fraction(Fraction(x), 24, 127)


def floor_value(q):
    if math.isnan(q) or math.isinf(q) or q == 0:
        return q
    if -1 < q < 0:
        return -1.0
    return float(math.floor(q))


def divide(a, b):
    if b == 0:
        if a == 0 or math.isnan(a):
            return math.nan
        negative = (math.copysign(1, a) < 0) != (math.copysign(1, b) < 0)
        return -INF if negative else INF
    return a / b


def modulo(a, b):
    if math.isnan(a) or math.isnan(b) or math.isinf(a) or b == 0:
        return math.nan
    m = math.fmod(a, b)
    if (m > 0 and b < 0) or (m < 0 and b > 0):
        m += b
    return m


def operate(op, a, b, single):
    fix = to32 if single else (lambda x: x)
    if op == "+":
        return fix(a + b)
    if op == "-":
        return fix(a - b)
    if op == "*":
        return fix(a * b)
    if op == "/":
        return fix(divide(a, b))
    if op == "//":
        return floor_value(fix(divide(a, b)))
    if op == "%":
        return fix(modulo(a, b))
    raise AssertionError(op)


def operand(ty, value):
    if ty == "f32":
        return f"bitcast(f32, ({bits32(value)} as u32))"
    b = bits64(value)
    literal = b if b < 1 << 63 else b - (1 << 64)
    return f"bitcast(f64, ({literal} as u64))"


def interesting(rng, single):
    pool = [0.0, -0.0, 1.0, -1.0, 0.5, 1.5, -2.5, 3.0, 7.5, 1e-300, 5e-324, 1e300, INF, -INF,
            math.nan, 2.0 ** 52, 2.0 ** 53 + 2, -(2.0 ** 63), 2.0 ** 64, 0.1, 1 / 3, 255.9,
            -0.9, 16777217.0, 2147483647.5, -2147483648.75, 4294967295.5]
    if rng.random() < 0.4:
        x = rng.choice(pool)
    elif rng.random() < 0.5:
        x = rng.uniform(-1e6, 1e6)
    else:
        x = from64(rng.getrandbits(64))
    return to32(x) if single else x


INTEGERS = {"i8": (-128, 127), "i16": (-32768, 32767), "i32": (-(1 << 31), (1 << 31) - 1),
            "i64": (-(1 << 63), (1 << 63) - 1), "u8": (0, 255), "u16": (0, 65535),
            "u32": (0, (1 << 32) - 1), "u64": (0, (1 << 64) - 1), "usize": (0, (1 << 64) - 1),
            "isize": (-(1 << 63), (1 << 63) - 1)}


def integer_operand(ty, value):
    literal = value if value < 1 << 63 else value - (1 << 64)
    return f"({literal} as {ty})"


def generate(rng, count):
    cases = []
    while len(cases) < count:
        single = rng.random() < 0.4
        ty = "f32" if single else "f64"
        a, b = interesting(rng, single), interesting(rng, single)
        pick = rng.random()
        if pick < 0.55:
            op = rng.choice(["+", "-", "*", "/", "//", "%"])
            cases.append(("value", ty, f"{operand(ty, a)} {op} {operand(ty, b)}", operate(op, a, b, single)))
        elif pick < 0.7:
            op = rng.choice(["==", "~=", "<", "<=", ">", ">="])
            result = {"==": a == b, "~=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
            cases.append(("bool", "bool", f"{operand(ty, a)} {op} {operand(ty, b)}", result))
        elif pick < 0.75:
            other = "f64" if single else "f32"
            cases.append(("value", other, f"{other}({operand(ty, a)})", a if single else to32(a)))
        elif pick < 0.88:
            target = rng.choice(sorted(INTEGERS))
            low, high = INTEGERS[target]
            if math.isnan(a) or math.isinf(a) or not low <= math.trunc(a) <= high:
                cases.append(("trap", target, f"{target}({operand(ty, a)})", None))
            else:
                cases.append(("int", target, f"{target}({operand(ty, a)})", math.trunc(a)))
        else:
            source = rng.choice(sorted(INTEGERS))
            low, high = INTEGERS[source]
            value = rng.choice([low, high, 0, 1, -1, (1 << 53) + 1, (1 << 24) + 1, rng.randint(low, high)])
            if not low <= value <= high:
                continue
            exact = round_fraction(Fraction(value), 24, 127) if single else round_fraction(Fraction(value), 53, 1023)
            cases.append(("value", ty, f"{ty}({integer_operand(source, value)})", exact))
    return cases


def literal_cases(rng, count):
    cases = []
    for _ in range(count):
        digits = rng.randint(1, 17)
        mantissa = str(rng.randint(10 ** (digits - 1), 10 ** digits - 1))
        point = rng.randint(1, digits)
        exponent = rng.choice([rng.randint(-330, 310), rng.randint(-50, 50), rng.randint(-46, 39)])
        text = f"{mantissa[:point]}.{mantissa[point:] or '0'}e{exponent}"
        single = rng.random() < 0.4
        exact = Fraction(text)
        value = round_fraction(exact, 24, 127) if single else round_fraction(exact, 53, 1023)
        cases.append(("literal", "f32" if single else "f64", text, value))
    return cases


def expect(kind, ty, value):
    if kind == "bool":
        return "v == true" if value else "v == false"
    if kind == "int":
        return f"v == {integer_operand(ty, value)}"
    if math.isnan(value):
        return "v ~= v"
    if ty == "f32":
        return f"bitcast(u32, v) == {bits32(value)}"
    return f"bitcast(u64, v) == ({bits64(value) - (1 << 64) if bits64(value) >= 1 << 63 else bits64(value)} as u64)"


def run(compiler, source, image):
    built = subprocess.run([compiler], input=source.encode(), capture_output=True, timeout=30)
    if built.returncode or built.stderr:
        raise AssertionError((source[:500], built))
    image.write_bytes(built.stdout)
    image.chmod(0o700)
    return subprocess.run([image], capture_output=True, timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--seed", type=int, default=9)
    parser.add_argument("--cases", type=int, default=3000)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    cases = generate(rng, args.cases) + literal_cases(rng, args.cases // 3)
    values = [c for c in cases if c[0] != "trap"]
    traps = [c for c in cases if c[0] == "trap"]
    with tempfile.TemporaryDirectory() as raw:
        image = Path(raw) / "case"
        for start in range(0, len(values), 100):
            batch = values[start:start + 100]
            lines = ["--!lub", "systems function main(): i32"]
            for n, (kind, ty, text, value) in enumerate(batch, 1):
                lines.append("  if true then")
                lines.append(f"    local v: {ty} = {text}")
                lines.append(f"    if not ({expect(kind, ty, value)}) then return {n} end")
                lines.append("  end")
            lines += ["  return 0", "end", ""]
            result = run(args.compiler, "\n".join(lines), image)
            if result.returncode:
                failed = batch[result.returncode - 1] if result.returncode <= len(batch) else None
                raise AssertionError((failed, result))
        for _, ty, text, _ in traps:
            source = f"--!lub\nsystems function main(): i32\n  local v: {ty} = {text}\n  return 0\nend\n"
            result = run(args.compiler, source, image)
            if result.returncode != 134 or not result.stderr.startswith(f"lub1: conversion range '{ty}'".encode()):
                raise AssertionError((text, result))
    print(f"L9: {len(values)} generated float results (including literals) and {len(traps)} "
          f"conversion traps match the model (seed {args.seed})")


if __name__ == "__main__":
    main()
