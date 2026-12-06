import argparse
from pathlib import Path
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Require Eidolon's stored-program admission for each ELF."
    )
    parser.add_argument("elf_admit", type=Path)
    parser.add_argument("artifacts", type=Path, nargs="+")
    args = parser.parse_args()
    failed = False
    for artifact in args.artifacts:
        try:
            result = subprocess.run(
                [str(args.elf_admit.resolve()), str(artifact.resolve())],
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"{artifact}: could not run elf-admit: {exc}", file=sys.stderr)
            return 1
        if result.returncode:
            print(
                f"{artifact}: elf-admit failed ({result.returncode})",
                file=sys.stderr,
            )
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
