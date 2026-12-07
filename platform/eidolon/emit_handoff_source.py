#!/usr/bin/env python3
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

PLATFORM = Path(__file__).resolve().parent
ROOT = PLATFORM.parents[1]
RELOC = {
    "rel_init": ("local initialize: i64 = text_size", "x_word(0)"),
    "rel_main": ("x_reloc(3, main_id)",),
    "rel_finish": ('x_reloc(3, handoff_fn("eidolon_handoff_finish"))',),
    "rel_buffer": ('x_reloc(3, handoff_fn("eidolon_handoff_buffer"))',),
}
STUB = {"stub_" + n: n + "_stub = text_size" for n in ("exit", "read", "write", "trap")}


def native_stub():
    with tempfile.TemporaryDirectory(prefix="lub1-handoff-") as work:
        obj = Path(work) / "stub.o"
        raw = Path(work) / "stub.bin"
        subprocess.run([os.environ.get("AS", "as"), "--64", PLATFORM / "handoff.S", "-o", obj], check=True)
        subprocess.run([os.environ.get("OBJCOPY", "objcopy"), "-O", "binary", "-j", ".text", obj, raw],
                       check=True)
        entries = subprocess.check_output([os.environ.get("NM", "nm"), "--defined-only", obj], text=True)
        symbols = {name: int(at, 16) for at, kind, name in map(str.split, entries.splitlines())
                   if kind in ("t", "T")}
        data = raw.read_bytes()
    offsets = sorted((symbols[name], name) for name in RELOC.keys() | STUB.keys())
    at = 0
    code = ["systems function platform_stubs(): i64"]

    def emit(to):
        nonlocal at
        if not at <= to <= len(data):
            raise ValueError("overlapping stub label or relocation")
        for cur in range(at, to, 16):
            chunk = "".join(f"\\x{b:02x}" for b in data[cur:min(cur + 16, to)])
            code.append(f'    x_blob("{chunk}")')
        at = to

    for off, name in offsets:
        emit(off)
        if name in RELOC:
            if data[off:off + 4] != bytes(4):
                raise ValueError(f"{name} does not reserve four bytes")
            code.extend("    " + line for line in RELOC[name])
            at += 4
        else:
            code.append("    " + STUB[name])
    emit(len(data))
    code.extend(("    return initialize", "end", ""))
    return "\n".join(code)


def unit():
    check = (PLATFORM / "s3.lub").read_text().split("\nsystems function platform_check_image()", 1)
    if len(check) != 2:
        raise ValueError("Eidolon image limit check not found")
    return (
        """systems function handoff_fn(name: []const u8): i64
    local i: i64 = 0
    while i < function_count do
        local token: i64 = i64(function_tok[i])
        if same_text(i64(token_lo[token]), i64(token_hi[token]), name) then return i end
        i = i+1
    end
    invalid()
    return 0
end

"""
        + native_stub() + "\nsystems function platform_check_image()" + check[1]
    )


def source():
    bootstrap = ROOT / "bootstrap/lub1"
    for name in (bootstrap / "manifest").read_text().splitlines():
        path = PLATFORM / "s3.lub" if name == "@platform" else bootstrap / name
        print(path.read_text(), end="")
    print((PLATFORM / "handoff.lub").read_text(), end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate the Eidolon compiler build-job sources")
    parser.add_argument("--platform-unit", action="store_true")
    if parser.parse_args().platform_unit:
        print(unit(), end="")
    else:
        source()
