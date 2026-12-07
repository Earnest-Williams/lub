#!/usr/bin/env python3
from hashlib import sha256
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PLATFORM = ROOT / "platform/eidolon"

PROBE = b"""
systems static source_bytes: [1]u8 = {..zero}
systems static source_size: i64 = 0
systems static probe_buffer: [13]u8 = {..zero}

systems function send_all(fd: i32, data: []const u8)
    local at: i64 = 0
    while at < i64(#data) do
        local n: i64 = sys_write(fd, data:sub(at, #data))
        if n <= 0 then sys_exit(2) end
        at = at+n
    end
end

systems function main(): i32
    handoff_sha_begin()
    while true do
        local n: i64 = sys_read(0, probe_buffer:view())
        if n < 0 then return 1 end
        if n == 0 then break end
        handoff_sha_feed(probe_buffer:sub(0, n))
    end
    handoff_sha_end(0)
    send_all(1, handoff_manifest:sub(0, 32))
    return 0
end
"""


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, timeout=90, capture_output=True, **kwargs).stdout


def check_entry(temp, image):
    obj, raw = temp / "entry.o", temp / "entry.bin"
    run("as", "--64", PLATFORM / "handoff.S", "-o", obj)
    run("objcopy", "-O", "binary", "-j", ".text", obj, raw)
    labels = {}
    for line in run("nm", "--defined-only", obj).decode("ascii").splitlines():
        address, _, name = line.split()
        if name.startswith("rel_"):
            labels[name] = int(address, 16)
    if labels.keys() != {"rel_init", "rel_main", "rel_finish", "rel_buffer"}:
        raise RuntimeError(f"Unexpected entry relocations: {labels!r}")
    expected = raw.read_bytes()
    entry, phoff = struct.unpack_from("<QQ", image, 24)
    entsize, phnum = struct.unpack_from("<HH", image, 54)
    for i in range(phnum):
        kind, flags, offset, addr, _, size = struct.unpack_from("<IIQQQQ", image, phoff + i * entsize)
        if kind != 1 or flags != 5 or not addr <= entry < addr + size:
            continue
        start = offset + entry - addr
        actual = bytearray(image[start:start + len(expected)])
        for at in labels.values():
            if actual[at:at + 4] == bytes(4):
                raise RuntimeError("Native build-job entry has an unresolved call or tail jump")
            actual[at:at + 4] = bytes(4)
        if expected != actual:
            raise RuntimeError("The ELF entry does not contain the build-job runtime")
        return
    raise RuntimeError("Native compiler has no file-backed executable entry")


def main():
    admit = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="lub-handoff-test-") as work:
        temp = Path(work)
        host, host_eid, probe, native, unit = (
            temp / n for n in ("host", "host-eid", "probe", "native.elf", "platform.lub")
        )
        run("sh", ROOT / "tools/build_lub1.sh", host)
        unit.write_bytes(run(sys.executable, PLATFORM / "emit_handoff_source.py", "--platform-unit"))
        run("sh", ROOT / "tools/build_lub1.sh", host_eid, env={**os.environ, "LUB1_PLATFORM_UNIT": str(unit)})
        src = (PLATFORM / "handoff.lub").read_bytes() + PROBE
        probe.write_bytes(run(host, input=src))
        probe.chmod(0o700)
        sizes = (0, 1, 12, 13, 54, 55, 56, 63, 64, 65, 119, 120, 127, 128, 129, 4095, 4096, 4097, 5140)
        for n in sizes:
            data = bytes((i * 19 + 23) & 255 for i in range(n))
            if run(probe, input=data) != sha256(data).digest():
                raise RuntimeError(f"Handoff SHA-256 differs for {n} split input bytes")
        if run(probe, input=b"abc") != bytes.fromhex(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        ):
            raise RuntimeError("Handoff SHA-256 differs from the abc known answer")

        source = run(sys.executable, PLATFORM / "emit_handoff_source.py")
        if source != run(sys.executable, PLATFORM / "emit_handoff_source.py"):
            raise RuntimeError("Native compiler source generation is not reproducible")
        image = run(host_eid, input=source)
        if not image.startswith(b"\x7fELF") or image != run(host_eid, input=source):
            raise RuntimeError("Native compiler ELF is missing or unreproducible")
        check_entry(temp, image)
        native.write_bytes(image)
        print(run(admit, native).decode("ascii").strip())
    print(f"J8 native compiler emission/admission and SHA-256 known answer + {len(sizes)} split inputs PASS")


if __name__ == "__main__":
    main()
