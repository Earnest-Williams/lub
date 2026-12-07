#!/usr/bin/env python3
"""Compare acceptance in Lua 5.1 mode against luac5.1 -p."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil

from compare import checked_lexical_references, dump_batch
from oracle import LUAU_SOURCE, ROOT, lua51_valid, reference_files


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("files", nargs="*", type=Path)
    arg.add_argument("--accepted-corpus", action="store_true")
    arg.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    args = arg.parse_args()
    if not shutil.which("luac5.1"):
        arg.error("luac5.1 is required")
    interpreter = args.interpreter
    if "/" in interpreter:
        interpreter = str(Path(interpreter).resolve())
    paths = sorted(
        {
            p.resolve()
            for q in args.files
            for p in (q.rglob("*.lua") if q.is_dir() else [q])
        }
    )
    corpus = reference_files(LUAU_SOURCE) if args.accepted_corpus else []
    failures, checked, accepted, rejected, omitted, references = 0, 0, 0, 0, 0, 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for from_corpus, items in ((False, paths), (True, corpus)):
            for offset in range(0, len(items), 48):
                batch = []
                for path, want in zip(
                    items[offset : offset + 48],
                    pool.map(lua51_valid, items[offset : offset + 48]),
                    strict=True,
                ):
                    if from_corpus and not want:
                        omitted += 1
                    else:
                        batch.append((path, want))
                if not batch:
                    continue
                actual = dump_batch(
                    [p for p, _ in batch],
                    interpreter,
                    True,
                    dialect="lua51",
                    resolve=True,
                )
                for (p, want), got in zip(batch, actual, strict=True):
                    checked += 1
                    accepted += int(bool(want))
                    rejected += int(not want)
                    if want and not got["diagnostics"]:
                        references += len(checked_lexical_references(got))
                    if (
                        bool(want) != (not got["diagnostics"])
                        or got["violations"]
                        or not got["lossless"]
                    ):
                        failures += 1
                        if failures <= 12:
                            print(
                                f"{p}: luac51={want}; parser={got['diagnostics']}; invariant={got['violations']}"
                            )
    print(
        f"{checked-failures}/{checked} agree with luac5.1 ({accepted} accept, {rejected} reject); {omitted} non-Lua-5.1 upstream files excluded"
    )
    print(f"{references} value names resolved in accepted Lua 5.1 inputs")
    if failures or not checked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
