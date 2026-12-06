#!/usr/bin/env python3
"""Read syntax from the pinned Luau AST dumper or check syntax with Lua 5.1."""

from __future__ import annotations

import argparse
import json
import shutil
import signal
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LUAU_AST = ROOT / ".seed" / "build" / "luau-ast"
LUAU_SOURCE = ROOT / ".seed" / "luau"
LUAU_REVISION = "77642988c2a949b16568bb83ded1adc76906cc06"
PARSE_ERRORS = b"Parse errors were encountered:"


LUAU_ORACLE_NESTING_LIMIT = 100


def reference_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.suffix in {".lua", ".luau"}
        and ".git" not in path.relative_to(root).parts
        and path.is_file()
    )


def _normalize_byte_escapes(raw: bytes) -> bytes:
    parts: list[bytes] = []
    at = 0
    while True:
        slash = raw.find(b"\\", at)
        if slash == -1:
            parts.append(raw[at:])
            return b"".join(parts)
        parts.append(raw[at:slash])
        if raw.startswith(b"\\uffffff", slash) and slash + 10 <= len(raw):
            digits = raw[slash + 8 : slash + 10]
            if (
                all(digit in b"0123456789abcdefABCDEF" for digit in digits)
                and int(digits, 16) >= 128
            ):
                parts.append(b"\\u00" + digits)
                at = slash + 10
                continue
        parts.append(raw[slash : slash + 2])
        at = slash + 2


def _invoke_luau(path: Path, binary: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [str(binary.resolve()), str(path.resolve())],
        capture_output=True,
        check=False,
        timeout=30,
    )


def _check_luau(
    path: Path, result: subprocess.CompletedProcess[bytes]
) -> subprocess.CompletedProcess[bytes]:
    diagnostics = result.stderr.startswith(PARSE_ERRORS)
    if result.stdout and (
        (result.returncode == 0 and not diagnostics)
        or (result.returncode == 1 and diagnostics)
    ):
        return result
    stderr = result.stderr.decode(errors="replace").strip()
    raise RuntimeError(
        f"luau-ast failed for {path} (exit {result.returncode}): {stderr}"
    )


def _normalize_empty_generic_slots(raw: bytes) -> bytes:
    # The pinned encoder emits separators but no elements for generic declarations.
    for field in (b'"generics":[', b'"genericPacks":['):
        search = 0
        while (at := raw.find(field, search)) != -1:
            start = at + len(field)
            end = start
            while raw[end : end + 1] == b",":
                end += 1
            if end > start and raw[end : end + 1] == b"]":
                raw = raw[:start] + raw[end:]
            search = start
    return raw


def luau_tree(path: Path, luau_ast: Path = LUAU_AST) -> dict[str, object]:
    result = _check_luau(path, _invoke_luau(path, luau_ast))
    tree: object = json.loads(
        _normalize_empty_generic_slots(_normalize_byte_escapes(result.stdout))
    )
    if not isinstance(tree, dict) or not isinstance(tree.get("root"), dict):
        raise ValueError(f"{path}: luau-ast output has no root object")
    if not isinstance(tree.get("commentLocations"), list):
        raise ValueError(f"{path}: luau-ast output has no commentLocations array")
    return tree


def luau_valid(path: Path, luau_ast: Path = LUAU_AST) -> bool:
    return _check_luau(path, _invoke_luau(path, luau_ast)).returncode == 0


def luau_mutation_valid(path: Path, luau_ast: Path = LUAU_AST) -> tuple[bool, bool]:
    result = _invoke_luau(path, luau_ast)
    if (
        result.returncode == -signal.SIGSEGV
        and not result.stdout
        and result.stderr.startswith(PARSE_ERRORS + b"\n")
        and result.stderr.endswith(b" - Reached error limit (100)\n\n")
    ):
        return False, True
    return _check_luau(path, result).returncode == 0, False


def lua51_valid(path: Path) -> bool | None:
    binary = shutil.which("luac5.1")
    if binary is None:
        return None
    if not path.is_file():
        raise FileNotFoundError(path)
    result = subprocess.run(
        [binary, "-p", str(path.resolve())],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if result.returncode not in {0, 1}:
        raise RuntimeError(f"luac5.1 failed for {path} (exit {result.returncode})")
    return result.returncode == 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("mode", nargs="?", choices=("valid", "tree"), default="valid")
    parser.add_argument("--luau-ast", type=Path, default=LUAU_AST)
    args = parser.parse_args()
    if args.mode == "tree":
        print(json.dumps(luau_tree(args.file, args.luau_ast), indent=2))
    else:
        print(luau_valid(args.file, args.luau_ast))


if __name__ == "__main__":
    main()
