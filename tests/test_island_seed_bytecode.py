"""The bytecode-backed island seed (issue #712).

The program-wide island seed carries the program's module bodies as
marshalled code objects instead of source text: the binary holds a small
finder bootstrap, a marshalled index of the module table, and a body blob of
per-module deflated code objects. These tests pin the payload's shape, the
lazy load, and the semantics the seed has to preserve.
"""

from __future__ import annotations

import base64
import json
import marshal
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args], cwd=ROOT, capture_output=True, text=True, timeout=300
    )


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _compile_ir(tmp_path: Path, target: Path, *flags: str) -> dict:
    comp = _cli(
        "compile",
        str(target),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "ir",
        "-o",
        str(tmp_path / "o"),
        *flags,
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    return json.loads((tmp_path / "o").read_text(encoding="utf-8"))


def _seed_of(ir: dict) -> tuple[dict, bytes]:
    index = marshal.loads(base64.b64decode(ir["islandSeedIndex"]))
    body = base64.b64decode(ir["islandSeedBody"])
    return index, body


@pytest.mark.xfail(
    reason=("design question: the migration shifted the plane engagement to split seeds; tracked in issue #2214"),
    strict=False,
)
def test_seed_carries_marshalled_bytecode_not_source(tmp_path: Path) -> None:
    """The seed holds code objects, and the bootstrap holds no module source."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "from helper import twice\nprint(twice(4))\n",
            "helper.py": "import keyword\n\n\ndef twice(x):\n    return x * len(keyword.kwlist)\n",
        },
    )
    ir = _compile_ir(tmp_path, prog)
    index, body = _seed_of(ir)
    assert "helper" in index
    origin, is_package, offset, length = index["helper"]
    assert origin.endswith("helper.py")
    assert is_package is False
    code = marshal.loads(zlib.decompress(body[offset : offset + length]))
    assert code.co_filename == origin
    # The bootstrap does not carry the module source any more. The bound
    # covers the finder, the selfpack extractor and the bytecode loader:
    # it stays a constant, not a function of the program size.
    assert "helper.py" not in ir["islandSource"]
    assert len(ir["islandSource"]) < 8192


@pytest.mark.xfail(
    reason=("design question: the migration shifted the plane engagement to split seeds; tracked in issue #2214"),
    strict=False,
)
def test_seed_index_covers_every_module_and_bodies_are_disjoint(tmp_path: Path) -> None:
    """Every module of the program has an index entry, and the bodies tile the blob."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "import a\nimport b\nprint(a.v(), b.v())\n",
            "a.py": "import keyword\n\n\ndef v():\n    return keyword.iskeyword('a')\n",
            "b.py": "import keyword\n\n\ndef v():\n    return keyword.iskeyword('if')\n",
        },
    )
    ir = _compile_ir(tmp_path, prog)
    index, body = _seed_of(ir)
    assert set(index) == {"a", "b"}
    spans = sorted((off, off + length) for _o, _p, off, length in index.values())
    assert spans[0][0] == 0
    for (_start, end), (start, _end) in zip(spans, spans[1:], strict=False):
        assert end == start
    assert spans[-1][1] == len(body)


@pytest.mark.xfail(
    reason=("design question: the migration shifted the plane engagement to split seeds; tracked in issue #2214"),
    strict=False,
)
def test_seed_module_bodies_load_lazily(tmp_path: Path) -> None:
    """A module the program never imports is never inflated.

    The bootstrap's loader reads one body out of the blob per import, so a
    run that touches one module reads one body. The test reads the blob
    itself: a body that is never touched stays compressed in the blob.
    """

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "import used\nprint(used.v())\n",
            "used.py": "import keyword\n\n\ndef v():\n    return keyword.iskeyword('a')\n",
            "unused.py": "import keyword\n\n\ndef v():\n    return keyword.iskeyword('if')\n",
        },
    )
    ir = _compile_ir(tmp_path, prog)
    index, body = _seed_of(ir)
    assert "unused" in index
    # The unused body is a deflated blob: inflating it is what the loader
    # would do, and the deflated form is much smaller than the code.
    _o, _p, offset, length = index["unused"]
    blob = body[offset : offset + length]
    assert len(blob) < len(zlib.decompress(blob))


