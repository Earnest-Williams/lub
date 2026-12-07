import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "j7"
QUAL = "x86_64.avx2."
VEC = QUAL + "v256"
LOAD = QUAL + "loadu"
XOR = QUAL + "xor"
STORE = QUAL + "storeu"
INPUT_HASH = "f8ab458d6d662c1a29a43c51d2db74e94b04cbd28ff6c59e77c0e1eda4c2578d"
DATA_DECL = "systems static data: [128]u8 = {..zero}\n"
SCALAR_FN = "systems function scalar(): i32 return 7 end\n"
M64 = (1 << 64) - 1


def run(*argv, **kwargs):
    return subprocess.run(argv, cwd=ROOT, capture_output=True, timeout=30, **kwargs)


def vectors():
    state = 0x4C75624569646F6E
    canonical = bytearray(b"EIDXOR01")
    for _ in range(11 * 128):
        state ^= state >> 12
        state ^= (state << 25) & M64
        state ^= state >> 27
        canonical.append(((state * 0x2545F4914F6CDD1D) & M64) >> 56)
    assert len(canonical) == 1416
    assert hashlib.sha256(canonical).hexdigest() == INPUT_HASH
    expected = bytearray()
    canary = bytes([0xA5]) * 16
    for at in range(8, len(canonical), 128):
        a, b = canonical[at : at + 64], canonical[at + 64 : at + 128]
        expected.extend(canary)
        expected.extend(bytes(x ^ y for x, y in zip(a, b)))
        expected.extend(canary)
    assert len(expected) == 1056
    return bytes(canonical), bytes(expected)


def make_compiler(dest, profile):
    p = run("sh", ROOT / "tools" / "build_lub1.sh", dest,
            env=os.environ | {"LUB1_HARDWARE_PROFILE": profile})
    assert p.returncode == 0 and p.stderr == b"", p


def source(body, prefix=DATA_DECL):
    return f"--!lub\n{prefix}systems function main(): i32\n{body}\nend\n".encode()


def elf(compiler, contents, dest):
    p = run(compiler, input=contents)
    assert p.returncode == 0 and p.stderr == b"" and p.stdout.startswith(b"\x7fELF"), p
    dest.write_bytes(p.stdout)
    dest.chmod(0o700)
    return dest


def refuse(compiler, contents, diagnostic, site=None):
    p = run(compiler, input=contents)
    assert p.returncode == 1 and p.stdout == b"", p
    match = re.fullmatch(rb"lub1: (.+) at byte ([0-9]+)\n", p.stderr)
    assert match and match[1].decode() == diagnostic, (p, diagnostic)
    if site:
        position = int(match[2])
        assert contents[position:].startswith(site.encode()), (position, contents, site)


def object_code(artifact, function=None):
    opt = "-d" if function is None else f"--disassemble={function}"
    p = run("objdump", opt, artifact)
    assert p.returncode == 0 and p.stderr == b"", p
    return [
        (m[1].decode(), m[2].decode())
        for m in re.finditer(rb"^\s+[0-9a-f]+:\t(?:[0-9a-f]{2} +)+ *\t(\w+) *([^\n]*)$", p.stdout, re.M)
    ]


def test_vectors(scalar, avx, directory):
    canonical, expected = vectors()
    common = (FIXTURES / "xor-common.lub").read_bytes()
    scalar_text = common + (FIXTURES / "xor-scalar.lub").read_bytes()
    vector_text = common + (FIXTURES / "xor-avx2.lub").read_bytes()
    a = elf(scalar, scalar_text, directory / "scalar")
    b = elf(avx, vector_text, directory / "vector")
    c = elf(avx, scalar_text, directory / "scalar_on_avx")
    assert a.read_bytes() == c.read_bytes()
    for program in (a, b):
        p = run(program, input=canonical)
        assert (p.returncode, p.stdout, p.stderr) == (0, expected, b""), p
        for malformed in (canonical[:-1], canonical + b"\0", b"?" + canonical[1:]):
            p = run(program, input=malformed)
            assert p.returncode != 0 and p.stdout == b"" and p.stderr == b"", p
    assert not any(op.startswith("v") for op, _ in object_code(a))
    variant = object_code(b, "xor_block")
    assert sum(op == "vmovdqu" for op, _ in variant) == 3, variant
    assert any(op == "vpxor" for op, _ in variant), variant
    assert all("(%rbp)" not in args and "(%rsp)" not in args for op, args in variant if op.startswith("v"))
    refuse(scalar, vector_text, f"{LOAD} requires AVX2", LOAD)
    print(f"11 J7 cases per variant, 1,056 exact result bytes, canonical vector SHA-256 {INPUT_HASH}")


