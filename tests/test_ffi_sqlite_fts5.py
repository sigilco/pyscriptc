# SPDX-License-Identifier: Apache-2.0
"""FTS5 in the pyscriptc-sqlite adapter (issue #1454).

`probes/differential/sqlite3_fts5.py` is the AGENTS.md differential-probe
row: one source, run on the pinned CPython 3.14 and on the compiled binary,
byte-compared on stdout, stderr and the exit code. The tests here replay it
and pin what a byte comparison cannot show: the refusals, whose exception
class differs from CPython's (divergence 96), the optional modules the
adapter does not compile, and the sanitizer pass over the FTS5 code.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_ffi_sqlite3_surface import ADAPTER, ZIG, _build, _manifest, _oracle, _run

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "probes" / "differential" / "sqlite3_fts5.py"

needs_oracle = pytest.mark.skipif(shutil.which("python3.14") is None, reason="python3.14 oracle not on PATH")
needs_zig = pytest.mark.skipif(not ZIG, reason="zig not on PATH")
needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="needs clang")


@needs_zig
@needs_oracle
def test_fts5_probe_matches_cpython(tmp_path: Path) -> None:
    """Create, insert, update, delete, MATCH and the ranking surface."""
    native = _run(_build(tmp_path, "fts5", PROBE), tmp_path)
    oracle = _oracle(tmp_path, "fts5", PROBE)
    assert native == oracle, f"native={native!r}\noracle={oracle!r}"
    assert native[2] == 0
    # An empty or truncated run on both sides would compare equal too.
    assert b"term 2\n" in native[0]
    assert b"score 2 -" in native[0]
    assert native[0].endswith(b"rebuilt 2\n")


@needs_zig
def test_fts5_refusals_and_the_modules_left_out(tmp_path: Path) -> None:
    """A bad MATCH query is catchable; only FTS5 joins the default build."""
    source = """
import sqlite3


def attempt(db: sqlite3.Connection, sql: str, params: list[object]) -> None:
    try:
        cur = db.execute(sql, params)
        print("ok", len(cur.fetchall()))
    except RuntimeError as exc:
        print(str(exc))


def main() -> None:
    db = sqlite3.connect(":memory:")
    attempt(db, "CREATE VIRTUAL TABLE note USING fts5(body)", [])
    attempt(db, "SELECT body FROM note WHERE note MATCH ?", ["AND"])
    attempt(db, "CREATE VIRTUAL TABLE other USING fts5(body, tokenize = 'nope')", [])
    attempt(db, "CREATE VIRTUAL TABLE old4 USING fts4(body)", [])
    attempt(db, "CREATE VIRTUAL TABLE old3 USING fts3(body)", [])
    attempt(db, "CREATE VIRTUAL TABLE boxes USING rtree(id, x0, x1)", [])
    db.close()


main()
"""
    path = tmp_path / "refusals.py"
    path.write_text(source, encoding="utf-8")
    native = _run(_build(tmp_path, "refusals", path), tmp_path)
    assert native == (
        b"ok 0\n"
        b'sqlite3: fts5: syntax error near "AND"\n'
        b"sqlite3: no such tokenizer: nope\n"
        b"sqlite3: no such module: fts4\n"
        b"sqlite3: no such module: fts3\n"
        b"sqlite3: no such module: rtree\n",
        b"",
        0,
    )


@pytest.mark.xfail(
    strict=True,
    reason="the free discipline this tests is the post-release memory-management program, not implemented: "
    "issue #2221 inventories the nine allocation sites (try-body env objects, growable-buffer backing stores, "
    "the connection handle). Never green; un-xfail when the runtime frees them.",
)
@needs_clang
def test_fts5_probe_is_clean_under_the_sanitizer(tmp_path: Path) -> None:
    """The index build, the queries and the close run clean under ASan+UBSan."""
    from pyscriptc.emit.llvm import emit_llvm, link_binary
    from pyscriptc.ffi_manifest import load_manifest
    from pyscriptc.lower import lower_source
    from pyscriptc.stdlib_queue import ffi_modules

    manifest = load_manifest(_manifest())
    with ffi_modules([manifest]):
        module = lower_source(PROBE.read_text(encoding="utf-8"), "fts5.py")
    assert module["fences"] == [], [fence["message"] for fence in module["fences"]]
    ll = tmp_path / "fts5.ll"
    ll.write_text(emit_llvm(module, standalone=True), encoding="utf-8")
    binary = tmp_path / "fts5_asan"
    link_binary(
        ll,
        binary,
        compile_units=manifest.compile_units(),
        include_dirs=[ADAPTER],
        sanitize=["address", "undefined"],
        driver="clang",
    )
    stdout, stderr, code = _run(binary, tmp_path)
    assert code == 0, stderr
    assert b"AddressSanitizer" not in stderr
    assert b"LeakSanitizer" not in stderr
    assert b"runtime error" not in stderr
    assert stdout.endswith(b"rebuilt 2\n")