def test_seed_package_wins_over_a_same_named_module(tmp_path: Path) -> None:
    """Issue #2523: inside one import root `attr/` beats `attr.py`, exactly
    like CPython's FileFinder, independent of tree-walk order."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "import attr\nprint(attr.s())\n",
            "attr.py": "def wrong():\n    return 'module'\n",
            "attr/__init__.py": "def s():\n    return 'package'\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=tmp_path
    )
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "package\n"


def test_seed_carries_dynamic_nonidentifier_modules(tmp_path: Path) -> None:
    """Issue #2522: `importlib.import_module` can name a dashed module the
    static import grammar cannot spell, so the payload cannot drop it."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "from importlib import import_module\nprint(import_module('pkg.unicode17-0-0').X)\n",
            "pkg/__init__.py": "",
            "pkg/unicode17-0-0.py": "X = 4\n",
        },
    )
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=tmp_path
    )
    assert want.returncode == 0, want.stderr
    assert want.stdout == "4\n"

    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    relocated = tmp_path / "relocated-bin"
    binary.rename(relocated)
    prog.rename(tmp_path / "hidden-source-tree")
    got = subprocess.run([str(relocated)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


def test_seed_package_init_imports_as_a_child_module(tmp_path: Path) -> None:
    """Issue #2524: `from .__init__ import X` loads the package init file
    again as `<pkg>.__init__`, exactly as CPython does."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "import pkg.mod\n",
            "pkg/__init__.py": "print('init')\nX = 42\n",
            "pkg/mod.py": "from .__init__ import X\nprint('mod', X)\n",
        },
    )
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=tmp_path
    )
    assert want.returncode == 0, want.stderr
    assert want.stdout == "init\ninit\nmod 42\n"

    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    relocated = tmp_path / "relocated-bin"
    binary.rename(relocated)
    prog.rename(tmp_path / "hidden-source-tree")
    got = subprocess.run([str(relocated)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


def test_seed_carries_package_dunder_main_modules(tmp_path: Path) -> None:
    """Issue #2509: `pkg/__main__.py` is importable as `pkg.__main__`; its
    main guard does not fire under that module name."""

    prog = tmp_path / "prog"
    entry_module = (
        "\n".join(
            (
                "def main():",
                "    print('entry')",
                "",
                "",
                "if __name__ == '__main__':",
                "    print('guard fired')",
            )
        )
        + "\n"
    )
    _write(
        prog,
        {
            "__main__.py": "import pkg.__main__ as entry\nentry.main()\n",
            "pkg/__init__.py": "",
            "pkg/__main__.py": entry_module,
        },
    )
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=tmp_path
    )
    assert want.returncode == 0, want.stderr
    assert want.stdout == "entry\n"

    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    relocated = tmp_path / "relocated-bin"
    binary.rename(relocated)
    prog.rename(tmp_path / "hidden-source-tree")
    got = subprocess.run([str(relocated)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


def test_seed_argv0_is_the_invocation_name(tmp_path: Path) -> None:
    """Issue #2512: argparse and multicall dispatch observe the executed
    binary's name, not the compile-time source tree path."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import argparse\nparser = argparse.ArgumentParser()\nparser.parse_args()\nprint(parser.prog)\n"
            ),
        },
    )
    binary = tmp_path / "sa-bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == 0, got.stderr
    assert got.stdout == "sa-bin\n"


def test_seed_preserves_module_semantics(tmp_path: Path) -> None:
    """`__file__`, `__spec__`, `__package__`, `sys.modules` identity and the
    import order are the same as under CPython."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import sys\n"
                "from pathlib import Path\n"
                "import helper\n"
                "print(Path(helper.__file__).name)\n"
                "print(helper.__spec__.name, repr(helper.__package__))\n"
                "print(sys.modules['helper'] is helper)\n"
                "print(helper.v())\n"
            ),
            "helper.py": (
                "import os\n"
                "import keyword\n"
                "print('helper body', __name__)\n"
                "\n"
                "def v():\n"
                "    return os.path.basename(__file__) + str(len(keyword.kwlist))\n"
            ),
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=tmp_path
    )
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


@pytest.mark.xfail(
    reason=("design question: the migration shifted the plane engagement to split seeds; tracked in issue #2214"),
    strict=False,
)
def test_seed_traceback_names_the_compile_time_file(tmp_path: Path) -> None:
    """A traceback out of an island module names the module's own file."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import helper\n"
                "try:\n"
                "    helper.boom()\n"
                "except ZeroDivisionError:\n"
                "    import traceback\n"
                "    print(traceback.format_exc())\n"
            ),
            "helper.py": "import keyword\n\n\ndef boom():\n    return 1 / 0\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == 0, got.stderr
    assert "helper.py" in got.stdout
    assert "ZeroDivisionError" in got.stdout


