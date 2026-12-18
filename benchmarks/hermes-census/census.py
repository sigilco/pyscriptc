"""The hermes-agent compile census: a repeatable measurement of how the real
espetro/hermes-agent codebase compiles under pyscriptc.

Run: python benchmarks/hermes-census/census.py [--hermes DIR] [--json OUT] [--report OUT] [-j N]

Every importable top-level module of the hermes tree - each top-level .py
file and each first-party package - is measured on its own through the same
coverage pass `pyscriptc compile --skip-check` reports fences with. The
census counts fence codes per module, classifies them by fence family, and
ranks the families with the greedy set cover the top100 census uses, so the
compiler program reads which family unlocks the most of hermes.

Tests, evals, the docs/desktop/web apps, the skill and catalog trees and
non-runtime directories are not part of the compile target of the agent
core and are excluded. The report compares against the recorded baseline of
the ctfe arc (native share 10.88 percent, mass-demotion at 442 fences,
December 2026) as the prior waterline of the same measurement.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

# Directories that are not the compile target of the agent core.
EXCLUDE_DIRS = frozenset(
    {
        "tests",
        "tests-js",
        "apps",
        "evals",
        "scripts",
        "locales",
        "assets",
        "docker",
        "nix",
        "plugin-catalog",
        "optional-skills",
        "skills",
        "contributors",
        "node_modules",
        "web",
        "website",
        "ui-tui",
        "bots",
        ".git",
        ".venv",
    }
)

BASELINE = {
    "measured": "2026-12 ctfe arc",
    "nativeShare": 10.88,
    "fences": 442,
    "note": "mass-demotion fell 19k -> 442 across the ctfe widening arc",
}


def measure_module(target: str) -> dict[str, Any]:
    """The coverage facts of one top-level module or package."""
    from pyscriptc.coverage import build_report

    path = Path(target)
    try:
        report = build_report(path)
    except Exception as exc:  # noqa: BLE001 - a module that fails to lower is census data too
        return {"module": path.name, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    summary = report["summary"]
    roots: dict[str, int] = defaultdict(int)
    derived: dict[str, int] = defaultdict(int)
    codes: dict[str, int] = defaultdict(int)
    for fence in report["fences"]:
        bucket = derived if fence.get("derived") else roots
        bucket[fence["family"]] += 1
        codes[fence["code"]] += 1
    return {
        "module": path.name,
        "definitions": summary["definitions"],
        "nativeDefinitions": summary.get("nativeDefinitions", summary["definitions"] - summary["fencedDefinitions"]),
        "fencedDefinitions": summary["fencedDefinitions"],
        "fences": summary["fences"],
        "rootFences": summary.get("rootFences", 0),
        "byCode": dict(sorted(codes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "rootFamilies": dict(sorted(roots.items(), key=lambda kv: (-kv[1], kv[0]))),
        "derivedFamilies": dict(sorted(derived.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


def rank_families(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Greedy set cover over the modules that still have root fences."""
    remaining: dict[str, set[str]] = {m["module"]: set(m["rootFamilies"]) for m in modules if m.get("rootFamilies")}
    counts: dict[str, int] = defaultdict(int)
    for m in modules:
        for family, count in m.get("rootFamilies", {}).items():
            counts[family] += count
    ranking: list[dict[str, Any]] = []
    while remaining:
        candidates = {f for families in remaining.values() for f in families}
        if not candidates:
            break

        def score(family: str, remaining: dict = remaining) -> tuple[int, float, int, str]:
            touched = [families for families in remaining.values() if family in families]
            completes = sum(1 for families in touched if len(families) == 1)
            progress = sum(1 / len(families) for families in touched)
            return (-completes, -progress, -counts[family], family)

        best = min(candidates, key=score)
        completed_now = sorted(name for name, families in remaining.items() if families == {best})
        touched_names = sorted(name for name, families in remaining.items() if best in families)
        ranking.append(
            {
                "family": best,
                "fences": counts[best],
                "modulesTouched": len(touched_names),
                "modulesCompleted": completed_now,
            }
        )
        for name in touched_names:
            remaining[name].discard(best)
        remaining = {name: families for name, families in remaining.items() if families}
    return ranking


