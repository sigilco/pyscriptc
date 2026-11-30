# SPDX-License-Identifier: Apache-2.0
"""Issue #1458 fixture: one top-level island import (flask) whose boundary demotes the module."""

import flask

app = flask.Flask(__name__)


def parse_header(raw: int) -> int:
    return raw + 1


def route_key(prefix: int) -> int:
    return parse_header(prefix) * 2


def render_size() -> int:
    return route_key(3)