@pytest.mark.xfail(
    reason=("design question: the migration shifted the plane engagement to split seeds; tracked in issue #2214"),
    strict=False,
)
def test_seed_carries_no_module_source_in_the_binary(tmp_path: Path) -> None:
    """The module source text is not in the emitted LLVM: the bodies are
    marshalled code, so the source does not appear as a string literal."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "import helper\nprint(helper.v())\n",
            "helper.py": "import keyword\n\n\ndef v():\n    return len(keyword.kwlist)\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    blob = binary.read_bytes()
    assert b"keyword.kwlist" not in blob


def test_program_seed_resolves_the_compat_surface(tmp_path: Path) -> None:
    """Issue #2754: a whole-program island can import and use the veneers."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "from __future__ import annotations\n"
                "import sqlite3\n"
                "from dataclasses import dataclass\n"
                "from typing import Annotated\n"
                "from pyscriptc import Field, db_query, dump, parse\n"
                "from pyscriptc._annotations import island\n"
                "@island\n"
                "def marked(x: int) -> int:\n"
                "    return x + 1\n"
                "@dataclass\n"
                "class Item:\n"
                "    x: Annotated[int, Field(alias='X')]\n"
                'item = parse(Item, \'{"X": 2, "extra": true}\')\n'
                "print('parse', item.x, dump(item))\n"
                "conn = sqlite3.connect(':memory:')\n"
                "conn.execute('create table item (X integer)')\n"
                "conn.execute('insert into item values (3)')\n"
                "print('db', db_query(Item, conn, 'select X from item')[0].x)\n"
                "print('marked', marked(1))\n"
            ),
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--force-island",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=120, cwd=prog
    )
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert (got.stdout, got.stderr) == (want.stdout, want.stderr)


def test_stage2_seed_rebinds_erased_compat_imports(tmp_path: Path) -> None:
    """Issue #2754: a per-definition island seed keeps the compile-time veneer binding."""

    source = tmp_path / "main.py"
    source.write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from pyscriptc import parse\n"
        "from pyscriptc._annotations import island\n"
        "@dataclass\n"
        "class Item:\n"
        "    x: int\n"
        "@island\n"
        "def read() -> int:\n"
        "    item = parse(Item, '{\"x\": 4}')\n"
        "    return item.x\n"
        "print('stage2', read())\n",
        encoding="utf-8",
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(source),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    want = subprocess.run([sys.executable, str(source)], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert (got.stdout, got.stderr) == (want.stdout, want.stderr)


def test_stage2_seed_db_helper_delegates_to_the_cpython_facade(tmp_path: Path) -> None:
    """Issue #2754: the synthesized db helper is valid embedded-CPython code.

    The native helper is written against pyscriptc's narrowed sqlite surface;
    the island executes real stdlib sqlite3, so its seed form delegates back
    to the pure-Python veneer instead of copying the native decode loop.
    """

    source = tmp_path / "main.py"
    source.write_text(
        "from dataclasses import dataclass\n"
        "from pyscriptc import db_query\n"
        "@dataclass\n"
        "class Item:\n"
        "    x: int\n"
        "def connect():\n"
        "    import sqlite3\n"
        "    conn = sqlite3.connect(':memory:')\n"
        "    conn.execute('create table item (x integer)')\n"
        "    conn.execute('insert into item values (8)')\n"
        "    return conn\n"
        "def read(conn) -> int:\n"
        "    return db_query(Item, conn, 'select x from item')[0].x\n"
        "def main() -> int:\n"
        "    conn = connect()\n"
        "    print('helper', read(conn))\n"
        "    return 0\n"
        "if __name__ == '__main__':\n"
        "    main()\n",
        encoding="utf-8",
    )
    ir = _compile_ir(tmp_path, source)
    seed = ir["islandSource"]
    assert "from pyscriptc import db_query as __ps_facade_db_query" in seed
    assert "def __ps_db_query_Item(conn, sql, params):" in seed

    # Execute the seed in a child interpreter: its compat finder intentionally
    # shadows `pyscriptc` imports for the rest of the process, and the pytest
    # worker still needs the real compiler package afterwards.
    seed_path = tmp_path / "seed.py"
    runner = tmp_path / "check_seed.py"
    seed_path.write_text(seed, encoding="utf-8")
    runner.write_text(
        "import sqlite3\n"
        "import sys\n"
        "namespace = {'__name__': '__main__'}\n"
        "exec(compile(open(sys.argv[1], encoding='utf-8').read(), '<seed>', 'exec'), namespace)\n"
        "conn = sqlite3.connect(':memory:')\n"
        "conn.execute('create table item (x integer)')\n"
        "conn.execute('insert into item values (9)')\n"
        "helper = namespace['__ps_db_query_Item']\n"
        "print(helper(conn, 'select x from item', [])[0].x)\n",
        encoding="utf-8",
    )
    got = subprocess.run(
        [sys.executable, str(runner), str(seed_path)], capture_output=True, text=True, timeout=30, cwd=tmp_path
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "9\n"
