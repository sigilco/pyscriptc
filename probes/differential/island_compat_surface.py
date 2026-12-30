# SPDX-License-Identifier: Apache-2.0
"""Embedded-island compat veneer imports resolve and behave like CPython."""

from __future__ import annotations

import io
import sqlite3
import sys
import tokenize
from dataclasses import dataclass
from typing import Annotated

from pyscriptc import Field, db_query, dump, parse

_tokens = len(list(tokenize.generate_tokens(io.StringIO("x=1").readline)))


@dataclass
class Item:
    x: Annotated[int, Field(alias="X")]


item = parse(Item, '{"X": 2, "extra": true}')
print("parse", item.x, dump(item))
conn = sqlite3.connect(":memory:")
conn.execute("create table item (X integer)")
conn.execute("insert into item values (3)")
print("db", db_query(Item, conn, "select X from item")[0].x)
print("tokens", _tokens > 0)
print("version", sys.modules["pyscriptc"].__version__)
