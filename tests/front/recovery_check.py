#!/usr/bin/env python3
"""Check bounded recovery, acceptance, locality and retained statements."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess

from compare import Ast, dump_batch
from oracle import LUAU_ORACLE_NESTING_LIMIT, ROOT, lua51_valid, luau_mutation_valid

BATCH = 16
STATEMENT_KINDS = frozenset(
    "LocalStat LocalFunctionStat FunctionStat AssignStat CompoundAssignStat "
    "CallStat DoStat WhileStat RepeatStat IfStat NumericForStat GenericForStat "
    "ReturnStat BreakStat ContinueStat TypeAliasStat TypeFunctionStat EmptyStat".split()
)


@dataclass(frozen=True)
class Edit:
    path: Path
    original: Path
    mutation: str
    offset: int
    old_limit: int
    new_limit: int
    dialect: str

    @classmethod
    def read(cls, path: Path) -> Edit:
        obj = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        return cls(
            path,
            Path(obj["original"]),
            obj["mutation"],
            obj["offset"],
            obj["oldLimit"],
            obj["newLimit"],
            obj["dialect"],
        )


def compact(node: Ast) -> tuple[object, ...]:
    if "children" in node:
        return (node["kind"], *(compact(child) for child in node["children"]))
    return (node["kind"], node.get("missing"), node["text"])


@dataclass(frozen=True)
class Statement:
    kind: str
    first: int
    limit: int
    shape: tuple[object, ...]
    covered: frozenset[str]


def statement_kinds(node: Ast) -> frozenset[str]:
    return frozenset({node["kind"]} if node["kind"].endswith("Stat") else ()).union(
        *(statement_kinds(child) for child in node.get("children", ()))
    )


def statements(tree: Ast) -> list[Statement]:
    result: list[Statement] = []
    for child in tree["children"]:
        if "children" not in child:
            continue
        shape, kinds = compact(child), statement_kinds(child)
        if child["kind"] == "EmptyStat" and result:
            prior = result.pop()
            result.append(
                Statement(
                    prior.kind,
                    prior.first,
                    child["stop"],
                    (*prior.shape, shape),
                    prior.covered | kinds,
                )
            )
        else:
            result.append(
                Statement(child["kind"], child["offset"], child["stop"], shape, kinds)
            )
    return result


def quality(
    edit: Edit, before: list[Statement], after: list[Statement]
) -> tuple[bool | None, str | None, set[str]]:
    index = damaged_statement(edit, before)
    if index is None:
        return None, None, set()
    damage = before[index]
    delta = edit.new_limit - edit.old_limit
    expected = [s for s in before[index + 2 :] if s.first >= edit.old_limit]
    if not expected:
        return None, damage.kind, set()
    found = {s.first: s for s in after}
    for clean in expected:
        candidate = found.get(clean.first + delta)
        if candidate is None or candidate.shape != clean.shape:
            return False, damage.kind, set()
    return True, damage.kind, set().union(*(s.covered for s in expected))


def damaged_statement(edit: Edit, before: list[Statement]) -> int | None:
    for index, stmt in enumerate(before):
        if stmt.first <= edit.offset < stmt.limit or (
            edit.mutation == "duplicate" and stmt.first < edit.offset == stmt.limit
        ):
            return index
    return None


def accepted(edit: Edit) -> tuple[bool, bool]:
    if edit.dialect == "lua51":
        flag = lua51_valid(edit.path)
        if flag is None:
            raise RuntimeError("luac5.1 is required for Lua 5.1 mutations")
        return flag, False
    return luau_mutation_valid(edit.path)


def parse_mutants(edits: list[Edit], runtime: str) -> list[Ast | None]:
    try:
        return list(
            dump_batch(
                [edit.path for edit in edits],
                runtime,
                dialect=edits[0].dialect,
                evidence=True,
            )
        )
    except (subprocess.SubprocessError, ValueError) as error:
        if len(edits) > 1:
            return [got for edit in edits for got in parse_mutants([edit], runtime)]
        print(f"{edits[0].path}: parser did not return a tree ({error})")
        return [None]


def main() -> None:
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("inputs", nargs="+", type=Path)
    arg.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    arg.add_argument("--report", type=Path)
    arg.add_argument("--require-coverage", action="store_true")
    args = arg.parse_args()
    runtime = (
        str(Path(args.interpreter).resolve())
        if "/" in args.interpreter
        else args.interpreter
    )
    paths = sorted(
        {
            p
            for item in args.inputs
            for p in (item.iterdir() if item.is_dir() else [item])
            if p.suffix in {".lua", ".luau"} and p.with_suffix(".json").is_file()
        }
    )
    if not paths:
        arg.error("no mutated inputs with sidecars")
    edits = [Edit.read(path) for path in paths]
    baselines: dict[tuple[Path, str], list[Statement]] = {}
    for dialect in sorted({edit.dialect for edit in edits}):
        originals = sorted({edit.original for edit in edits if edit.dialect == dialect})
        for i in range(0, len(originals), BATCH):
            batch = originals[i : i + BATCH]
            for path, dump in zip(
                batch,
                dump_batch(batch, runtime, dialect=dialect, evidence=True),
                strict=True,
            ):
                if dump["diagnostics"] or dump["violations"] or not dump["lossless"]:
                    raise ValueError(
                        f"{path}: invalid baseline: {dump['diagnostics']} {dump['violations']}"
                    )
                baselines[path, dialect] = statements(dump["tree"])
    checked = Counter[str]()
    damaged = Counter[str]()
    covered = Counter[str]()
    issues: list[dict[str, object]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for dialect in sorted({edit.dialect for edit in edits}):
            group = [edit for edit in edits if edit.dialect == dialect]
            for i in range(0, len(group), BATCH):
                batch_edits = group[i : i + BATCH]
                parsed = parse_mutants(batch_edits, runtime)
                eligible = [
                    edit
                    for edit, got in zip(batch_edits, parsed, strict=True)
                    if got is not None
                    and (
                        dialect == "lua51"
                        or got["nesting"] <= LUAU_ORACLE_NESTING_LIMIT
                    )
                ]
                oracle = dict(
                    zip(
                        (edit.path for edit in eligible),
                        pool.map(accepted, eligible),
                        strict=True,
                    )
                )
                for edit, got in zip(batch_edits, parsed, strict=True):
                    want, diagnostic_only = oracle.get(edit.path, (None, False))
                    checked["diagnostic_only_rejections"] += int(diagnostic_only)
                    record: dict[str, object] = {"path": str(edit.path), "oracle": want}
                    if got is None:
                        issues.append({**record, "failure": "termination"})
                        continue
                    checked["termination"] += 1
                    if got["lossless"] and not got["violations"]:
                        checked["lossless"] += 1
                    else:
                        issues.append(
                            {
                                **record,
                                "failure": "lossless",
                                "violations": got["violations"],
                            }
                        )
                    if want is None:
                        checked["deep_oracle_excluded"] += 1
                    elif want == (not got["diagnostics"]):
                        checked["acceptance"] += 1
                    else:
                        issues.append(
                            {
                                **record,
                                "failure": "acceptance",
                                "diagnostics": got["diagnostics"],
                            }
                        )
                    if want is False:
                        checked["oracle_rejected"] += 1
                    before = baselines[edit.original, edit.dialect]
                    damaged_index = damaged_statement(edit, before)
                    if want is False and damaged_index is not None:
                        checked["locality_total"] += 1
                        first = (
                            got["diagnosticSpans"][0][0]
                            if got["diagnosticSpans"]
                            else None
                        )
                        if first is not None and first >= before[damaged_index].first:
                            checked["locality"] += 1
                        else:
                            issues.append(
                                {
                                    **record,
                                    "failure": "locality",
                                    "observed": first,
                                    "minimum": before[damaged_index].first,
                                }
                            )
                    keep, kind, kinds = quality(edit, before, statements(got["tree"]))
                    if keep is not None:
                        checked["quality_total"] += 1
                        if keep:
                            checked["quality"] += 1
                            assert kind is not None
                            damaged[kind] += 1
                            covered.update(kinds)
    checked.setdefault("deep_oracle_excluded", 0)
    counts = dict(checked)
    target = checked["quality_total"]
    rate = 100 * checked["quality"] / target if target else 0
    print(f"Inputs: {len(edits)}; checks: {counts}; retained suffix: {rate:.2f}%")
    print(f"Successful damaged kinds: {dict(sorted(damaged.items()))}")
    print(f"Successful recovered kinds: {dict(sorted(covered.items()))}")
    for issue in issues[:16]:
        print(json.dumps(issue))
    if args.report:
        args.report.write_text(
            json.dumps(
                {
                    "total": len(edits),
                    "checks": counts,
                    "retainedPercent": rate,
                    "damagedKinds": dict(damaged),
                    "recoveredKinds": dict(covered),
                    "issues": issues,
                },
                indent=2,
            )
            + "\n"
        )
    missing_kinds = sorted(STATEMENT_KINDS - covered.keys())
    if args.require_coverage and missing_kinds:
        print(f"Missing recovered statement kinds: {', '.join(missing_kinds)}")
    if issues or rate < 90 or (args.require_coverage and missing_kinds):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
