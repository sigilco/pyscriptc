# SPDX-License-Identifier: Apache-2.0
"""os errors raise the errno's OSError subclass with CPython's message."""

import os
import pathlib
import sys


def run() -> int:
    try:
        open("/tmp/definitely_missing_xyz").read()
    except FileNotFoundError as e:
        print("open:", str(e))
    try:
        pathlib.Path("/tmp/definitely_missing_xyz").read_text()
    except FileNotFoundError as e:
        print("read_text:", str(e))
    try:
        pathlib.Path("/tmp").read_text()
    except IsADirectoryError as e:
        print("isdir:", str(e))
    try:
        pathlib.Path("/no/such/dir/f.txt").write_text("x")
    except FileNotFoundError as e:
        print("write:", str(e))
    try:
        open("/tmp/definitely_missing_xyz")
    except OSError:
        print("subclass catches as OSError")
    try:
        open("/tmp/definitely_missing_xyz")
    except RuntimeError:
        print("wrong type")
    except OSError:
        print("not a RuntimeError")
    try:
        os.remove("/tmp/definitely_missing_xyz")
    except FileNotFoundError as e:
        print("remove:", str(e))
    try:
        os.rename("/tmp/definitely_missing_a", "/tmp/b")
    except FileNotFoundError as e:
        print("rename:", str(e))
    return 0


sys.exit(run())