def units(root: Path) -> list[Path]:
    """The importable top-level modules: top-level .py files plus first-party packages."""
    found: list[Path] = []
    for child in sorted(root.iterdir()):
        if child.name in EXCLUDE_DIRS or child.name.startswith("."):
            continue
        if child.is_file() and child.suffix == ".py":
            found.append(child)
        elif child.is_dir() and (child / "__init__.py").exists():
            found.append(child)
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes", default=str(Path.home() / "repos" / "hermes-agent"))
    parser.add_argument("--json", default=str(ROOT / "benchmarks" / "hermes-census" / "census.json"))
    parser.add_argument("--report", default=str(ROOT / "benchmarks" / "hermes-census" / "REPORT.md"))
    parser.add_argument("-j", type=int, default=4)
    args = parser.parse_args()

    root = Path(args.hermes)
    targets = units(root)
    started = time.time()
    modules: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=args.j) as pool:
        futures = {pool.submit(measure_module, str(t)): t for t in targets}
        for future in as_completed(futures):
            modules.append(future.result())
    elapsed = round(time.time() - started, 1)

    measured = [m for m in modules if "error" not in m]
    errors = [m for m in modules if "error" in m]
    measured.sort(key=lambda m: -m["fences"])
    errors.sort(key=lambda m: m["module"])

    total_defs = sum(m["definitions"] for m in measured)
    native = sum(m["nativeDefinitions"] for m in measured)
    fenced_defs = sum(m["fencedDefinitions"] for m in measured)
    total_fences = sum(m["fences"] for m in measured)
    root_fences = sum(m["rootFences"] for m in measured)
    share = round(100.0 * native / total_defs, 2) if total_defs else 0.0

    all_codes: dict[str, int] = defaultdict(int)
    all_families: dict[str, int] = defaultdict(int)
    for m in measured:
        for code, count in m["byCode"].items():
            all_codes[code] += count
        for family, count in m["rootFamilies"].items():
            all_families[family] += count
    ranking = rank_families(measured)

    census = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "elapsedSeconds": elapsed,
        "hermes": str(root),
        "command": "python benchmarks/hermes-census/census.py",
        "totals": {
            "modulesMeasured": len(measured),
            "modulesErrored": len(errors),
            "definitions": total_defs,
            "nativeDefinitions": native,
            "fencedDefinitions": fenced_defs,
            "nativeShare": share,
            "fences": total_fences,
            "rootFences": root_fences,
        },
        "byCode": dict(sorted(all_codes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "byFamily": dict(sorted(all_families.items(), key=lambda kv: (-kv[1], kv[0]))),
        "familyRanking": ranking,
        "modules": measured,
        "errors": errors,
        "baseline": BASELINE,
    }
    out_json = Path(args.json)
    out_json.write_text(json.dumps(census, indent=2) + "\n")

    lines = [
        "# hermes-agent compile census",
        "",
        f"generated {census['generated']} in {elapsed}s - {len(measured)} modules measured, "
        f"{len(errors)} failed to lower",
        "",
        "## headline",
        "",
        f"- definitions: {total_defs}, native: {native} ({share}%), fenced: {fenced_defs}",
        f"- fences: {total_fences} total, {root_fences} root",
        f"- baseline ({BASELINE['measured']}): native share {BASELINE['nativeShare']}%, "
        f"{BASELINE['fences']} fences - {BASELINE['note']}",
        "",
        "Note the measurement unit differs: the baseline measured one whole-tree compile,",
        "this census measures each top-level module on its own, so sibling imports surface",
        "as module-value/name-resolution fences the whole-tree compile resolves natively.",
        "The per-module waterline is the conservative reading of the same surface.",
        "",
        "## top fence families (greedy set-cover order)",
        "",
        "| family | root fences | modules touched | modules completed |",
        "| --- | --- | --- | --- |",
    ]
    for row in ranking[:15]:
        lines.append(
            f"| {row['family']} | {row['fences']} | {row['modulesTouched']} | {len(row['modulesCompleted'])} |"
        )
    lines += [
        "",
        "## top fence codes",
        "",
        "| code | count |",
        "| --- | --- |",
    ]
    for code, count in list(sorted(all_codes.items(), key=lambda kv: -kv[1]))[:12]:
        lines.append(f"| {code} | {count} |")
    lines += [
        "",
        "## largest modules by fences",
        "",
        "| module | defs | native | fences | top root families |",
        "| --- | --- | --- | --- | --- |",
    ]
    for m in measured[:15]:
        fams = ", ".join(list(m["rootFamilies"])[:4])
        lines.append(f"| {m['module']} | {m['definitions']} | {m['nativeDefinitions']} | {m['fences']} | {fams} |")
    if errors:
        lines += ["", "## modules that failed to lower", ""]
        for m in errors:
            lines.append(f"- `{m['module']}`: {m['error']}")
    lines.append("")
    Path(args.report).write_text("\n".join(lines))
    print(json.dumps(census["totals"], indent=2))
    print("wrote", out_json, "and", args.report)


if __name__ == "__main__":
    main()
