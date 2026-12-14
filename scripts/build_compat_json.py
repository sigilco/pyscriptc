"""Build `data/compat/compat.json`, the data file behind the compat site.

The builder reads the data the compiler already produces and writes one JSON
document. It never reads the holdout corpus and never writes outside the
output path.

    uv run python scripts/build_compat_json.py [--out PATH] [--score PATH] [--check]

Sources:

| section | source |
| --- | --- |
| builtins, stdlib | `scripts/support_data.toml`, probed through the compiler |
| packages | `benchmarks/compat/top100/pins.json` plus `pyscriptc coverage` |
| language | the compat2 scorer output over the visible probes |
| fences | the same package measurement, aggregated per `PSxxxx` code |
| history | the previous `compat.json` plus the current measurement |

Design doc: .agents/docs/compat-site.md
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.compat2.census import DEFAULT_SRC  # noqa: E402
from scripts.compat_schema import HISTORY_LIMIT, ISLAND_STATUSES, SCHEMA_VERSION, validate  # noqa: E402
from scripts.compat_shards import assemble_document, commit_document  # noqa: E402
from scripts.gen_support_table import evaluate  # noqa: E402

from pyscriptc.coverage import build_report  # noqa: E402
from pyscriptc.diagnostics import DIAGNOSTICS  # noqa: E402

DATA = ROOT / "scripts" / "support_data.toml"
PINS = ROOT / "benchmarks" / "compat" / "top100" / "pins.json"
DEFAULT_OUT = ROOT / "data" / "compat" / "compat.json"

# The island run receipts: the committed output of the island probe
# (`benchmarks.compat.top100.island_probe`), one consumer program per pinned
# package, compiled with the island fallback and diffed against CPython. A
# package with a receipt gets its island verdict from that receipt; a package
# without one says `unmeasured` instead of inferring a verdict from the
# fences, because only a run says whether a package runs.
ISLAND_RESULTS = ROOT / "data" / "compat" / "island.json"

# The install channel the measurement came from, read from pyproject.toml.
# The page states which channel a number describes; without it a reader
# cannot tell the released wheel from master.
PYPROJECT = ROOT / "pyproject.toml"

# The evidence base URL for the nightly artifacts. A package with a run
# receipt links its run; the rest carry an empty string, and the page says
# "not measured" instead of inventing a link.
NIGHTLY_EVIDENCE = "https://github.com/sigilco/pyscriptc/actions/workflows/nightly.yml"

# The ladder document: the R1, R2 and R4 numbers the site publishes.
DEFAULT_LADDER = ROOT / "data" / "compat" / "ladder.json"

GREEN, YELLOW, RED = "🟢", "🟡", "🔴"
STATUS_FULL, STATUS_PARTIAL, STATUS_NONE = "full", "partial", "none"

# The island vocabulary of the second axis. `runs` means a receipt exists and
# the compiled program matched CPython; `blocked` means a receipt exists and
# the build or the run failed; `unmeasured` means no receipt exists yet.
ISLAND_RUNS, ISLAND_BLOCKED, ISLAND_UNMEASURED = ISLAND_STATUSES

# Where the scorer output lands when the nightly runs it.
DEFAULT_SCORE = ROOT / "nightly" / "visible-score.json"

# The language-feature groups the site shows. Each is a prefix of a compat2
# probe id. A group with no probes is skipped.
LANGUAGE_GROUPS = (
    ("lang.", "language"),
    ("builtins.", "builtins"),
    ("stdlib.", "stdlib modules"),
    ("surface.", "stdlib surface"),
    ("top100.", "PyPI packages"),
)


def _status_for(status: str) -> str:
    """Map the emoji status from `gen_support_table.evaluate` to the site vocabulary."""
    if status == GREEN:
        return STATUS_FULL
    if status == YELLOW:
        return STATUS_PARTIAL
    return STATUS_NONE


def _slug(label: str) -> str:
    out = []
    for char in label.lower():
        if char.isalnum():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")


def _git(*args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return proc.stdout.strip()


def _commit() -> str:
    """The SHA of the tree being measured, empty when it cannot be read."""
    return _git("rev-parse", "HEAD")


def _generated(date: str | None) -> str:
    """The measurement date. `date` wins, so the caller controls it."""
    if date:
        return date
    return _git("show", "-s", "--format=%cd", "--date=format:%Y-%m-%d", "HEAD")


def _support_rows(data: dict[str, Any], kind: str, errors: list[str]) -> list[dict[str, Any]]:
    """Rows for the builtins or the stdlib section."""
    rows: list[dict[str, Any]] = []
    for entry in data[kind]:
        result = evaluate(entry, kind, errors)
        names = list(entry["names"])
        label = result["label"]
        missing = result["missing"]
        unsupported = [] if result["status"] == GREEN else [missing]
        rows.append(
            {
                "id": f"{kind}.{_slug(names[0])}",
                "kind": kind,
                "label": label,
                "names": names,
                "status": _status_for(result["status"]),
                "count": result["count"],
                "unsupported": unsupported,
                "fences": sorted(result["codes"]),
                "note": str(entry.get("note", "")),
            }
        )
    return rows


def _project_version() -> str:
    """The compiler version of the tree, from pyproject.toml. Empty when unreadable."""
    try:
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return ""


def _package_plane(report: dict[str, Any]) -> dict[str, Any]:
    """The plane split of one package tree: how many definitions lower
    natively, how many route to the island, and how many stay blocked.

    The rule is the one the compiler uses: a definition with no fence inside
    it lowers natively, one whose fence traces to runtime reflection routes to
    the island, and one fenced by a construct the subset refuses stays
    blocked. A definition can never be on two planes, so the three counts add
    up to the definitions in the tree.

    The counts are per definition occurrence, not per name: a module that
    defines the same name twice has two definitions, and the fence census
    keys its buckets by name, which would collapse them into one.
    """
    from pyscriptc.coverage import _definitions as coverage_definitions
    from pyscriptc.reflection import routes_to_island

    fences_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fence in report["fences"]:
        fences_by_file[fence["file"]].append(fence)

    native = 0
    island = 0
    blocked = 0
    for entry in report["capabilities"]["byFile"]:
        path = entry["file"]
        text = _read_text(path)
        if text is None:
            continue
        try:
            parsed = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        defs = coverage_definitions(parsed)
        local = fences_by_file.get(path, [])
        for item in defs:
            inside = [fence for fence in local if item.line <= fence["line"] <= item.end_line]
            if not inside:
                native += 1
            elif any(routes_to_island(fence["message"]) for fence in inside):
                island += 1
            else:
                blocked += 1
    definitions = native + island + blocked
    return {
        "definitions": definitions,
        "native": native,
        "island": island,
        "blocked": blocked,
    }


def _read_text(path: str) -> str | None:
    """The source of one file, or None when it cannot be read."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def _island_receipts() -> dict[str, dict[str, Any]]:
    """The committed island receipts, keyed by package name.

    Empty when the probe has not been run in this tree, so the page says
    "not measured" instead of publishing a verdict nobody can back.
    """
    if not ISLAND_RESULTS.exists():
        return {}
    document = json.loads(ISLAND_RESULTS.read_text(encoding="utf-8"))
    receipts = {}
    for row in document.get("results", []):
        receipts[row["name"]] = row
    return receipts


