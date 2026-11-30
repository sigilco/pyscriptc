# SPDX-License-Identifier: Apache-2.0
"""The receipt document schema, version 1, and its validator.

The validator is plain Python with no third-party dependency, the same
posture as `scripts/build_receipts_json.py`. It is strict: an unknown key
is a problem, so a change of shape is a change of `SCHEMA_VERSION`.

The shape is documented in `.agents/docs/benchmarks/app-receipts.md`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from typing import Any

SCHEMA_ID = "pyscriptc.app-receipt"
SCHEMA_VERSION = 1

# Every way a variant can end other than "passed".
FAILURE_KINDS = (
    "dependency-failure",
    "compile-refusal",
    "compile-error",
    "oracle-mismatch",
    "run-failure",
    "byte-mismatch",
    "plane-expectation",
    "measurement-failure",
    "unsupported-runner",
)
STATUSES = ("passed", *FAILURE_KINDS)
METRIC_STATUSES = ("measured", "unavailable", "failed")

Check = Callable[[Any], bool]


def status_of(failures: list[dict[str, Any]]) -> str:
    """The variant status: the first real failure, else a missing runner, else passed."""

    kinds = [failure["kind"] for failure in failures]
    real = [kind for kind in kinds if kind != "unsupported-runner"]
    if real:
        return real[0]
    return kinds[0] if kinds else "passed"


def summarize(variants: list[dict[str, Any]]) -> dict[str, int]:
    statuses = [variant["status"] for variant in variants]
    passed = statuses.count("passed")
    unsupported = statuses.count("unsupported-runner")
    return {
        "variants": len(statuses),
        "passed": passed,
        "failed": len(statuses) - passed - unsupported,
        "unsupported": unsupported,
    }


def _text(value: Any) -> bool:
    return isinstance(value, str)


def _name(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _boolean(value: Any) -> bool:
    return type(value) is bool


def _digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _plane(value: Any) -> bool:
    return value in ("native", "island")


def _list_of(check: Check) -> Check:
    return lambda value: isinstance(value, list) and all(check(item) for item in value)


def _record(**fields: Check) -> Check:
    def check(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and set(value) == set(fields)
            and all(field(value[key]) for key, field in fields.items())
        )

    return check


_COUNTS = _record(native=_count, island=_count)
_DISTRIBUTION = _record(name=_name, version=_name)

# The fields of each core metric when it is `measured`.
METRICS: Mapping[str, Mapping[str, Check]] = {
    "artifact": {"kind": lambda v: v in ("file", "directory"), "bytes": _count, "files": _count},
    "dependencyPayload": {
        "source": _name,
        "bytes": _count,
        "files": _count,
        "distributions": _list_of(_DISTRIBUTION),
    },
    "planes": {
        "moduleTopLevel": _plane,
        "native": _count,
        "island": _count,
        "demoted": _count,
        "functions": _COUNTS,
        "classes": _COUNTS,
        "nativeShare": lambda v: v is None or (_number(v) and v <= 1),
    },
    "requiresLibpython": {"value": _boolean},
    "coldStart": {
        "unit": lambda v: v == "ms",
        "samples": _list_of(_number),
        "median": _number,
        "min": _number,
        "max": _number,
        "processCache": _name,
        "pageCache": _name,
    },
    "memory": {
        "unit": lambda v: v == "bytes",
        "method": _name,
        "samples": _list_of(_count),
        "median": _count,
        "max": _count,
    },
    "executedNativeShare": {"value": lambda v: _number(v) and v <= 1},
}

_COMPILE: Mapping[str, Check] = {"durationMs": _number}
_ORACLE: Mapping[str, Check] = {
    "exitCode": lambda v: type(v) is int,
    "stdoutBytes": _count,
    "stdoutSha256": _digest,
    "stderrBytes": _count,
    "stderrSha256": _digest,
    "matchesExpected": _boolean,
}
_PARITY: Mapping[str, Check] = {
    "stdout": _boolean,
    "stderr": _boolean,
    "exitCode": _boolean,
    "actualExitCode": lambda v: type(v) is int,
    "firstRunMs": _number,
}


def validate(document: Any) -> list[str]:
    """The problems in a receipt document. An empty list means it is valid."""

    problems: list[str] = []
    top = {"schema", "schemaVersion", "generated", "commit", "toolchain", "host"}
    top |= {"scenario", "dependencies", "oracle", "variants", "summary"}
    if not _keys(problems, document, top, "document"):
        return problems
    if document["schema"] != SCHEMA_ID:
        problems.append(f"schema is {document['schema']!r}, expected {SCHEMA_ID!r}")
    if type(document["schemaVersion"]) is not int or document["schemaVersion"] != SCHEMA_VERSION:
        problems.append(f"schemaVersion is {document['schemaVersion']!r}, expected {SCHEMA_VERSION}")
    _fields(problems, document, {"generated": _name, "commit": _text}, "document")
    _exact(problems, document["toolchain"], dict.fromkeys(("pyscriptc", "oracle", "zig", "clang"), _text), "toolchain")
    host_fields = {"population": _name, "system": _name, "release": _text, "machine": _name, "cpuCount": _count}
    host_ok = _exact(problems, document["host"], host_fields, "host")
    scenario_ok = _exact(
        problems,
        document["scenario"],
        {
            "name": _name,
            "description": _text,
            "manifestSha256": _digest,
            "sourceSha256": _digest,
            "lock": lambda v: v is None or _record(file=_name, sha256=_digest)(v),
            "iterations": lambda v: _count(v) and v >= 1,
        },
        "scenario",
    )
    _metric(
        problems,
        document["dependencies"],
        {"provider": _name, "distributions": _list_of(_DISTRIBUTION)},
        "dependencies",
    )
    oracle_ok = _metric(problems, document["oracle"], _ORACLE, "oracle")
    variants = document["variants"]
    if not isinstance(variants, list) or not variants:
        problems.append("variants is not a non-empty list")
        return problems
    if not (host_ok and scenario_ok and oracle_ok):
        return problems
    names: set[str] = set()
    sound = True
    for index, variant in enumerate(variants):
        if not _variant(problems, variant, document, f"variants[{index}]"):
            sound = False
            continue
        if variant["name"] in names:
            problems.append(f"variant {variant['name']!r} appears twice")
        names.add(variant["name"])
    if sound and document["summary"] != summarize(variants):
        problems.append("summary does not count the variants")
    return problems


def _variant(problems: list[str], variant: Any, document: dict[str, Any], where: str) -> bool:
    keys = {"name", "compileArgs", "target", "execution", "status", "failures", "compile", "parity", "metrics"}
    if not _keys(problems, variant, keys, where):
        return False
    before = len(problems)
    _fields(
        problems,
        variant,
        {
            "name": _name,
            "compileArgs": _list_of(_text),
            "target": lambda v: v is None or _name(v),
            "status": lambda v: v in STATUSES,
            "failures": _list_of(_record(kind=lambda v: v in FAILURE_KINDS, detail=_name)),
        },
        where,
    )
    _exact(problems, variant["execution"], {"runner": _text, "population": _name}, f"{where}.execution")
    _metric(problems, variant["compile"], _COMPILE, f"{where}.compile")
    _metric(problems, variant["parity"], _PARITY, f"{where}.parity")
    metrics = variant["metrics"]
    if _keys(problems, metrics, {*METRICS, "extensions"}, f"{where}.metrics"):
        for name, fields in METRICS.items():
            _metric(problems, metrics[name], fields, f"{where}.metrics.{name}")
        extensions = metrics["extensions"]
        if not isinstance(extensions, dict):
            problems.append(f"{where}.metrics.extensions is not an object")
        else:
            for name, value in extensions.items():
                _metric(problems, value, None, f"{where}.metrics.extensions.{name}")
    if len(problems) != before:
        return False
    _consistency(problems, variant, document, where)
    return True


def _consistency(problems: list[str], variant: dict[str, Any], document: dict[str, Any], where: str) -> None:
    """The rules between fields: what a passing or untimed row may claim."""

    if variant["status"] != status_of(variant["failures"]):
        problems.append(f"{where}.status does not follow from its failures")
    parity = variant["parity"]
    matched = parity["status"] == "measured" and all(parity[key] for key in ("stdout", "stderr", "exitCode"))
    oracle = document["oracle"]
    oracle_ok = oracle["status"] == "measured" and oracle["matchesExpected"]
    if variant["status"] == "passed" and not (matched and oracle_ok and variant["compile"]["status"] == "measured"):
        problems.append(f"{where} passed without a compiled, byte-matched run against a verified oracle")
    metrics = variant["metrics"]
    timed = {"coldStart": metrics["coldStart"], "memory": metrics["memory"]}
    if not matched:
        for name, metric in {**timed, **metrics["extensions"]}.items():
            if metric["status"] == "measured":
                problems.append(f"{where} measured {name} for a program that did not match the oracle")
    iterations = document["scenario"]["iterations"]
    for name, metric in timed.items():
        if metric["status"] == "measured" and len(metric["samples"]) != iterations:
            problems.append(f"{where}.metrics.{name} does not have {iterations} samples")
    runner = variant["execution"]["runner"]
    host = document["host"]["population"]
    expected = host if runner in ("", "native") else f"{host}+{runner}"
    if variant["execution"]["population"] != expected:
        problems.append(f"{where}.execution.population is not {expected!r}")
    if runner != "native" and metrics["memory"]["status"] == "measured":
        problems.append(f"{where} reports memory without a native runner")


def _keys(problems: list[str], value: Any, keys: set[str], where: str) -> bool:
    if not isinstance(value, dict):
        problems.append(f"{where} is not an object")
        return False
    for key in sorted(keys - set(value)):
        problems.append(f"{where} is missing {key!r}")
    for key in sorted(set(value) - keys):
        problems.append(f"{where} has an unknown key {key!r}")
    return set(value) == keys


def _fields(problems: list[str], value: Mapping[str, Any], fields: Mapping[str, Check], where: str) -> bool:
    bad = [key for key, check in fields.items() if not check(value[key])]
    for key in bad:
        problems.append(f"{where}.{key} has an invalid value {value[key]!r}")
    return not bad


def _exact(problems: list[str], value: Any, fields: Mapping[str, Check], where: str) -> bool:
    return _keys(problems, value, set(fields), where) and _fields(problems, value, fields, where)


def _metric(problems: list[str], value: Any, fields: Mapping[str, Check] | None, where: str) -> bool:
    """A measurement object. `fields=None` is an extension: any measured fields."""

    if not isinstance(value, dict) or value.get("status") not in METRIC_STATUSES:
        problems.append(f"{where} is not a measurement with a known status")
        return False
    if value["status"] != "measured":
        return _exact(problems, value, {"status": _name, "reason": _name}, where)
    if fields is None:
        return True
    return _exact(problems, value, {"status": _name, **fields}, where)
