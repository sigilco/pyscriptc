# SPDX-License-Identifier: Apache-2.0
"""`--ffi` manifests bind every module of a `--program` tree (issue #1453).

The catalog pass, which learns each unit's exports before the real pass
lowers them, ran without the manifest table. A sibling that annotated a
handle type fenced there (`PS1106`), its definition left the export table
and the caller's import fenced after it.

The lowering tests below need no C toolchain. The end-to-end test replays
`probes/differential/sqlite3_program/`, the AGENTS.md differential-probe
row: the tree runs on the pinned CPython and as a binary under the sqlite
manifest, and the two byte-compare on stdout, stderr and the exit code.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.sanexec import run_binary

from pyscriptc.boxed import boxed_definitions
from pyscriptc.ffi_manifest import load_manifests
from pyscriptc.lower import lower_file
from pyscriptc.package import lower_directory
from pyscriptc.stdlib_queue import ffi_manifests
from pyscriptc.tirserde import node_to_dict

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-sqlite"
PROBE = ROOT / "probes" / "differential" / "sqlite3_program"

STORE = """
import sqlite3


def make_row(db: sqlite3.Connection, k: str, v: int) -> int:
    cur: sqlite3.Cursor = db.execute("INSERT OR REPLACE INTO t VALUES (?, ?)", [k, v])
    return cur.lastrowid
"""

MAIN = """
import sqlite3

from store import make_row


def main() -> None:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t (k TEXT PRIMARY KEY, v INTEGER)")
    print(make_row(db, "a", 1))
    db.close()


main()
"""

# `exec` does not lower, so under the definitions tier a definition that
# calls it rides the island floor.
ISLAND_STORE = """
import sqlite3


def dyn(db: sqlite3.Connection) -> int:
    ns: dict[str, int] = {}
    exec("x = 1", {}, ns)
    db.execute("SELECT 1")
    return ns["x"]


def native(db: sqlite3.Connection) -> int:
    db.execute("SELECT 1")
    return 2
"""


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "prog"
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _lower(root: Path) -> dict[str, Any]:
    module, _ = lower_directory(root, program_mode=True, ffi=load_manifests([ADAPTER / "ffi.toml"]))
    return module


def _fences(module: dict[str, Any]) -> list[tuple[str, str]]:
    return [(Path(item["span"]["file"]).name, item["code"]) for item in module["fences"]]


def _function(module: dict[str, Any], name: str) -> dict[str, Any]:
    return next(item for item in module["functions"] if item["name"] == name)


def _body_text(module: dict[str, Any], name: str) -> str:
    return json.dumps(node_to_dict(_function(module, name)["body"]))


def test_a_sibling_signature_names_a_handle_type(tmp_path: Path) -> None:
    """The issue's repro: no fence in the sibling, none at the caller."""
    module = _lower(_tree(tmp_path, {"__main__.py": MAIN, "store.py": STORE}))
    assert _fences(module) == []
    param = _function(module, "store.make_row")["params"][0]["type"]
    assert (param["name"], param.get("handle")) == ("Connection", True)


