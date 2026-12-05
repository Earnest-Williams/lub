"""Guard pages and random bitmaps for lub_bitmap_where.

The bitmap ends exactly at an unmapped page, so any read past its last
byte faults. Each output buffer also ends at an unmapped page, so any
write past its capacity faults; poison values catch writes made despite a
short capacity. usage: bitmap_where_guard.py [SEED]
"""
from __future__ import annotations

import ctypes
import mmap
import random
import subprocess
import sys
import tempfile
from pathlib import Path

PAGE = mmap.PAGESIZE
libc = ctypes.CDLL(None, use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
libc.mprotect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]


def guarded(size: int) -> int:
    """Return an address with `size` usable bytes ending exactly at an unmapped page."""
    pages = (size + PAGE - 1) // PAGE + 1
    base = libc.mmap(None, pages * PAGE, 3, 0x22, -1, 0)
    assert base and base != ctypes.c_void_p(-1).value
    assert libc.mprotect(base + (pages - 1) * PAGE, PAGE, 0) == 0
    return base + (pages - 1) * PAGE - size


ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    root = ROOT
    rng = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 20261205)
    with tempfile.TemporaryDirectory() as tmp:
        obj, lib = Path(tmp) / "k.o", Path(tmp) / "k.so"
        subprocess.run(["as", "--64", "-o", obj, root / "systems/x86_64/bitmap_where.S"], check=True)
        subprocess.run(["ld", "-shared", "-o", lib, obj], check=True)
        k = ctypes.CDLL(str(lib)).lub_bitmap_where
        k.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        k.restype = ctypes.c_size_t
        cases = 0
        for _ in range(1500):
            length = rng.choice([rng.randint(0, 64), rng.randint(0, 5000), 8 * rng.randint(0, 600)])
            nbytes = (length + 7) // 8
            density = rng.random()
            packed = bytes(sum((rng.random() < density) << b for b in range(8)) for _ in range(nbytes))
            # Bitmap ends exactly at a guard page: any over-read faults.
            src = guarded(nbytes) if nbytes else 0
            ctypes.memmove(src, packed, nbytes) if nbytes else None
            expected = [i for i in range(length) if packed[i // 8] >> (i % 8) & 1]
            # Output with exactly the capacity given also ends at a guard page.
            for capacity in {len(expected), max(len(expected) - 1, 0), len(expected) + rng.randint(0, 3)}:
                out = guarded(capacity * 8) if capacity else 0
                if capacity:
                    ctypes.memset(out, 0xA5, capacity * 8)
                count = k(src, length, out, capacity)
                assert count == len(expected), (length, count, len(expected))
                got = list((ctypes.c_size_t * capacity).from_address(out)) if capacity else []
                if capacity >= len(expected):
                    assert got[:len(expected)] == expected, (length, capacity)
                    assert all(v == 0xA5A5A5A5A5A5A5A5 for v in got[len(expected):])
                else:
                    assert all(v == 0xA5A5A5A5A5A5A5A5 for v in got), "wrote despite short capacity"
                cases += 1
        print(f"bitmap where guard-page and random cases: {cases} passed")


if __name__ == "__main__":
    main()
