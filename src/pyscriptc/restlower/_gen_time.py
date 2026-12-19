"""GENERATED from lowering/time.toml by scripts/gen_lowering.py - do not edit.

time call lowering: the wall and monotonic clocks
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_time(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "time.time expects 0 argument(s)")
    return lo._abi_call("time", "time", [], {"kind": "float"}, "ps_time_time", span)


def _lower_monotonic(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "time.monotonic expects 0 argument(s)")
    return lo._abi_call("time", "monotonic", [], {"kind": "float"}, "ps_time_monotonic", span)


def _lower_perf_counter(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "time.perf_counter expects 0 argument(s)")
    return lo._abi_call("time", "perf_counter", [], {"kind": "float"}, "ps_time_perf_counter", span)


def _lower_process_time(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "time.process_time expects 0 argument(s)")
    return lo._abi_call("time", "process_time", [], {"kind": "float"}, "ps_time_process_time", span)


def _time_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "time":
        return _lower_time(lo, node, span)
    elif attr == "monotonic":
        return _lower_monotonic(lo, node, span)
    elif attr == "perf_counter":
        return _lower_perf_counter(lo, node, span)
    elif attr == "process_time":
        return _lower_process_time(lo, node, span)
    lo.fail(node, "PS2001", f"time.{attr} is not in the lowered subset of time")
    raise AssertionError("unreachable")
