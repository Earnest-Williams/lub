import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path("bootstrap/lub1/manifest")
LINUX_UNIT = MANIFEST.parent / "linux.lub"
SEED = Path("bootstrap/x86_64/lub0.s")
SMOKE = Path("tests/bootstrap/m1_smoke.lub")


def describe(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def run(args, *, cwd, env, data=None):
    result = subprocess.run(
        args, cwd=cwd, env=env, input=data, capture_output=True, timeout=90
    )
    if result.returncode or result.stderr:
        raise RuntimeError(
            f"{args[0]}: exit {result.returncode}, stderr: {result.stderr!r}"
        )
    return result.stdout


def build(compiler, source, name, output, env):
    image = run([f"./{compiler}"], cwd=output, env=env, data=source)
    if not image.startswith(b"\x7fELF"):
        raise RuntimeError(f"{compiler}: did not produce an ELF for {name}")
    path = output / name
    path.write_bytes(image)
    path.chmod(0o700)
    info = describe(image)
    print(f"{name}: {info['sha256']} ({info['bytes']} bytes)", flush=True)
    return image, info


def require_fixed_point(stage2, stage3):
    if stage2 != stage3:
        difference = next(
            (i for i, pair in enumerate(zip(stage2, stage3)) if pair[0] != pair[1]),
            min(len(stage2), len(stage3)),
        )
        raise RuntimeError(
            f"M2: stage2 and stage3 differ at byte {difference} "
            f"({len(stage2)} vs {len(stage3)} bytes)"
        )


def main():
    parser = argparse.ArgumentParser(description="Verify the Linux native Lub M2 fixed point")
    parser.add_argument("output", type=Path, help="new directory for binaries and build record")
    output = parser.parse_args().output.resolve()
    try:
        output.mkdir(parents=True)
        verify(output)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


def verify(output):
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    manifest = (ROOT / MANIFEST).read_bytes()
    units = manifest.decode("ascii").splitlines()
    if units.count("@platform") != 1:
        raise RuntimeError("compiler input manifest must select exactly one platform")
    paths = [LINUX_UNIT if unit == "@platform" else MANIFEST.parent / unit for unit in units]
    inputs = [(path, (ROOT / path).read_bytes()) for path in paths]
    source = b"".join(data for _, data in inputs)
    smoke = (ROOT / SMOKE).read_bytes()
    seed_source = (ROOT / SEED).read_bytes()
    (output / "lub1.lub").write_bytes(source)
    (output / "lub0.s").write_bytes(seed_source)

    seed_commands = [
        ["as", "--64", "-o", "lub0.o", "lub0.s"],
        ["ld", "-o", "lub0", "lub0.o"],
    ]
    for command in seed_commands:
        run(command, cwd=output, env=env)

    images = {}
    for compiler, name in (("lub0", "stage1"), ("stage1", "stage2"), ("stage2", "stage3")):
        images[name] = build(compiler, source, name, output, env)
    record = {
        "host": {
            "machine": platform.machine(),
            "system": platform.system(),
            "release": platform.release(),
        },
        "tools": {
            tool: run([tool, "--version"], cwd=output, env=env).decode().splitlines()[0]
            for tool in ("as", "ld")
        },
        "platform": str(LINUX_UNIT),
        "environment": {"LC_ALL": env["LC_ALL"], "TZ": env["TZ"]},
        "manifest": {"path": str(MANIFEST), **describe(manifest)},
        "source_in_order": [{"path": str(path), **describe(data)} for path, data in inputs],
        "combined_input": {"artifact": "lub1.lub", **describe(source)},
        "seed": {
            "source": {"path": str(SEED), **describe(seed_source)},
            "commands": seed_commands,
            "artifact": {"path": "lub0", **describe((output / "lub0").read_bytes())},
        },
        "stages": {
            name: {"command": [f"./{compiler}"], "stdin": "lub1.lub", **images[name][1]}
            for compiler, name in (("lub0", "stage1"), ("stage1", "stage2"), ("stage2", "stage3"))
        },
        "smoke_input": {"path": str(SMOKE), **describe(smoke)},
    }
    record_path = output / "build.json"
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

    require_fixed_point(images["stage2"][0], images["stage3"][0])
    print("M2: stage2 and stage3 are byte-identical", flush=True)
    _, record["smoke_image"] = build("stage3", smoke, "m1-smoke", output, env)
    result = run(["./m1-smoke"], cwd=output, env=env, data=b"")
    if result != b"m1 ok\n":
        raise RuntimeError(f"M2: stage3-built smoke output mismatch: {result!r}")
    record["smoke_output"] = result.decode("ascii")
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print("M2: stage3 compiled the M1 smoke fixture, which ran with the expected output")


if __name__ == "__main__":
    main()