def test_bounds(avx, output):
    for operation in (LOAD, STORE):
        for i in (*range(33, 64), -1, 9223372036854775807, None, 32):
            index = "(-1 as usize)" if i is None else str(i)
            sub = "data:sub(8,72)"
            if operation == LOAD:
                expr = f"local v = {LOAD}({sub}, {index})"
            else:
                expr = f"local v = {LOAD}({sub}, 0)\n{STORE}({sub}, {index}, v)"
            program = elf(avx, source(f"{expr}\nreturn 0"), output)
            p = run(program)
            if i == 32:
                assert p.returncode == 0 and p.stderr == b"", (i, expr, p)
            else:
                assert p.returncode == 134 and p.stdout == b"", (i, expr, p)
                assert re.fullmatch(rb"lub1: index out of bounds at byte [0-9]+\n", p.stderr), p
        expr = f"local v = {LOAD}(data:sub(0,31), 0)\nreturn 0"
        if operation == STORE:
            expr = f"local v = {LOAD}(data:view(), 0)\n{STORE}(data:sub(0,31), 0, v)\nreturn 0"
        p = run(elf(avx, source(expr), output))
        assert p.returncode == 134 and b"index out of bounds" in p.stderr, p
    print("Checked loads/stores reject all 1–31 byte overruns, short views, negative and huge unsigned indices")


def test_type_rules(scalar, avx):
    definitions = [
        f"systems function abi(a: {VEC}) end\n",
        f"systems function abi(): {VEC} end\n",
        f"systems static v: {VEC} = {{..zero}}\n",
        f"systems static v: [1]{VEC} = {{..zero}}\n",
        f"struct Record\n field: {VEC}\nend\n",
        f"systems function abi(a: *{VEC}) end\n",
        f"systems function abi(a: []const {VEC}) end\n",
    ]
    for prefix in definitions:
        refuse(avx, source("return 0", prefix), f"{VEC} is local-only", VEC)
    invalid = [
        f"local v = {LOAD}(data:view(), 0)\nscalar(v)\nreturn 0",
        f"local v = {LOAD}(data:view(), 0)\nreturn v",
        f"local v = {LOAD}(data:view(), 0)\ndata[0] = v\nreturn 0",
        f"local v = {XOR}(1, 1)\nreturn 0",
    ]
    for body in invalid:
        refuse(avx, source(body, DATA_DECL + "systems function scalar(arg: i64) end\n"),
               f"{VEC} type mismatch")
    refuse(avx, source(f'local v = {LOAD}(data:view(), 0)\n{STORE}("immutable", 0, v)\nreturn 0'),
           f"{STORE} requires a mutable byte view", STORE)
    refuse(avx, source(f"local v = {LOAD}(42, 0)\nreturn 0"), f"{LOAD} requires a byte view", LOAD)
    for intrinsic, body in (
        (LOAD, f"local v: {VEC} = {LOAD}(data:view(), 0)"),
        (XOR, f"local v = {XOR}(1, 1)"),
        (STORE, f'{STORE}("immutable", 0, 1)'),
    ):
        refuse(scalar, source(f"{body}\nreturn 0"), f"{intrinsic} requires AVX2", intrinsic)
    driver = ROOT / "tools" / "build_lub1.sh"
    p = run("sh", driver, "/does-not-get-created", env=os.environ | {"LUB1_HARDWARE_PROFILE": "avx3"})
    assert p.returncode == 2 and p.stderr == b"unknown Lub hardware profile: avx3\n", p
    print("All three profile refusals and 13 local-only/opaque/mutability refusals produce no ELF")