def _island_section(receipts: dict[str, dict[str, Any]], generated: str) -> dict[str, Any]:
    """The island section: the run receipts behind the per-package verdicts.

    The section states what was measured and when, so the per-package
    verdicts have a source a reader can check. Without receipts the section
    says so, and every row reads `unmeasured`.
    """
    results = sorted(receipts.values(), key=lambda row: row["name"])
    return {
        "measured": len(results),
        "packages": len(results),
        "runs": sum(1 for row in results if row.get("runs")),
        "date": generated,
        "commit": _commit(),
        "source": "benchmarks/compat/top100/island_probe.py",
    }


def _island_verdict(receipt: dict[str, Any] | None) -> str:
    """The island verdict of a package, from its run receipt.

    - `runs`        the receipt exists and the compiled program matched
                    CPython on stdout and exit code.
    - `blocked`     the receipt exists and the build or the run failed.
    - `unmeasured`  there is no receipt for this package.
    """
    if receipt is None:
        return ISLAND_UNMEASURED
    return ISLAND_RUNS if receipt.get("runs") else ISLAND_BLOCKED


def _package_rows(receipts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per pinned package, measured with `pyscriptc coverage`.

    Returns the package rows and the fence-code counters from the same
    measurement, so the two sections can never disagree.
    """
    pins = json.loads(PINS.read_text(encoding="utf-8"))["packages"]
    versions = {p["import_name"]: (name, p["version"]) for name, p in pins.items()}
    rows: list[dict[str, Any]] = []
    code_counts: Counter[str] = Counter()
    code_packages: Counter[str] = Counter()
    for tree in sorted(DEFAULT_SRC.iterdir()):
        if not tree.is_dir():
            continue
        report = build_report(tree)
        summary = report["summary"]
        roots = Counter(f["family"] for f in report["fences"] if not f["derived"])
        codes = Counter(f["code"] for f in report["fences"])
        code_counts.update(codes)
        code_packages.update(set(codes))
        definitions = summary["definitions"]
        fenced = summary["fencedDefinitions"]
        if summary["fences"] == 0:
            status = STATUS_FULL
        elif fenced * 2 <= definitions:
            status = STATUS_PARTIAL
        else:
            status = STATUS_NONE
        name, version = versions.get(tree.name, (tree.name, "?"))
        plane = _package_plane(report)
        receipt = receipts.get(tree.name)
        island = _island_verdict(receipt)
        rows.append(
            {
                "name": name,
                "import_name": tree.name,
                "version": version,
                "status": status,
                "island": island,
                "plane": plane,
                "evidence": "benchmarks/compat/top100/island_probe.py",
                "fences": summary["fences"],
                "definitions": definitions,
                "fenced_definitions": fenced,
                "top_families": [{"family": family, "count": count} for family, count in roots.most_common(3)],
                "codes": [{"code": code, "count": count} for code, count in codes.most_common(3)],
                "pypi": f"https://pypi.org/project/{name}/",
            }
        )
    fence_rows = _fence_rows(code_counts, code_packages)
    return rows, fence_rows


def _fence_rows(counts: Counter[str], packages: Counter[str]) -> list[dict[str, Any]]:
    """Fence-code counters from the package measurement.

    `counts` maps a code to how often the pinned trees emit it, `packages`
    maps a code to how many trees carry it.
    """
    rows = []
    for code, count in counts.most_common():
        entry = DIAGNOSTICS.get(code)
        rows.append(
            {
                "code": code,
                "title": entry.title if entry else "",
                "count": count,
                "packages": packages[code],
            }
        )
    return rows


def _language_rows(score: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Language-feature groups, aggregated from the scorer output."""
    if not score:
        return []
    rows_by_id = {row["id"]: row for row in score.get("rows", [])}
    weights = score.get("weights", {})
    rows: list[dict[str, Any]] = []
    for prefix, label in LANGUAGE_GROUPS:
        matched = [row for row in rows_by_id.values() if row["id"].startswith(prefix)]
        if not matched:
            continue
        outcomes = Counter(row["outcome"] for row in matched)
        weighted = sum(weights.get(row["id"], 1.0) for row in matched if row["outcome"] == "pass")
        fence_codes = Counter(row["code"] for row in matched if row["outcome"] == "fence" and row.get("code"))
        rows.append(
            {
                "id": prefix.rstrip("."),
                "label": label,
                "probes": len(matched),
                "outcomes": {name: outcomes.get(name, 0) for name in sorted(outcomes)},
                "weighted_pass": round(weighted, 3),
                "fence_codes": dict(sorted(fence_codes.items(), key=lambda kv: (-kv[1], kv[0]))),
            }
        )
    return rows


def _history(previous: dict[str, Any] | None, point: dict[str, Any]) -> list[dict[str, Any]]:
    """The previous history plus the current point, capped at the limit."""
    history: list[dict[str, Any]] = []
    if previous:
        history = [row for row in previous.get("history", []) if isinstance(row, dict)]
    dates = {row.get("date") for row in history}
    if point["date"] in dates:
        history = [row for row in history if row.get("date") != point["date"]]
    history.append(point)
    history.sort(key=lambda row: row.get("date", ""))
    return history[-HISTORY_LIMIT:]


def build(
    score_path: Path | None = None,
    previous_path: Path | None = None,
    date: str | None = None,
    pin: Path | None = None,
    ladder_path: Path | None = None,
) -> dict[str, Any]:
    """Build the document. Raises ValueError when a source is missing or invalid.

    `pin` is a previous document whose `generated` date and `commit` are
    reused, so a `--check` run over an unchanged tree sees the same bytes.
    `ladder_path` is the ladder document from
    `benchmarks.scripts_corpus.ladder`; the committed one is the default,
    and without any ladder document the section is empty and the page shows
    no ladder.
    """
    if ladder_path is None and DEFAULT_LADDER.exists():
        ladder_path = DEFAULT_LADDER
    data = tomllib.loads(DATA.read_text(encoding="utf-8"))
    errors: list[str] = []
    builtins = _support_rows(data, "builtin", errors)
    stdlib = _support_rows(data, "stdlib", errors)
    if errors:
        raise ValueError("support probe errors:\n" + "\n".join(errors))
    receipts = _island_receipts()
    packages, fences = _package_rows(receipts)
    score = _load_score(score_path)
    language = _language_rows(score)
    ladder = _ladder_rows(ladder_path)
    previous = _load_previous(previous_path, shards_fallback=True)
    pinned = _load_previous(pin) if pin else None
    commit = pinned["commit"] if pinned else _commit()
    generated = pinned["generated"] if pinned else _generated(date)
    packages_full = sum(1 for row in packages if row["status"] == STATUS_FULL)
    packages_partial = sum(1 for row in packages if row["status"] == STATUS_PARTIAL)
    packages_none = sum(1 for row in packages if row["status"] == STATUS_NONE)
    weighted_pass = 0.0
    if score:
        weights = score.get("weights", {})
        weighted_pass = round(
            sum(weights.get(row["id"], 1.0) for row in score.get("rows", []) if row["outcome"] == "pass"), 3
        )
    elif previous:
        weighted_pass = float(previous.get("summary", {}).get("weighted_pass", 0.0))
    point = {
        "date": generated,
        "commit": commit,
        "weighted_pass": weighted_pass,
        "packages_full": packages_full,
        "packages_partial": packages_partial,
        "packages_none": packages_none,
        "fences": sum(row["fences"] for row in packages),
    }
    document = {
        "schema": SCHEMA_VERSION,
        "generated": generated,
        "commit": commit,
        "sources": {
            "support_data": "scripts/support_data.toml",
            "pins": "benchmarks/compat/top100/pins.json",
            "coverage": "pyscriptc coverage over benchmarks/compat/top100/src",
            "score": _relative(score_path),
        },
        "channel": {
            "released": _project_version(),
            "install_released": "uv tool install pyscriptc",
            "install_master": "uv pip install git+https://github.com/sigilco/pyscriptc",
        },
        "island": _island_section(receipts, generated),
        "summary": {
            "builtins_full": sum(1 for row in builtins if row["status"] == STATUS_FULL),
            "builtins_partial": sum(1 for row in builtins if row["status"] == STATUS_PARTIAL),
            "builtins_none": sum(1 for row in builtins if row["status"] == STATUS_NONE),
            "stdlib_full": sum(1 for row in stdlib if row["status"] == STATUS_FULL),
            "stdlib_partial": sum(1 for row in stdlib if row["status"] == STATUS_PARTIAL),
            "stdlib_none": sum(1 for row in stdlib if row["status"] == STATUS_NONE),
            "packages_full": packages_full,
            "packages_partial": packages_partial,
            "packages_none": packages_none,
            "weighted_pass": weighted_pass,
            "fences": point["fences"],
        },
        "builtins": builtins,
        "stdlib": stdlib,
        "packages": packages,
        "language": language,
        "ladder": ladder,
        "fences": fences,
        "history": _history(previous, point),
    }
    problems = validate(document)
    if problems:
        raise ValueError("the document does not match the schema:\n" + "\n".join(problems))
    return document


def _ladder_rows(path: Path | None) -> dict[str, Any]:
    """The ladder section, from the ladder document.

    The section is empty when there is no ladder document, so the site
    renders "no ladder data yet" instead of failing.
    """
    empty: dict[str, Any] = {"corpus": "", "rungs": [], "lanes": [], "r0": {}}

    def _r0(document: dict[str, Any] | None) -> dict[str, Any]:
        """The R0 section: the vendored real-script rate plus the 30-point trend."""
        if not document:
            return {}
        r0 = document.get("r0")
        if not isinstance(r0, dict):
            return {}
        return {
            "rung": r0.get("rung", "R0"),
            "label": r0.get("label", ""),
            "corpus": r0.get("corpus", ""),
            "total": r0.get("total", 0),
            "passed": r0.get("passed", 0),
            "rate": r0.get("rate", 0.0),
            "fences": r0.get("fences", 0),
            "date": r0.get("date", ""),
            "blockers": [
                {
                    "family": row.get("family", ""),
                    "rootCause": row.get("rootCause", ""),
                    "scriptsBlocked": row.get("scriptsBlocked", 0),
                    "scriptsAlone": row.get("scriptsAlone", 0),
                }
                for row in r0.get("blockers", [])
            ],
            "rootCauses": [
                {
                    "cause": row.get("cause", ""),
                    "scriptsReleased": row.get("scriptsReleased", 0),
                }
                for row in r0.get("rootCauses", [])
            ],
            "history": [
                {
                    "date": row.get("date", ""),
                    "passed": row.get("passed", 0),
                    "total": row.get("total", 0),
                    "rate": row.get("rate", 0.0),
                }
                for row in r0.get("history", [])
            ],
        }

    document = _load_previous(path) if path else None
    if not document:
        return empty
    rungs = document.get("rungs", [])
    r4 = document.get("r4", {})
    lanes = r4.get("lanes", [])
    r0 = _r0(document)
    return {
        "corpus": "benchmarks/scripts_corpus",
        "rungs": [
            {
                "rung": row.get("rung", ""),
                "label": row.get("label", ""),
                "corpus": row.get("corpus", ""),
                "total": row.get("total", 0),
                "compiled": row.get("compiled", 0),
                "passed": row.get("passed", 0),
                "measured": row.get("measured", False),
            }
            for row in rungs
        ],
        "lanes": [
            {
                "lane": row.get("lane", ""),
                "imports": row.get("imports", 0),
                "share": row.get("share", 0.0),
            }
            for row in lanes
        ],
        "selfContainedShare": r4.get("selfContainedShare", 0.0),
        "trees": r4.get("trees", 0),
        "r0": r0,
    }


def _load_score(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _relative(path: Path | None) -> str:
    """A path relative to the repository root, so the file does not leak a home directory."""
    if path is None:
        return ""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _load_previous(path: Path | None, shards_fallback: bool = False) -> dict[str, Any] | None:
    if path is not None and path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
    if not shards_fallback:
        return None
    # The committed form is the shard tree; the monolith is a local artifact
    # that a fresh checkout does not carry. Assemble the previous document
    # from the shards so the history and the weighted score carry forward.
    try:
        return assemble_document("compat")
    except (OSError, json.JSONDecodeError, KeyError):
        return None


def render(document: dict[str, Any]) -> str:
    """The canonical text of the document: two-space indent, one trailing newline."""
    return json.dumps(document, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


# Sections a `--check` compares. The generated date and the commit change with
# every run, so the check compares what the tree measures and leaves the
# run-time stamps to the nightly.
_MEASURED_SECTIONS = ("builtins", "stdlib", "packages", "fences", "language", "ladder", "summary")


def check(document: dict[str, Any], out: Path, measured: bool = False) -> list[str]:
    """Problems when the committed file disagrees with the tree.

    `measured=True` (a `--score` run) compares the run-stamped top level too:
    the nightly is about to overwrite the file, so its date and commit must be
    part of the diff.
    """
    if not out.exists():
        return [f"missing: {out} (run scripts/build_compat_json.py)"]
    try:
        committed = json.loads(out.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [f"{out} is not valid JSON: {error}"]
    problems: list[str] = []
    if not measured:
        document = {key: value for key, value in document.items() if key in _MEASURED_SECTIONS}
        committed = {key: value for key, value in committed.items() if key in _MEASURED_SECTIONS}
    if document != committed:
        differing = sorted(key for key in set(document) | set(committed) if document.get(key) != committed.get(key))
        problems.append(f"stale (run scripts/build_compat_json.py): {out}, sections differ: {', '.join(differing)}")
    return problems


def write_atomic(path: Path, text: str) -> None:
    """Write the text so an interrupted run never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the compat site data file.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output path")
    parser.add_argument("--score", type=Path, default=None, help="compat2 scorer output to read")
    parser.add_argument("--ladder", type=Path, default=None, help="ladder document to read")
    parser.add_argument("--previous", type=Path, default=None, help="previous compat.json, for the history")
    parser.add_argument("--date", default=None, help="measurement date (YYYY-MM-DD)")
    parser.add_argument("--check", action="store_true", help="fail when the measured sections differ from the file")
    args = parser.parse_args(argv)
    previous = args.previous if args.previous is not None else args.out
    try:
        document = build(score_path=args.score, previous_path=previous, date=args.date, ladder_path=args.ladder)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    if args.check:
        problems = commit_document("compat", document, check=True)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            print("compat shards are stale (run scripts/build_compat_json.py)", file=sys.stderr)
            return 1
        print("current: data/compat/compat/")
        return 0
    commit_document("compat", document)
    print("wrote data/compat/compat/ shards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
