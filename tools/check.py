"""Build the independent numeric oracle twice and check its golden output."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "abi"


def build(directory, timezone):
    directory.mkdir()
    shutil.copyfile(FIXTURES / "numeric.c", directory / "numeric.c")
    env = dict(os.environ, TZ=timezone, HOME=str(directory), LC_ALL="C")
    compiler = env.get("CC", "cc")
    subprocess.run([compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    "numeric.c", "-o", "numeric"], cwd=directory, env=env, check=True)
    output = subprocess.check_output(["./numeric"], cwd=directory, env=env)
    if output != (FIXTURES / "numeric.out").read_bytes():
        raise SystemExit(f"numeric golden mismatch in {directory}: {output!r}")
    return (directory / "numeric").read_bytes()


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        if build(root / "first", "UTC") != build(root / "second-longer", "Asia/Tokyo"):
            raise SystemExit("fixture binaries differ")
    print("numeric oracle passed; both fixture binaries are byte-identical")


if __name__ == "__main__":
    main()
