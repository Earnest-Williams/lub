import argparse
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile

from native import CAT


RECURSE = (
    "systems function main(): i32 return i32(recurse(0)) end\n"
    "systems function recurse(n: i64): i64 return recurse(n + 1) end\n"
)
BOUNDED = (
    "systems function depth(n: i64): i64 if n == 0 then return 0 end "
    "return 1 + depth(n - 1) end\n"
    "systems function main(): i32 return i32(depth(40000) % 256) end\n"
)
RAW_WRITE = 'systems function main(): i32 sys_write(1, "x") return 0 end'
TRAP = "systems function main(): i32 return 2147483647 + 1 end"


def compile_image(compiler, admission, image, source):
    encoded = subprocess.run(
        [compiler], input=source.encode(), capture_output=True, timeout=30
    )
    if encoded.returncode or encoded.stderr:
        raise AssertionError(encoded)
    image.write_bytes(encoded.stdout)
    image.chmod(0o700)
    accepted = subprocess.run([admission, image], capture_output=True, timeout=10)
    if accepted.returncode:
        raise AssertionError(accepted)


def run(image, **options):
    return subprocess.run([image], timeout=10, **options)


def expect(result, code, stdout=b"", stderr=b""):
    if (result.returncode, result.stdout, result.stderr) != (code, stdout, stderr):
        raise AssertionError(result)


def with_closed_reader(image, stream):
    reader, writer = os.pipe()
    os.close(reader)
    try:
        return run(image, **{stream: writer}).returncode
    finally:
        os.close(writer)


def main():
    parser = argparse.ArgumentParser(description="Exercise lub1's Linux runtime boundary")
    parser.add_argument("compiler", type=Path)
    parser.add_argument("admission", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    admission = args.admission.resolve(strict=True)
    with tempfile.TemporaryDirectory() as work:
        image = Path(work) / "program"
        compile_image(compiler, admission, image, CAT)
        feed = bytes(range(256)) * 1172
        expect(run(image, input=feed, capture_output=True), 0, stdout=feed)
        compile_image(compiler, admission, image, RAW_WRITE)
        if with_closed_reader(image, "stdout") != -signal.SIGPIPE:
            raise AssertionError("ordinary write did not retain the default SIGPIPE")
        compile_image(compiler, admission, image, TRAP)
        if with_closed_reader(image, "stderr") != 134:
            raise AssertionError("trap reporter lost exit 134 when stderr's reader closed")
        compile_image(compiler, admission, image, RECURSE)
        offset = RECURSE.index("systems function recurse")
        for limit in (128 * 1024, 1024 * 1024, 8 * 1024 * 1024):

            def lower(limit=limit):
                resource.setrlimit(resource.RLIMIT_STACK, (limit, limit))

            expect(
                run(image, capture_output=True, preexec_fn=lower),
                134,
                stderr=f"lub1: stack exhausted at byte {offset}\n".encode(),
            )
        compile_image(compiler, admission, image, BOUNDED)
        expect(run(image, capture_output=True), 40000 % 256)
    print("lub1: raw pipes, trap SIGPIPE isolation, and Linux stack limits passed")


if __name__ == "__main__":
    main()
