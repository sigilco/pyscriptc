#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Hard-regression check for the network receipt JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_REFERENCE = HERE / "reference.json"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _number(row: dict[str, Any], key: str) -> float | None:
    value = row.get(key)
    if isinstance(value, int | float):
        return float(value)
    return None


def check_report(report: dict[str, Any], reference: dict[str, Any]) -> list[str]:
    """The hard regressions in one report, as human-readable problems."""
    if report.get("schema") != 1:
        return ["network report schema is not 1"]
    if reference.get("schema") != 1:
        return ["network reference schema is not 1"]
    margins = reference.get("margins", {})
    client_margin = float(margins.get("client_cpu_ratio", 0.0))
    server_rps_margin = float(margins.get("server_rps", 0.0))
    server_p99_margin = float(margins.get("server_p99", 0.0))
    if client_margin <= 1.0 or server_rps_margin <= 1.0 or server_p99_margin <= 1.0:
        return ["network reference margins must all be greater than 1"]

    actual_variants = {row.get("server_kind"): row for row in report.get("variants", []) if isinstance(row, dict)}
    problems: list[str] = []
    for kind, ref_variant in reference.get("variants", {}).items():
        actual = actual_variants.get(kind)
        if actual is None:
            problems.append(f"{kind}: missing server variant")
            continue

        actual_rows = {row.get("mode"): row for row in actual.get("client", []) if isinstance(row, dict)}
        for mode, ref_ratio in ref_variant.get("client", {}).items():
            row = actual_rows.get(mode)
            label = f"{kind}/{mode}"
            if row is None:
                problems.append(f"{label}: missing client row")
                continue
            if row.get("status") != "ok":
                detail = row.get("detail", row.get("status", "unknown"))
                problems.append(f"{label}: client row is not ok ({detail})")
                continue
            native_cpu = _number(row, "native_per_request_cpu_ms")
            cpython_cpu = _number(row, "cpython_per_request_cpu_ms")
            if native_cpu is None or cpython_cpu is None or native_cpu <= 0.0 or cpython_cpu <= 0.0:
                problems.append(f"{label}: missing positive per-request CPU measurement")
                continue
            ratio = native_cpu / cpython_cpu
            limit = float(ref_ratio) * client_margin
            if ratio > limit:
                problems.append(
                    f"{label}: native/cpython CPU ratio {ratio:.3f} exceeds the hard-regression limit {limit:.3f}"
                )

        server = actual.get("server")
        ref_server = ref_variant.get("server", {})
        if not isinstance(server, dict):
            problems.append(f"{kind}: missing server row")
            continue
        for key in ("get_rps", "post_rps"):
            actual_rps = _number(server, key)
            ref_rps = _number(ref_server, key)
            if actual_rps is None or ref_rps is None or actual_rps <= 0.0 or ref_rps <= 0.0:
                problems.append(f"{kind}/{key}: missing positive throughput measurement")
                continue
            floor = ref_rps / server_rps_margin
            if actual_rps < floor:
                problems.append(f"{kind}/{key}: throughput {actual_rps:.1f} req/s is below the floor {floor:.1f}")
        actual_p99 = _number(server, "get_p99_ms")
        ref_p99 = _number(ref_server, "get_p99_ms")
        if actual_p99 is None or ref_p99 is None or actual_p99 <= 0.0 or ref_p99 <= 0.0:
            problems.append(f"{kind}/get_p99_ms: missing positive latency measurement")
        else:
            ceiling = ref_p99 * server_p99_margin
            if actual_p99 > ceiling:
                problems.append(f"{kind}/get_p99_ms: latency {actual_p99:.3f} ms exceeds the ceiling {ceiling:.3f}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check a network receipt against the recorded hard-regression reference."
    )
    parser.add_argument("report", type=Path)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    args = parser.parse_args(argv)
    problems = check_report(_load(args.report), _load(args.reference))
    if problems:
        for problem in problems:
            print(f"network regression: {problem}", file=sys.stderr)
        return 1
    print("network receipt: no hard regression")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
