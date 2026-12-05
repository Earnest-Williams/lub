"""Build the independent ABI fixtures twice and check its golden output."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "abi"


def build(directory, timezone, name, sources):
    directory.mkdir()
    for source in sources:
        shutil.copyfile(FIXTURES / source, directory / source)
    env = dict(os.environ, TZ=timezone, HOME=str(directory), LC_ALL="C")
    compiler = env.get("CC", "cc")
    subprocess.run([compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    *sources, "-o", name], cwd=directory, env=env, check=True)
    output = subprocess.check_output(["./" + name], cwd=directory, env=env)
    if output != (FIXTURES / f"{name}.out").read_bytes():
        raise SystemExit(f"{name} golden mismatch in {directory}: {output!r}")
    return (directory / name).read_bytes()


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        fixtures = {"numeric": ["numeric.c"], "value_call": ["value_call.c", "value_call.S"]}
        for name, sources in fixtures.items():
            first = build(root / (name + "-first"), "UTC", name, sources)
            second = build(root / (name + "-second-longer"), "Asia/Tokyo", name, sources)
            if first != second:
                raise SystemExit(f"{name}: fixture binaries differ")
            print(f"{name}: golden output matched in both builds; binaries are byte-identical")


if __name__ == "__main__":
    main()
