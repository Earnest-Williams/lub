"""Exercise the native bitmap kernel on Linux x86-64 with an independent oracle."""
import ctypes
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BYTE = ctypes.c_uint8
WORD = ctypes.c_size_t
GUARD = 0xDEADBEEF


def check(kernel, packed, length):
    data = (BYTE * len(packed))(*packed) if packed else None
    expected = [i for i in range(length) if packed[i // 8] & (1 << (i % 8))]
    for capacity in range(len(expected) + 2):
        storage = (WORD * (capacity + 2))(*([GUARD] * (capacity + 2)))
        output = ctypes.cast(ctypes.byref(storage, ctypes.sizeof(WORD)),
                             ctypes.POINTER(WORD)) if capacity else None
        count = kernel(data, length, output, capacity)
        written = expected if capacity >= len(expected) else []
        wanted = [GUARD, *written, *([GUARD] * (capacity - len(written))), GUARD]
        if count != len(expected) or list(storage) != wanted:
            raise AssertionError((packed, length, capacity, count, list(storage), wanted))


def main():
    with tempfile.TemporaryDirectory() as temporary:
        obj = Path(temporary) / "kernel.o"
        lib = Path(temporary) / "kernel.so"
        subprocess.run(["as", "--64", "-o", obj, ROOT / "systems/x86_64/bitmap_where.S"],
                       check=True)
        subprocess.run(["ld", "-shared", "-o", lib, obj], check=True)
        kernel = ctypes.CDLL(str(lib)).lub_bitmap_where
        kernel.argtypes = [ctypes.POINTER(BYTE), WORD, ctypes.POINTER(WORD), WORD]
        kernel.restype = WORD
        check(kernel, b"", 0)
        for value in range(256):
            for length in range(1, 9):
                check(kernel, bytes([value]), length)
        for packed in [bytes(range(17)), bytes([255] * 17), bytes([85, 170] * 8)]:
            for length in range(9, len(packed) * 8 + 1):
                check(kernel, packed, length)
    print("bitmap where: counts, positions and write bounds passed")


if __name__ == "__main__":
    main()
