# SPDX-License-Identifier: Apache-2.0
"""Accidental demotion: untyped config glue at module top level (issue #1458)."""

import os

HERE = os.getcwd()


def normalize(x: int) -> int:
    return x + 1


def collapse(y: int) -> int:
    return normalize(y) - 1
