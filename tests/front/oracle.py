#!/usr/bin/env python3
"""Oracle helpers for comparing against luau-ast and luac5.1.

Requires the pinned Luau build at .seed/build/luau-ast (or equivalent).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def _decode_ffxx(s: str) -> str:
    """Turn ￿ffXX sequences back into the corresponding bytes."""
    result: list[str] = []
    i = 0
    while i < len(s):
        if s.startswith("￿ff", i) and i + 6 <= len(s):
            hex_part = s[i + 4 : i + 6]
            try:
                result.append(chr(int(hex_part, 16)))
                i += 6
                continue
            except ValueError:
                pass
        result.append(s[i])
        i += 1
    return "".join(result)


def luau_tree(path: Path, luau_ast: Path = Path("/tmp/luau-ast")) -> dict[str, Any]:
    """Run luau-ast and return the parsed JSON tree (with ￿ffXX decoded)."""
    result = subprocess.run(
        [str(luau_ast), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout
    if "Parse errors were encountered:" in output:
        # Still extract the JSON that follows.
        json_start = output.find("{")
        if json_start == -1:
            raise RuntimeError(f"No JSON in luau-ast output for {path}")
        output = output[json_start:]
    try:
        tree = json.loads(output)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Failed to parse luau-ast JSON for {path}: {exc}") from exc

    def decode(obj: Any) -> Any:
        if isinstance(obj, str):
            return _decode_ffxx(obj)
        if isinstance(obj, dict):
            return {k: decode(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [decode(v) for v in obj]
        return obj

    return decode(tree)


def luau_valid(path: Path, luau_ast: Path = Path("/tmp/luau-ast")) -> bool:
    """True if luau-ast exits 0 and reports no parse errors."""
    result = subprocess.run(
        [str(luau_ast), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and "Parse errors were encountered:" not in result.stdout


def lua51_valid(path: Path) -> bool | None:
    """True if luac5.1 -p succeeds, None if luac5.1 is not installed."""
    try:
        result = subprocess.run(
            ["luac5.1", "-p", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return None


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: oracle.py <file> [valid|tree]", file=sys.stderr)
        sys.exit(2)
    path = Path(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "valid"
    if mode == "valid":
        print(luau_valid(path))
    elif mode == "tree":
        print(json.dumps(luau_tree(path), indent=2))
    else:
        print(f"Unknown mode {mode}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
