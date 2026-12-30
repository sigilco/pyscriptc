# SPDX-License-Identifier: Apache-2.0
"""Shared compile-plane receipt assertion for the tui harnesses."""

import json
import os


def compile_native_failure(binary: str) -> str:
    path = binary + ".report.json"
    if not os.path.isfile(path):
        return "compile receipt missing: " + path
    with open(path) as fh:
        report = json.load(fh)
    plane = report.get("planeMap", {})
    if plane.get("moduleTopLevel") != "native":
        return "compile receipt is not native: " + str(plane.get("moduleTopLevel"))
    if report.get("requiresLibpython"):
        return "compile receipt still requires libpython"
    return ""
