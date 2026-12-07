# SPDX-License-Identifier: Apache-2.0
"""list.append through a subscript or call receiver.

The push mutates the same sequence object the container read produced,
so `hits[k].append(x)` grows the list the dict holds the way CPython
does; the deslop.py audit walk collects hits into per-key lists this
way. The differential probe `probes/differential/append_subscript_receiver.py`
is the byte-exact row.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_append_through_dict_and_list_subscripts(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "appendrecv.py",
        "\n".join(
            [
                "def run() -> int:",
                "    hits: dict[str, list[str]] = {'a': [], 'b': ['x']}",
                "    hits['a'].append('one')",
                "    hits['b'].append('two')",
                "    print(hits['a'], hits['b'])",
                "    xs: list[list[int]] = [[1], [2]]",
                "    xs[0].append(10)",
                "    print(xs[0], xs[1])",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