@pytest.mark.parametrize(
    ("statement", "spelling"),
    [
        ("import sqlite3", "sqlite3.Connection"),
        ("import sqlite3 as sql", "sql.Connection"),
        ("from sqlite3 import Connection", "Connection"),
        ("from sqlite3 import Connection as Db", "Db"),
    ],
)
def test_every_import_spelling_binds_in_a_sibling(tmp_path: Path, statement: str, spelling: str) -> None:
    store = f"{statement}\n\n\ndef touch(db: {spelling}) -> int:\n    return db.commit()\n"
    main = (
        "import sqlite3\n\nfrom store import touch\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    print(touch(db))\n    db.close()\n\n\nmain()\n'
    )
    module = _lower(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert _fences(module) == []
    assert _function(module, "store.touch")["params"][0]["type"]["name"] == "Connection"


def test_the_manifest_alias_binds_beside_the_module_name(tmp_path: Path) -> None:
    """One sibling spells the manifest's alias, the entry spells the module."""
    store = (
        "import pyscriptc_sqlite\n\n\ndef count() -> int:\n"
        '    db: pyscriptc_sqlite.Connection = pyscriptc_sqlite.connect(":memory:")\n'
        '    cur: pyscriptc_sqlite.Cursor = db.execute("SELECT 1")\n'
        "    return len(cur.fetchall())\n"
    )
    main = (
        "import sqlite3\n\nfrom store import count\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    print(count())\n    db.close()\n\n\nmain()\n'
    )
    module = _lower(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert _fences(module) == []


def test_the_probe_tree_lowers_without_a_fence() -> None:
    """A nested module, an alias, a handle field and a handle return."""
    module = _lower(PROBE)
    assert _fences(module) == []
    returned = _function(module, "persist.search.select")["returnType"]
    assert (returned["name"], returned.get("handle")) == ("Cursor", True)


def test_the_caller_owns_a_handle_a_sibling_returns(tmp_path: Path) -> None:
    """The returned handle frees in the caller's scope; the borrow does not."""
    store = (
        "import sqlite3\n\n\ndef open_db() -> sqlite3.Connection:\n"
        '    return sqlite3.connect(":memory:")\n\n\n'
        "def touch(db: sqlite3.Connection) -> int:\n    return db.commit()\n"
    )
    main = (
        "from store import open_db, touch\n\n\ndef main() -> None:\n"
        "    db = open_db()\n    print(touch(db))\n\n\nmain()\n"
    )
    module = _lower(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert _fences(module) == []
    assert "ps_ffi_sqlite_close" in _body_text(module, "__main__.main")
    assert "ps_ffi_sqlite_close" not in _body_text(module, "store.open_db")
    assert "ps_ffi_sqlite_close" not in _body_text(module, "store.touch")


def test_a_sibling_cannot_consume_a_borrowed_handle(tmp_path: Path) -> None:
    """The one-module ownership rule holds across the boundary, as one fence."""
    store = "import sqlite3\n\n\ndef shut(db: sqlite3.Connection) -> None:\n    db.close()\n"
    main = (
        "import sqlite3\n\nfrom store import shut\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    shut(db)\n\n\nmain()\n'
    )
    module = _lower(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert _fences(module) == [("store.py", "PS4011")]


def test_a_returned_handle_is_dead_after_the_caller_closes_it(tmp_path: Path) -> None:
    store = 'import sqlite3\n\n\ndef open_db() -> sqlite3.Connection:\n    return sqlite3.connect(":memory:")\n'
    main = (
        "from store import open_db\n\n\ndef main() -> None:\n"
        "    db = open_db()\n    db.close()\n    db.commit()\n\n\nmain()\n"
    )
    module = _lower(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert ("__main__.py", "PS4010") in _fences(module)


def test_a_dependency_module_sees_the_manifest(tmp_path: Path) -> None:
    """A script's dependency root lowers its units through the same table."""
    deps = tmp_path / "deps"
    deps.mkdir()
    (deps / "store.py").write_text(STORE, encoding="utf-8")
    script = tmp_path / "script.py"
    script.write_text(MAIN, encoding="utf-8")
    module, _ = lower_file(str(script), dep_roots=[deps], ffi=load_manifests([ADAPTER / "ffi.toml"]))
    assert _fences(module) == []


def test_the_manifest_table_does_not_outlive_the_compile(tmp_path: Path) -> None:
    _lower(_tree(tmp_path, {"__main__.py": MAIN, "store.py": STORE}))
    assert ffi_manifests() == {}


# The native/island seam. A handle is a native pointer and island code runs
# against CPython's own objects, so a handle never crosses.


def _lower_boxed(root: Path) -> dict[str, Any]:
    with boxed_definitions(True):
        return _lower(root)


def test_an_island_sibling_keeps_its_own_handles_beside_a_native_entry(tmp_path: Path) -> None:
    store = (
        "import sqlite3\n\n\ndef dyn() -> int:\n"
        '    db = sqlite3.connect(":memory:")\n    ns: dict[str, int] = {}\n'
        '    exec("x = 1", {}, ns)\n    db.close()\n    return ns["x"]\n'
    )
    main = (
        "import sqlite3\n\nfrom store import dyn\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    n: int = dyn()\n    print(n)\n    db.close()\n\n\nmain()\n'
    )
    module = _lower_boxed(_tree(tmp_path, {"__main__.py": main, "store.py": store}))
    assert _fences(module) == []
    planes = module["fallback"]["functions"]
    assert (planes["__main__.main"], planes["store.dyn"]) == ("native", "island")


def test_a_caller_that_passes_a_handle_to_the_island_moves_there(tmp_path: Path) -> None:
    main = (
        "import sqlite3\n\nfrom store import dyn\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    print(dyn(db))\n    db.close()\n\n\nmain()\n'
    )
    module = _lower_boxed(_tree(tmp_path, {"__main__.py": main, "store.py": ISLAND_STORE}))
    assert _fences(module) == []
    planes = module["fallback"]["functions"]
    assert planes["__main__.main"] == "island"
    assert planes["store.dyn"] == "island"
    assert planes["store.native"] == "native"


def test_a_caller_that_needs_both_planes_is_one_refusal(tmp_path: Path) -> None:
    """The documented limit: one fence naming the compiled callee, no cascade."""
    main = (
        "import sqlite3\n\nfrom store import dyn, native\n\n\ndef main() -> None:\n"
        '    db = sqlite3.connect(":memory:")\n    print(native(db))\n    print(dyn(db))\n'
        "    db.close()\n\n\nmain()\n"
    )
    module = _lower_boxed(_tree(tmp_path, {"__main__.py": main, "store.py": ISLAND_STORE}))
    assert _fences(module) == [("__main__.py", "PS2002")]
    assert "cannot call the compiled function store.native" in module["fences"][0]["message"]


# End to end.


def _oracle_bin() -> str:
    """The pinned CPython 3.14 interpreter, else python3.14, else sys."""
    pinned = sorted((Path.home() / ".local/share/uv/python").glob("cpython-3.14.*-*/bin/python3"))
    if pinned:
        return str(pinned[-1])
    return shutil.which("python3.14") or sys.executable


def _fetch_vendor() -> None:
    spec = importlib.util.spec_from_file_location("sqlite_fetch_vendor", ADAPTER / "fetch_vendor.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        module.fetch()
    except OSError as exc:  # offline: the pin can not be fetched
        pytest.skip(f"cannot fetch the pinned sqlite amalgamation: {exc}")


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(shutil.which("python3.14") is None, reason="python3.14 oracle not on PATH")
@pytest.mark.parametrize(
    "extra",
    [
        [],
        pytest.param(
            ["--sanitize", "address,undefined"],
            marks=pytest.mark.xfail(
                reason=(
                    "the opt_list shells of the row results leak in the direct "
                    "emission lane: container teardown is the stage-3 scope of "
                    "#2329 (the pre-ARC universal leak masked them)"
                ),
                strict=False,
            ),
        ),
    ],
    ids=["plain", "sanitized"],
)
def test_the_program_probe_matches_cpython(tmp_path: Path, extra: list[str]) -> None:
    _fetch_vendor()
    binary = tmp_path / "probe.bin"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(PROBE),
            "--program",
            "--ffi",
            str(ADAPTER / "ffi.toml"),
            *extra,
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
    )
    assert built.returncode == 0, built.stderr.decode("utf-8", "replace")
    native = run_binary(binary, capture_output=True, timeout=120, cwd=tmp_path)
    oracle = subprocess.run(
        [_oracle_bin(), "-B", str(PROBE)],
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
    )
    assert (native.stdout, native.stderr, native.returncode) == (oracle.stdout, oracle.stderr, oracle.returncode)
    assert b"total 325" in native.stdout
