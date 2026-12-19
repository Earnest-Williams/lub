"""Random systems programs compiled by lub1 and by GCC, compared in one process.

Each seed generates the same program twice: as a `--!lub` chunk and as C
built with -O0 -fwrapv -ffp-contract=off, where wrapping integer
arithmetic, two's-complement casts and IEEE binary32/binary64 operations
mean the same thing. The generated forms avoid every operation that traps
in Lub, so both sides must produce the same checksum. The C harness maps
the Lub image (as tests/l9/abi.c does) and calls its `run`.
"""

import argparse
from pathlib import Path
import random
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
INTS = {"i64": "int64_t", "i32": "int32_t", "i16": "int16_t", "i8": "int8_t",
        "u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t"}
FLOATS = {"f64": "double", "f32": "float"}
WIDTH = {"i64": 64, "i32": 32, "i16": 16, "i8": 8, "u8": 8, "u16": 16, "u32": 32, "u64": 64}
CTYPE = {**INTS, **FLOATS}
PRIME = 1099511628211


class Gen:
    def __init__(self, rng):
        self.rng = rng
        self.lub = []
        self.c = []
        self.scopes = [[]]
        self.count = 0
        self.depth = 1
        self.locals = 0
        self.max_depth = rng.choice([3, 3, 5, 7])

    def fresh(self, prefix):
        self.count += 1
        return f"{prefix}{self.count}"

    def emit(self, lub, c):
        pad = "  " * self.depth
        self.lub.append(pad + lub)
        self.c.append(pad + c)

    def vars(self, ty):
        return [name for scope in self.scopes for name, t, kind in scope if t == ty and kind == "var"]

    def arrays(self, ty):
        return [name for scope in self.scopes for name, t, kind in scope if t == ty and kind == "array"]

    def literal(self, ty):
        r = self.rng
        if ty in INTS:
            bits = WIDTH[ty]
            value = r.choice([0, 1, -1, 2, 7, 127, -128, 255, 32767, -32768, 65535,
                              (1 << 31) - 1, -(1 << 31), r.getrandbits(bits)])
            value &= (1 << 64) - 1
            if value >= 1 << 63:
                value -= 1 << 64
            return f"({value} as {ty})", f"(({CTYPE[ty]})INT64_C({value}))" if value != -(1 << 63) else f"(({CTYPE[ty]})INT64_MIN)"
        if ty == "f32":
            m = r.randint(-(1 << 24), 1 << 24)
            value = struct.unpack("<f", struct.pack("<f", m * 2.0 ** r.randint(-30, 30)))[0]
            bits = struct.unpack("<I", struct.pack("<f", value))[0]
            return f"bitcast(f32, ({bits} as u32))", f"f32_of(UINT32_C({bits}))"
        mantissa = r.randint(0, 10 ** r.randint(1, 9))
        sign = r.choice(["", "-"])
        text = f"{mantissa}.{r.randint(0, 999)}e{r.randint(-12, 12)}"
        return f"({sign}{text})", f"({sign}{text})"

    def expr(self, ty, depth=0):
        r = self.rng
        if depth > self.max_depth or r.random() < 0.25:
            names = self.vars(ty)
            if names and r.random() < 0.6:
                n = r.choice(names)
                return n, n
            arrays = self.arrays(ty)
            if arrays and r.random() < 0.3:
                a = r.choice(arrays)
                il, ic = self.expr("i64", depth + 2)
                return f"{a}[{il} & 7]", f"{a}[({ic}) & 7]"
            return self.literal(ty)
        if ty in INTS:
            pick = r.random()
            if pick < 0.5:
                op = r.choice(["+%", "-%", "*%", "&", "|", "~"])
                cop = {"+%": "+", "-%": "-", "*%": "*", "&": "&", "|": "|", "~": "^"}[op]
                al, ac = self.expr(ty, depth + 1)
                bl, bc = self.expr(ty, depth + 1)
                return f"({al} {op} {bl})", f"(({CTYPE[ty]})({ac} {cop} {bc}))"
            if pick < 0.65:
                k = r.randrange(WIDTH[ty])
                op = r.choice(["<<", ">>"])
                al, ac = self.expr(ty, depth + 1)
                if op == "<<":
                    ac = f"((uint64_t)(int64_t)({ac}))"
                return f"({al} {op} {k})", f"(({CTYPE[ty]})({ac} {op} {k}))"
            if pick < 0.72:
                al, ac = self.expr(ty, depth + 1)
                return f"(~{al})", f"(({CTYPE[ty]})~({ac}))"
            if pick < 0.88:
                src = r.choice(sorted(INTS))
                al, ac = self.expr(src, depth + 1)
                return f"({al} as {ty})", f"(({CTYPE[ty]})({ac}))"
            if pick < 0.95:
                al, ac = self.expr(ty, depth + 1)
                bl, bc = self.expr(ty, depth + 1)
                divisor_l = f"(({bl} & (63 as {ty})) | (1 as {ty}))"
                divisor_c = f"(({CTYPE[ty]})(({bc} & 63) | 1))"
                return f"({al} // {divisor_l})", f"floordiv_{ty}({ac}, {divisor_c})"
            fl, fc = self.expr("f64", depth + 1)
            return f"(canon64({fl}) as {ty})", f"(({CTYPE[ty]})canon64({fc}))"
        pick = r.random()
        if ty == "f64" and pick < 0.12:
            al, ac = self.expr("i64", depth + 1)
            bl, bc = self.expr("f64", depth + 1)
            dl, dc = self.expr("f32", depth + 1)
            choice = r.choice(["lin", "quad", "cb", "viewsum"])
            if choice == "cb":
                return f"cb({bl}, {al})", f"cb_c({bc}, {ac})"
            if choice == "viewsum":
                arrays = self.arrays("f64")
                if arrays:
                    a = r.choice(arrays)
                    lo = r.randrange(8)
                    hi = r.randrange(lo, 9)
                    return f"vsum({a}:sub({lo}, {hi}), {bl})", f"vsum_c({a} + {lo}, {hi - lo}, {bc})"
                choice = "lin"
            return f"{choice}({al}, {bl}, {dl})", f"{choice}({ac}, {bc}, {dc})"
        if pick < 0.6:
            op = r.choice(["+", "-", "*", "/"])
            al, ac = self.expr(ty, depth + 1)
            bl, bc = self.expr(ty, depth + 1)
            return f"({al} {op} {bl})", f"(({CTYPE[ty]})({ac} {op} {bc}))"
        if pick < 0.75:
            al, ac = self.expr(ty, depth + 1)
            return f"(-{al})", f"(({CTYPE[ty]})-({ac}))"
        if pick < 0.9:
            src = r.choice(["i64", "i32", "u64", "u8", "i16"])
            al, ac = self.expr(src, depth + 1)
            return f"{ty}({al})", f"(({CTYPE[ty]})({ac}))"
        other = "f32" if ty == "f64" else "f64"
        al, ac = self.expr(other, depth + 1)
        return f"{ty}({al})", f"(({CTYPE[ty]})({ac}))"

    def mix(self, name, ty):
        if ty in INTS:
            self.emit(f"h = (h *% {PRIME}) ~ ({name} as u64)", f"h = (h * UINT64_C({PRIME})) ^ (uint64_t)({name});")
        elif ty == "f64":
            self.emit(f"h = (h *% {PRIME}) ~ canon64({name})", f"h = (h * UINT64_C({PRIME})) ^ canon64({name});")
        else:
            self.emit(f"h = (h *% {PRIME}) ~ canon32({name})", f"h = (h * UINT64_C({PRIME})) ^ canon32({name});")

    def condition(self):
        ty = self.rng.choice(["i64", "u8", "i16", "u64", "f64", "f32"])
        op = self.rng.choice(["<", "<=", ">", ">=", "==", "~="])
        al, ac = self.expr(ty, 2)
        bl, bc = self.expr(ty, 2)
        cop = "!=" if op == "~=" else op
        return f"{al} {op} {bl}", f"{ac} {cop} {bc}"

    def statement(self, budget):
        r = self.rng
        ty = r.choice(sorted(CTYPE))
        pick = r.random()
        if pick < 0.3 and self.locals < 100:
            name = self.fresh("v")
            el, ec = self.expr(ty)
            self.emit(f"local {name}: {ty} = {el}", f"{CTYPE[ty]} {name} = {ec};")
            self.scopes[-1].append((name, ty, "var"))
            self.locals += 1
            self.mix(name, ty)
        elif pick < 0.5 and self.vars(ty):
            name = r.choice(self.vars(ty))
            el, ec = self.expr(ty)
            self.emit(f"{name} = {el}", f"{name} = {ec};")
            self.mix(name, ty)
        elif pick < 0.58 and self.locals < 100:
            name = self.fresh("a")
            self.emit(f"local {name}: [8]{ty} = {{..zero}}", f"{CTYPE[ty]} {name}[8] = {{0}};")
            self.scopes[-1].append((name, ty, "array"))
            self.locals += 1
        elif pick < 0.7 and self.arrays(ty):
            a = r.choice(self.arrays(ty))
            il, ic = self.expr("i64", 2)
            el, ec = self.expr(ty)
            self.emit(f"{a}[{il} & 7] = {el}", f"{a}[({ic}) & 7] = {ec};")
            self.mix(f"{a}[7]", ty)
        elif pick < 0.78 and self.arrays(ty) and self.locals < 100:
            a = r.choice(self.arrays(ty))
            p = self.fresh("p")
            k = r.randrange(8)
            el, ec = self.expr(ty)
            self.emit(f"local {p}: *{ty} = &{a}[{k}]", f"{CTYPE[ty]} *{p} = &{a}[{k}];")
            self.locals += 1
            self.emit(f"{p}.* = {el}", f"*{p} = {ec};")
            self.mix(f"{a}[{k}]", ty)
        elif pick < 0.82 and self.locals < 98:
            name = self.fresh("q")
            al, ac = self.expr("i64", 2)
            bl, bc = self.expr("f64", 2)
            self.emit(f"local {name}: Rec = Rec{{x = {al}, y = {bl}, z = f32(0), w = (3 as u16)}}",
                      f"struct Rec {name} = {{ {ac}, {bc}, 0.0f, 3 }};")
            ptr = self.fresh("rp")
            self.emit(f"local {ptr}: *Rec = &{name}", f"struct Rec *{ptr} = &{name};")
            self.locals += 2
            el, ec = self.expr("f64", 2)
            self.emit(f"poke({ptr}, {el})", f"poke_c({ptr}, {ec});")
            self.emit(f"{ptr}.w = {ptr}.w +% (5 as u16)", f"{ptr}->w = (uint16_t)({ptr}->w + 5);")
            for field, fty in (("x", "i64"), ("y", "f64"), ("z", "f32"), ("w", "u16")):
                self.mix(f"{name}.{field}", fty)
        elif pick < 0.88 and budget > 2:
            cl, cc = self.condition()
            self.emit(f"if {cl} then", f"if ({cc}) {{")
            self.block(budget // 2)
            self.emit("else", "} else {")
            self.block(budget // 2)
            self.emit("end", "}")
        elif pick < 0.95 and budget > 2 and self.locals < 100:
            counter = self.fresh("c")
            limit = r.randint(1, 4)
            self.emit(f"local {counter}: i64 = 0", f"int64_t {counter} = 0;")
            self.locals += 1
            self.emit(f"while {counter} < {limit} do", f"while ({counter} < {limit}) {{")
            self.block(budget // 2)
            self.depth += 1
            self.emit(f"{counter} = {counter} + 1", f"{counter} = {counter} + 1;")
            self.depth -= 1
            self.emit("end", "}")
        else:
            fn = r.choice(["mixf", "mixr"])
            al, ac = self.expr("i64", 2)
            bl, bc = self.expr("f64", 2)
            dl, dc = self.expr("f32", 2)
            el, ec = self.expr("u16", 2)
            name = self.fresh("r")
            if fn == "mixf" or self.locals >= 100:
                self.emit(f"h = (h *% {PRIME}) ~ canon64(table[{al} & 1]({al}, {bl}, {dl}))",
                          f"h = (h * UINT64_C({PRIME})) ^ canon64(table[({ac}) & 1]({ac}, {bc}, {dc}));")
            else:
                self.emit(f"local {name}: Rec = shuffle(Rec{{x = {al}, y = {bl}, z = {dl}, w = {el}}}, {bl})",
                          f"struct Rec {name} = shuffle((struct Rec){{ {ac}, {bc}, {dc}, {ec} }}, {bc});")
                self.locals += 1
                for field, fty in (("x", "i64"), ("y", "f64"), ("z", "f32"), ("w", "u16")):
                    self.mix(f"{name}.{field}", fty)

    def block(self, budget):
        self.depth += 1
        self.scopes.append([])
        for _ in range(max(1, budget)):
            self.statement(budget - 1)
        self.scopes.pop()
        self.depth -= 1


LUB_PRELUDE = """--!lub
struct Rec
  x: i64
  y: f64
  z: f32
  w: u16
end

systems function canon64(v: f64): u64
  if v ~= v then return 0x7ff8000000000000 end
  return bitcast(u64, v)
end

systems function canon32(v: f32): u64
  if v ~= v then return 0x7fc00000 end
  return u64(bitcast(u32, v))
end

systems function lin(a: i64, b: f64, c: f32): f64
  return f64(a) * 0.5 + b - f64(c)
end

systems function quad(a: i64, b: f64, c: f32): f64
  return b * b + f64(c) * f64(a & 15)
end

systems function shuffle(r: Rec, k: f64): Rec
  return Rec{x = r.x +% 1, y = r.y * k, z = r.z - f32(r.y), w = r.w ~ (7 as u16)}
end

systems function vsum(v: []const f64, k: f64): f64
  local t: f64 = k
  local i: usize = 0
  while i < #v do
    t = t * 0.5 + v[i]
    i = i + 1
  end
  return t
end

systems function poke(p: *Rec, v: f64)
  p.y = p.y - v
  p.z = f32(p.x & 255) * 0.5
  p.x = p.x *% 3
end

systems function main(): i32
  return 0
end

systems function run(cb: fn(f64, i64): f64): u64
  local h: u64 = 1469598103934665603
  local table: [2]fn(i64, f64, f32): f64 = {lin, quad}
"""

C_PRELUDE = r"""
struct Rec { int64_t x; double y; float z; uint16_t w; };
static uint64_t bits64(double v) { uint64_t b; memcpy(&b, &v, 8); return b; }
static float f32_of(uint32_t b) { float v; memcpy(&v, &b, 4); return v; }
static uint64_t canon64(double v) { return v != v ? UINT64_C(0x7ff8000000000000) : bits64(v); }
static uint64_t canon32(float v) { uint32_t b; memcpy(&b, &v, 4); return v != v ? 0x7fc00000 : b; }
static double vsum_c(const double *v, size_t n, double k)
{
    double t = k;
    for (size_t i = 0; i < n; i++) t = t * 0.5 + v[i];
    return t;
}
static void poke_c(struct Rec *p, double v)
{
    p->y = p->y - v;
    p->z = (float)(p->x & 255) * 0.5f;
    p->x = p->x * 3;
}
static double cb_c(double a, int64_t b)
{
    if ((uintptr_t)__builtin_frame_address(0) % 16 != 0) abort();
    return a * 0.75 - (double)(b & 1023);
}
static double lin(int64_t a, double b, float c) { return (double)a * 0.5 + b - (double)c; }
static double quad(int64_t a, double b, float c) { return b * b + (double)c * (double)(a & 15); }
static struct Rec shuffle(struct Rec r, double k)
{
    return (struct Rec){ r.x + 1, r.y * k, (float)(r.z - (float)r.y), (uint16_t)(r.w ^ 7) };
}
"""


def c_floordivs():
    lines = []
    for ty, cty in INTS.items():
        lines.append(f"static {cty} floordiv_{ty}({cty} a, {cty} b) {{ {cty} q = ({cty})(a / b); "
                     f"if (({cty})(a % b) != 0 && ((a < 0) != (b < 0))) q = ({cty})(q - 1); return q; }}")
    return "\n".join(lines) + "\n"


def program(seed, size):
    gen = Gen(random.Random(seed))
    for _ in range(size):
        gen.statement(4)
    lub = LUB_PRELUDE + "\n".join(gen.lub) + "\n  return h\nend\n"
    c = (C_PRELUDE + c_floordivs() + "static uint64_t c_run(void)\n{\n    uint64_t h = UINT64_C(1469598103934665603);\n"
         "    double (*table[2])(int64_t, double, float) = { lin, quad };\n" + "\n".join(gen.c) + "\n    return h;\n}\n")
    return lub, c


def harness(c_body):
    abi = (HERE / "abi.c").read_text()
    head = abi[:abi.index("struct Mix {")]
    helpers = abi[abi.index("static const uint8_t *input_image;"):abi.index("static double c_combine")]
    return head + c_body + helpers + r"""
int main(int argc, char **argv)
{
    verify(argc == 2, "usage: differential ELF");
    const Elf64_Ehdr *header = map_image(argv[1]);
    uint64_t (*run)(double (*)(double, int64_t)) = (void *)lookup(header, "run");
    uint64_t lub = run(cb_c), c = c_run();
    printf("%016llx %016llx\n", (unsigned long long)lub, (unsigned long long)c);
    return lub != c;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--seeds", type=int, default=40)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--size", type=int, default=30)
    parser.add_argument("--keep", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as raw:
        work = Path(raw)
        for seed in range(args.first, args.first + args.seeds):
            lub, c = program(seed, args.size)
            built = subprocess.run([args.compiler], input=lub.encode(), capture_output=True, timeout=60)
            if built.returncode or built.stderr:
                if args.keep:
                    (args.keep / f"seed{seed}.lub").write_text(lub)
                raise AssertionError((seed, built.stderr.decode()))
            image = work / "image"
            image.write_bytes(built.stdout)
            source = work / "host.c"
            source.write_text(harness(c))
            host = work / "host"
            made = subprocess.run(["gcc", "-std=c11", "-O0", "-fwrapv", "-ffp-contract=off", "-w", "-o", host, source],
                                  capture_output=True)
            if made.returncode:
                raise AssertionError((seed, made.stderr.decode()[:2000]))
            run = subprocess.run([host, image], capture_output=True, timeout=60)
            if run.returncode < 0:
                if args.keep:
                    (args.keep / f"seed{seed}.lub").write_text(lub)
                    (args.keep / f"seed{seed}.c").write_text(c)
                raise AssertionError((seed, f"host died with signal {-run.returncode}"))
            if run.returncode:
                if args.keep:
                    (args.keep / f"seed{seed}.lub").write_text(lub)
                    (args.keep / f"seed{seed}.c").write_text(c)
                raise AssertionError((seed, run.stdout.decode(), run.stderr.decode()))
    print(f"L9: {args.seeds} random programs (size {args.size}) agree between lub1 and GCC")


if __name__ == "__main__":
    main()
