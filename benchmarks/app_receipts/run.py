# SPDX-License-Identifier: Apache-2.0
"""Run application receipts.

    uv run python -m benchmarks.app_receipts.run                     # every committed scenario
    uv run python -m benchmarks.app_receipts.run path/to/scenario --outdir nightly/app-receipts
    uv run python -m benchmarks.app_receipts.run --variant native --iterations 10
    uv run python -m benchmarks.app_receipts.run --validate receipt.json

Exit codes: 0 when every variant passed (a variant this host has no runner
for is reported and tolerated, unless `--require-runner`), 1 when any
variant failed, 2 for an invalid scenario, document or command line.

The harness is not part of the baseline gate: its numbers have no
reference population yet.

Design: .agents/docs/benchmarks/app-receipts.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path

from benchmarks.app_receipts.artifact_dependencies import (
    DependencyArtifacts,
    LockedArtifactProvider,
    dependency_manifest_payload,
)
from benchmarks.app_receipts.dependencies import LockedSiteDirectory
from benchmarks.app_receipts.harness import (
    Extensions,
    InvalidReceipt,
    measure_scenario,
    summary_text,
    write_receipt,
)
from benchmarks.app_receipts.manifest import MANIFEST_NAME, ManifestError, load_scenario
from benchmarks.app_receipts.schema import validate

SCENARIOS = Path(__file__).resolve().parent / "scenarios"


def default_scenarios() -> list[Path]:
    paths = sorted(path.parent for path in SCENARIOS.glob(f"*/{MANIFEST_NAME}"))
    if os.environ.get("PYSC_NETWORK_TESTS") == "1":
        return paths
    return [
        path
        for path in paths
        if not tomllib.loads((path / MANIFEST_NAME).read_text(encoding="utf-8")).get("network", False)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="benchmarks.app_receipts.run",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "scenarios", nargs="*", metavar="DIR", help="scenario directories (default: the committed ones)"
    )
    parser.add_argument("--outdir", default="nightly/app-receipts", metavar="DIR", help="where receipts are written")
    parser.add_argument("--variant", action="append", default=[], metavar="NAME", help="only this variant; repeatable")
    parser.add_argument("--iterations", type=int, metavar="N", help="samples per timed metric (default: the manifest)")
    parser.add_argument("--oracle", metavar="PYTHON", help="the CPython 3.14 oracle (default: the pinned resolver)")
    parser.add_argument(
        "--deps-site",
        metavar="DIR",
        help="a staged site directory of locked artifacts, for exactly one scenario",
    )
    parser.add_argument(
        "--host-label",
        default="",
        metavar="LABEL",
        help="name this host's reference population, to keep two hosts of one platform apart",
    )
    parser.add_argument("--require-runner", action="store_true", help="a variant without a runner fails the run")
    parser.add_argument("--summary", metavar="PATH", help="also append the markdown summaries to this file")
    parser.add_argument("--validate", metavar="FILE", help="validate a receipt document and exit")
    args = parser.parse_args(argv)

    if args.validate:
        return _validate_file(Path(args.validate))
    if args.iterations is not None and args.iterations < 1:
        parser.error("--iterations must be at least 1")
    if args.host_label and not re.fullmatch(r"[A-Za-z0-9._]+", args.host_label):
        parser.error("--host-label may use letters, digits, dots and underscores")
    directories = [Path(item) for item in args.scenarios] or default_scenarios()
    if args.deps_site and len(directories) != 1:
        parser.error("--deps-site needs exactly one scenario")

    try:
        scenarios = [load_scenario(directory) for directory in directories]
    except ManifestError as error:
        print(f"invalid scenario: {error}", file=sys.stderr)
        return 2
    names = [scenario.name for scenario in scenarios]
    if len(names) != len(set(names)):
        print("two scenarios share a name, so their receipts would overwrite each other", file=sys.stderr)
        return 2

    failures = 0
    for scenario in scenarios:
        artifact_backed = (
            scenario.lock is not None
            and scenario.lock.name.startswith("pylock")
            and not args.deps_site
            and scenario.dependency_site is None
        )
        extensions = Extensions(
            dependencies=(
                LockedSiteDirectory(Path(args.deps_site).resolve())
                if args.deps_site
                else LockedArtifactProvider()
                if artifact_backed
                else None
            ),
            payload_readers=(dependency_manifest_payload,) if artifact_backed else (),
            measurers=(DependencyArtifacts(),) if artifact_backed else (),
        )
        try:
            document = measure_scenario(
                scenario,
                oracle=args.oracle,
                variants=args.variant,
                iterations=args.iterations,
                host_label=args.host_label,
                extensions=extensions,
            )
            written = write_receipt(document, Path(args.outdir))
        except (ValueError, InvalidReceipt) as error:
            print(f"{scenario.name}: {error}", file=sys.stderr)
            return 2
        text = summary_text(document)
        print(text)
        for path in written:
            print(f"wrote {path}")
        if args.summary:
            with Path(args.summary).open("a", encoding="utf-8") as handle:
                handle.write(text)
        failures += document["summary"]["failed"]
        if args.require_runner:
            failures += document["summary"]["unsupported"]
    return 1 if failures else 0


def _validate_file(path: Path) -> int:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"{path}: not a readable JSON document: {error}", file=sys.stderr)
        return 2
    problems = validate(document)
    for problem in problems:
        print(f"{path}: {problem}", file=sys.stderr)
    if problems:
        return 2
    print(f"{path}: valid {document['schema']} version {document['schemaVersion']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