def test_liveness(avx, output):
    load = f"local v = {LOAD}(data:view(), 0)"
    use = f"{STORE}(data:view(), 32, v)"
    for body in (
        f"{load}\nscalar()\n{use}",
        f"{load}\nif data[0] == 0 then scalar() else {use} end\n{use}",
        f"{load}\nwhile data[0] ~= 3 do {use} scalar() end",
        f"local v = {XOR}({LOAD}(data:view(), 0), {LOAD}(data:view(), scalar()))\n{use}",
    ):
        refuse(avx, source(f"{body}\nreturn 0", DATA_DECL + SCALAR_FN),
               f"{VEC} live across call", "scalar()")
    for body in (
        f"scalar()\n{load}\n{use}\nscalar()",
        f"{load}\nscalar()\nv = {LOAD}(data:view(), 0)\n{use}",
        f"{load}\nif data[0] == 1 then scalar() else {use} end",
        f"{load}\nif data[0] == 1 then scalar() return 1 end\n{use}",
        f"local i: i64 = 0\nwhile i < 2 do {load} {use} scalar() i = i+1 end",
        f"{load}\nif data[0] == 1 then sys_exit(1) end\n{use}",
        f"{load}\nlocal copy = v\nv = {LOAD}(data:view(), 32)\n{STORE}(data:view(), 0, copy)",
    ):
        a = elf(avx, source(f"{body}\nreturn 0", DATA_DECL + SCALAR_FN), output)
        p = run(a)
        assert p.returncode == 0 and p.stderr == b"", (body, p)
        insns = object_code(a, "main")
        saw_ret = False
        for idx, (op, _) in enumerate(insns):
            if op == "call":
                assert insns[idx - 1][0] == "vzeroupper", insns
            elif op == "ret":
                assert [a[0] for a in insns[idx - 2 : idx]] == ["vzeroupper", "leave"], insns
                saw_ret = True
        assert saw_ret
        assert not any(op.startswith("v") for op, _ in object_code(a, "scalar"))
    print("Liveness follows branches, loops, assignments and nested expressions; objdump verifies call/return cleanup")


def test_registers(avx, output):
    values = "\n".join(f"local v{i} = {LOAD}(data:view(), {i})" for i in reversed(range(8)))
    pairs = "\n".join(
        f"v{i} = v{i + 1}\n{STORE}(data:view(), {i + 32}, v{i})" for i in range(7)
    )
    init = "\n".join(f"data[{i}] = {5 + i}" for i in range(8))
    high = elf(avx, source(f"{init}\n{values}\n{pairs}\nreturn i32(data[38])"), output)
    p = run(high)
    assert p.returncode == 12 and p.stderr == b"", p
    assert any(op == "vmovdqu" and "%ymm7" in args for op, args in object_code(high, "main"))
    refuse(avx, source(f"{values}\nlocal extra = {LOAD}(data:view(), 8)\nreturn 0"),
           f"{VEC} YMM register limit exceeded")
    print("All eight bootstrap YMM registers encode correctly; excess register pressure is refused without spilling")


def main():
    with tempfile.TemporaryDirectory(prefix="lub-j7-") as folder:
        directory = Path(folder)
        scalar = directory / "lub1-scalar"
        avx = directory / "lub1-avx2"
        make_compiler(scalar, "scalar")
        make_compiler(avx, "avx2")
        assert hashlib.sha256(scalar.read_bytes()).digest() != hashlib.sha256(avx.read_bytes()).digest()
        test_vectors(scalar, avx, directory)
        test_bounds(avx, directory / "probe")
        test_type_rules(scalar, avx)
        test_liveness(avx, directory / "probe")
        test_registers(avx, directory / "probe")


if __name__ == "__main__":
    main()
