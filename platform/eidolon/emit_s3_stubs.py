#!/usr/bin/env python3
"""Write the Eidolon S3 stubs (s3.S) into platform_stubs() in s3.lub.

The frozen seed compiles s3.lub, so the stubs live there as bytes; s3.S is
their source. `--check` exits 1 when s3.lub does not hold what s3.S
assembles to. Needs GNU as, objcopy and nm (AS, OBJCOPY, NM to override).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLATFORM: Path = Path(__file__).resolve().parent
UNIT: Path = PLATFORM / "s3.lub"
RELOC: dict[str, tuple[str, ...]] = {
    "rel_init": ("local initialize: i64 = text_size", "x_word(0)"),
    "rel_main": ("x_reloc(3, main_id)",),
}
STUB: dict[str, str] = {"stub_" + n: n + "_stub = text_size" for n in ("exit", "read", "write", "trap")}
HEAD: str = "systems function platform_stubs(): i64\n"
TAIL: str = "systems function platform_check_image()"


def assemble() -> tuple[bytes, dict[str, int]]:
    with tempfile.TemporaryDirectory(prefix="lub-s3-stubs-") as work:
        obj: Path = Path(work) / "stub.o"
        raw: Path = Path(work) / "stub.bin"
        subprocess.run(
            [os.environ.get("AS", "as"), "--64", str(PLATFORM / "s3.S"), "-o", str(obj)], check=True
        )
        subprocess.run(
            [os.environ.get("OBJCOPY", "objcopy"), "-O", "binary", "-j", ".text", str(obj), str(raw)],
            check=True,
        )
        listing: str = subprocess.check_output(
            [os.environ.get("NM", "nm"), "--defined-only", str(obj)], text=True
        )
        symbols: dict[str, int] = {
            name: int(at, 16)
            for at, kind, name in map(str.split, listing.splitlines())
            if kind in ("t", "T")
        }
        return raw.read_bytes(), symbols


def function() -> str:
    data, symbols = assemble()
    offsets: list[tuple[int, str]] = sorted((symbols[n], n) for n in RELOC.keys() | STUB.keys())
    code: list[str] = [HEAD.rstrip("\n")]
    at: int = 0

    def emit(to: int) -> None:
        nonlocal at
        if not at <= to <= len(data):
            raise ValueError("overlapping stub label or relocation")
        for cur in range(at, to, 16):
            chunk: str = "".join(f"\\x{b:02x}" for b in data[cur : min(cur + 16, to)])
            code.append(f'    x_blob("{chunk}")')
        at = to

    for off, name in offsets:
        emit(off)
        if name in RELOC:
            if data[off + 1 : off + 5] != bytes(4) or data[off] != 0xE8:
                raise ValueError(f"{name} is not a call with a zero displacement")
            code.append('    x_blob("\\xe8")')
            code.extend("    " + line for line in RELOC[name])
            at = off + 5
        else:
            code.append("    " + STUB[name])
    emit(len(data))
    code.extend(("    return initialize", "end", "", ""))
    return "\n".join(code)


def unit_with(stubs: str) -> str:
    text: str = UNIT.read_text()
    start: int = text.index(HEAD)
    end: int = text.index(TAIL)
    return text[:start] + stubs + text[end:]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="fail if s3.lub is out of date")
    args = p.parse_args()
    wanted: str = unit_with(function())
    if args.check:
        if UNIT.read_text() != wanted:
            print("s3.lub does not match s3.S: run platform/eidolon/emit_s3_stubs.py", file=sys.stderr)
            return 1
        return 0
    UNIT.write_text(wanted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
