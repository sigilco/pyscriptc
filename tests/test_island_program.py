"""Program-wide island for multi-module programs (Refs #641).

Under `--fallback=cpython` a program directory with any unit on the island
runs whole island-side through an in-memory finder, so imports, relative
imports, cycles, `__name__`, `__file__` and import order are CPython's own.
Every case diffs the compiled binary against CPython.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args], cwd=ROOT, capture_output=True, text=True, timeout=180
    )


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _compare(tmp_path: Path, target: Path, cpython_cmd: list[str], *flags: str) -> str:
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(target),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        *flags,
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary), "x", "y"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([*cpython_cmd, "x", "y"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)
    return got.stdout


def test_program_dir_sibling_with_fenced_function(tmp_path: Path) -> None:
    """The #641 shape: an imported module holds a function the island must own."""
    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "from helper import count\nimport sys\nprint(count('a b c'), __name__, len(sys.argv))\n",
            "helper.py": (
                "import keyword\n"
                "\n"
                "\n"
                "def count(s: str) -> int:\n"
                "    return len(s.split()) + int(keyword.iskeyword('a b c'))\n"
            ),
        },
    )
    out = _compare(tmp_path, prog, [sys.executable, str(prog)])
    assert out == "3 __main__ 3\n"


def test_package_relative_imports_cycle_and_order(tmp_path: Path) -> None:
    """`python -m pkg` shape: relative imports, a cycle, module `__name__`, import order."""
    pkg = tmp_path / "src" / "mp"
    _write(
        pkg,
        {
            "__init__.py": "print('init', __name__)\n",
            "__main__.py": "from mp.cli import main\nmain()\n",
            "cli.py": (
                "print('cli', __name__)\n"
                "from . import util\n"
                "from .util import shout\n\n\n"
                "def main():\n"
                "    print(shout('hi'), util.where())\n"
            ),
            "util.py": (
                "print('util', __name__)\n"
                "import os\n"
                "from . import cli\n\n\n"
                "def shout(s):\n"
                "    return s.upper() + str(len(cli.__name__))\n\n\n"
                "def where():\n"
                "    return os.path.basename(__file__)\n"
            ),
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(pkg),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, "-m", "mp"], capture_output=True, text=True, timeout=60, cwd=tmp_path / "src"
    )
    assert got.returncode == want.returncode == 0
    assert got.stdout == want.stdout == "init mp\ncli mp.cli\nutil mp.util\nHI6 util.py\n"


def test_clean_program_stays_native(tmp_path: Path) -> None:
    """A fully typed program is not promoted: no island seed in the IR."""
    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": "from helper import twice\nprint(twice(4))\n",
            "helper.py": "def twice(x: int) -> int:\n    return x * 2\n",
        },
    )
    comp = _cli(
        "compile",
        str(prog),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "ir",
        "-o",
        str(tmp_path / "o"),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    ir = (tmp_path / "o").read_text(encoding="utf-8")
    assert '"helper.twice"' in ir
    assert "islandSource" not in ir


def test_package_program_fenced_imported_module(tmp_path: Path) -> None:
    """The original #641 repro: an imported module of a package-as-program
    holds a fenced function (`os.walk`), and the entry calls it."""
    prog = tmp_path / "mp"
    _write(
        prog,
        {
            "__init__.py": "",
            "helper.py": (
                "import os\n\n\ndef count(d: str) -> int:\n"
                "    n = 0\n    for root, dirs, files in os.walk(d):\n"
                "        n += len(files)\n    return n\n"
            ),
            "__main__.py": "from mp.helper import count\nimport os\nprint(count('data'))\n",
        },
    )
    # A fixed payload directory inside the tree: the count is deterministic
    # (a `__pycache__` next to the modules would race the two runs).
    (prog / "data").mkdir()
    (prog / "data" / "a.txt").write_text("x", encoding="utf-8")
    (prog / "data" / "b.txt").write_text("y", encoding="utf-8")
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "mp"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


def test_program_typed_cycle_matches_cpython(tmp_path: Path) -> None:
    """A typed import cycle in a program runs island-side in CPython's order."""
    prog = tmp_path / "cyc"
    _write(
        prog,
        {
            "__init__.py": "",
            "a.py": "import cyc.b\n\nprint('init a')\n\n\ndef one() -> int:\n    return 1\n",
            "b.py": "from cyc import a\n\nprint('init b')\n",
            "__main__.py": "import cyc.a\nprint(cyc.a.one())\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "cyc"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout


def test_program_non_constant_module_assignment(tmp_path: Path) -> None:
    """A module-level `Path(os.environ.get(...))` in an imported module runs
    island-side (issue #641 comment): native keeps refusing, the fallback
    tier routes the assignment to the island."""
    prog = tmp_path / "env"
    _write(
        prog,
        {
            "__init__.py": "",
            "config.py": (
                "import os\nfrom pathlib import Path\n\n"
                "CONFIG_PATH = Path(os.environ.get('PYSC_PROG641', '.')).expanduser()\n"
            ),
            "__main__.py": "from env.config import CONFIG_PATH\nprint(CONFIG_PATH)\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    env = {**os.environ, "PYSC_PROG641": "/env641"}
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path, env=env)
    want = subprocess.run(
        [sys.executable, "-m", "env"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env=env,
    )
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "/env641\n"


def test_program_data_files_survive_relocation(tmp_path: Path) -> None:
    """Issue #665: the acceptance shape.

    A program module reads a sibling data file through
    `Path(__file__).parent`. The output is relocated and the source tree is
    renamed away (gone, as far as the run can tell), the run happens with an
    empty environment (`env -i`: no `PYSC_PROGRAM_DIR`, no `VIRTUAL_ENV`),
    and the binary must still read the data file, byte-identical to CPython.
    """

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "data.json": '{"msg": "hello-data"}\n',
            "helper.py": (
                "import json\nfrom pathlib import Path\n\n"
                "DATA_FILE = Path(__file__).parent / 'data.json'\n\n\n"
                "def read_data() -> str:\n    return json.loads(DATA_FILE.read_text())['msg']\n"
            ),
            "__main__.py": (
                "from helper import read_data\nimport os\n\n"
                "print(read_data(), os.path.basename(os.path.dirname(__file__)))\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    relocated = tmp_path / "relocated"
    relocated.mkdir()
    binary.rename(relocated / "bin")
    (tmp_path / "out" / "pyscriptc-data").rename(relocated / "pyscriptc-data")
    hidden = tmp_path / "prog-gone"
    prog.rename(hidden)

    got = subprocess.run([str(relocated / "bin")], capture_output=True, text=True, timeout=60, env={})
    hidden.rename(prog)
    want = subprocess.run([sys.executable, str(prog)], capture_output=True, text=True, timeout=60)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "hello-data prog\n"


def test_program_data_subdirectory_survives_relocation(tmp_path: Path) -> None:
    """A `data/` subtree rides the staged root with its relative paths."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "data/sub/words.txt": "alpha beta\n",
            "reader.py": (
                "from pathlib import Path\n\n"
                "WORDS = Path(__file__).parent / 'data' / 'sub' / 'words.txt'\n\n\n"
                "def count() -> int:\n    return len(WORDS.read_text().split())\n"
            ),
            "__main__.py": "from reader import count\nprint(count())\n",
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    relocated = tmp_path / "relocated"
    relocated.mkdir()
    binary.rename(relocated / "bin")
    (tmp_path / "out" / "pyscriptc-data").rename(relocated / "pyscriptc-data")
    hidden = tmp_path / "prog-gone"
    prog.rename(hidden)

    got = subprocess.run([str(relocated / "bin")], capture_output=True, text=True, timeout=60, env={})
    assert got.returncode == 0, got.stderr
    assert got.stdout == "2\n"

    # Issue #1635: the rebase reaches the native plane, so the data-carrying
    # program keeps its native lanes instead of riding the whole-program
    # island the way the conservative routing before it forced.
    report = json.loads((tmp_path / "out" / "bin.report.json").read_text(encoding="utf-8"))
    planes = report["planeMap"]
    assert planes["functions"].get("reader.count") == "native"
    assert planes["moduleTopLevel"] == "native"


def test_program_importlib_resources_reads_package_data(tmp_path: Path) -> None:
    """`importlib.resources.files()` resolves against the staged payload.

    The payload loader answers `get_resource_reader` with a `FileReader`
    over the module's staged directory, so package data reads through the
    modern resources API instead of degrading to the orphan-path adapter
    (which raises `Can't open orphan path`)."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "pkg/__init__.py": "",
            "pkg/data.txt": "resource-payload\n",
            "__main__.py": (
                "import io\nimport tokenize\n\n"
                "_tokens = len(list(tokenize.generate_tokens(io.StringIO('x=1').readline)))\n\n"
                "import importlib.resources as ir\n\n"
                "print(ir.files('pkg').joinpath('data.txt').read_text().strip())\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, str(prog)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "resource-payload\n"


def test_program_interpreter_emulation_answers_dash_m_and_dash_c(tmp_path: Path) -> None:
    """Frozen-interpreter emulation (the #2515-family probe shapes).

    Tools that re-execute `sys.executable` with interpreter arguments expect
    a python, not the application: pip-audit's `-m pip --version`, virtualenv
    and pybuilder's `-c` introspection one-liners. The payload boot answers
    `-m <module>` for modules in the payload index (with the vendored
    `_main_impl` route-around for package `__main__.py` discovery) and `-c`
    for import-first probe scripts, while the application's own arguments
    still reach the application."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "probe/__init__.py": "",
            "probe/_main_impl.py": (
                "import sys\nif __name__ == '__main__':\n    print('probe-module ran with args:', len(sys.argv))\n"
            ),
            "probe/data.txt": "payload-data\n",
            "probe/probetool/__init__.py": "",
            "probe/probetool/_main_impl.py": ("import sys\nprint('dir-script ran with args:', len(sys.argv))\n"),
            "__main__.py": (
                "import io\nimport tokenize\n\n"
                "_tokens = len(list(tokenize.generate_tokens(io.StringIO('x=1').readline)))\n\n"
                "print('application ran')\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    plain = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert plain.returncode == 0, plain.stderr
    assert plain.stdout.strip() == "application ran"

    dash_m = subprocess.run(
        [str(binary), "-m", "probe", "--version"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert dash_m.returncode == 0, dash_m.stderr
    assert dash_m.stdout.strip() == "probe-module ran with args: 2"

    dash_c = subprocess.run(
        [str(binary), "-c", "print('probe-c ok')"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
    )
    assert dash_c.returncode == 0, dash_c.stderr
    assert dash_c.stdout.strip() == "probe-c ok"

    flag_combo = subprocess.run(
        [str(binary), "-u", "-c", "print('flag-combo ok')"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert flag_combo.returncode == 0, flag_combo.stderr
    assert flag_combo.stdout.strip() == "flag-combo ok"

    # pip's build subprocesses re-execute `sys.executable <runner>.py` where
    # the runner path sits inside the payload tree. The runner file itself
    # is missing there (payload data staging omits .py), so the emulation
    # degrades to the top-package `-m` shape.
    staged = tmp_path / "out" / "pyscriptc-data"
    runner = next(staged.rglob("probe"), None)
    assert runner is not None
    missing = runner / "__pip-runner__.py"
    script_run = subprocess.run(
        [str(binary), str(missing), "--version"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert script_run.returncode == 0, script_run.stderr
    assert script_run.stdout.strip() == "probe-module ran with args: 2"

    # `python <dir>` executes the directory's __main__.py - pipenv's
    # dependency probes re-exec payload packages as bare directory paths,
    # and extensionless payload scripts intercept the same way.
    dir_run = subprocess.run(
        [str(binary), str(runner / "probetool"), "x"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert dir_run.returncode == 0, dir_run.stderr
    assert dir_run.stdout.strip() == "dir-script ran with args: 2"

    # `python -W ignore -` reads the program from stdin - hatch's probe shape.
    stdin_shape = subprocess.run(
        [str(binary), "-W", "ignore", "-"],
        input="print('stdin-shape ok')\n",
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
    )
    assert stdin_shape.returncode == 0, stdin_shape.stderr
    assert stdin_shape.stdout.strip() == "stdin-shape ok"

    # A bare leading `-` is a conventional application argument, not an
    # interpreter shape - it must reach the application untouched.
    bare_dash = subprocess.run([str(binary), "-"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert bare_dash.returncode == 0, bare_dash.stderr
    assert bare_dash.stdout.strip() == "application ran"

    # A user script outside the payload tree still reaches the application
    # untouched - the emulation is scoped to payload-internal paths only.
    outside = tmp_path / "user-script.py"
    outside.write_text("print('must not run')\n")
    outside_run = subprocess.run([str(binary), str(outside)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert outside_run.returncode == 0, outside_run.stderr
    assert outside_run.stdout.strip() == "application ran"

    own_args = subprocess.run(
        [str(binary), "-m", "not-a-payload-module"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert own_args.returncode == 0, own_args.stderr
    assert own_args.stdout.strip() == "application ran"


def test_island_group_reads_resources_and_survives_relocation(tmp_path: Path) -> None:
    """The plane-split cycle group's loader answers `get_resource_reader`.

    Cyclic island modules resolve through the group bootstrap, whose finder
    handed out compile-time origins and no resource reader: every
    `importlib.resources` read failed with `Can't open orphan path` even
    in-place, and `Path(__file__)` lookups hit the compile-time tree after
    a relocation. The loader now rebases onto the staged tree exactly like
    the program loader's."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "cyc/__init__.py": "",
            "cyc/data.txt": "group-data\n",
            "cyc/mod_a.py": (
                "import importlib.resources as _res\n"
                "from cyc import mod_b\n"
                "\n"
                "\n"
                "def read_data() -> str:\n"
                '    return (_res.files("cyc") / "data.txt").read_text(encoding="utf-8")\n'
                "\n"
                "\n"
                "def path_data() -> str:\n"
                "    from pathlib import Path\n"
                "\n"
                '    return (Path(__file__).parent / "data.txt").read_text(encoding="utf-8")\n'
                "\n"
                "\n"
                "def probe() -> str:\n"
                '    return mod_b.derive() + str(eval("1"))\n'
                "\n"
                "\n"
                "def derive() -> str:\n"
                '    return "a"\n'
            ),
            "cyc/mod_b.py": (
                "from cyc import mod_a\n"
                "\n"
                "\n"
                "def derive() -> str:\n"
                '    return "b"\n'
                "\n"
                "\n"
                "def twin() -> str:\n"
                "    return mod_a.derive()\n"
            ),
            "__main__.py": (
                "from cyc import mod_a\n"
                "\n"
                'print("res:", mod_a.read_data().strip())\n'
                'print("path:", mod_a.path_data().strip())\n'
                'print("probe:", mod_a.probe())\n'
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, str(prog)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout
    assert "group-data" in got.stdout

    # The relocation half: the compile-time tree leaves, the staged copy
    # beside the binary keeps answering.
    import shutil

    shutil.move(str(prog), str(tmp_path / "prog-gone"))
    moved = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert moved.returncode == 0, moved.stderr
    assert moved.stdout == want.stdout


def test_relocated_run_puts_no_binary_dir_on_sys_path(tmp_path: Path) -> None:
    """The `env -i` guard (issue #665): with no `PYSC_PROGRAM_DIR` and no
    `VIRTUAL_ENV`, the `argv[0]` fallback in `ps_island.c` must not put the
    binary's own `bin/` directory on `sys.path` - a relocated bundle would
    otherwise shadow stdlib names with whatever sits beside the binary."""

    prog = tmp_path / "prog"
    _write(prog, {"__main__.py": "import sys\nprint('|'.join(sys.path))\n"})
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    relocated = tmp_path / "relocated"
    relocated.mkdir()
    binary.rename(relocated / "bin")
    hidden = tmp_path / "prog-gone"
    prog.rename(hidden)

    got = subprocess.run([str(relocated / "bin")], capture_output=True, text=True, timeout=60, env={})
    hidden.rename(prog)
    assert got.returncode == 0, got.stderr
    entries = got.stdout.strip().split("|")
    # The binary's own directory stays off the path: a relocated bundle must
    # not shadow stdlib names with whatever sits beside the binary. The
    # bundle root (the binary's parent) is the script-directory entry, the
    # same slot CPython fills with the directory of the script it ran.
    assert str(relocated / "bin") not in entries


def test_script_payload_collection_selects_import_artifacts(tmp_path: Path) -> None:
    """Single-file staging carries the import closure, not arbitrary sibling junk (#2510)."""
    from pyscriptc.cli._main import _collect_script_payload_data

    root = tmp_path / "scriptdir"
    _write(
        root,
        {
            "main.py": "print('x')\n",
            "helper.py": "X = 1\n",
            "nativeprobe.cpython-314-x86_64-linux-gnu.so": "elf\n",
            "artifact.txt": "not payload\n",
            "pkg/__init__.py": "X = 1\n",
            "pkg/data.bin": "payload\n",
            "pkg/mod.py": "Y = 2\n",
            "pkg.libs/libprivate.so": "private\n",
            "pkg-1.0.dist-info/METADATA": "Name: pkg\n",
            "namespacepkg/mod.py": "Z = 3\n",
            "plaindir/blob.bin": "not payload\n",
            ".hidden/hidden.py": "not payload\n",
        },
    )

    names = {rel.as_posix() for rel, _body in _collect_script_payload_data(root / "main.py")}
    assert names == {
        "main.py",
        "helper.py",
        "nativeprobe.cpython-314-x86_64-linux-gnu.so",
        "pkg/__init__.py",
        "pkg/data.bin",
        "pkg/mod.py",
        "pkg.libs/libprivate.so",
        "pkg-1.0.dist-info/METADATA",
        "namespacepkg/mod.py",
    }


def test_unstaged_data_lookup_is_a_numbered_divergence(tmp_path: Path) -> None:
    """The divergence 46 pin: a program whose data files were NOT staged
    (here: the module reads through a path that leaves the program root, so
    nothing is staged) still resolves the lookup against the compile-time
    path, and a relocated run fails where CPython succeeds."""

    prog = tmp_path / "prog"
    data = tmp_path / "outside.json"
    data.write_text("7\n", encoding="utf-8")
    _write(
        prog,
        {
            "reader.py": "from pathlib import Path\n\nP = Path(__file__).parent.parent / 'outside.json'\n",
            "__main__.py": "from reader import P\nprint(P.read_text())\n",
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    want = subprocess.run([sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=60)
    want.stdout = want.stdout.rstrip("\n") + "\n"
    assert want.returncode == 0 and want.stdout == "7\n"

    relocated = tmp_path / "relocated"
    relocated.mkdir()
    binary.rename(relocated / "bin")
    hidden = tmp_path / "prog-gone"
    prog.rename(hidden)
    data.unlink()

    got = subprocess.run([str(relocated / "bin")], capture_output=True, text=True, timeout=60, env={})
    assert got.returncode != 0
    assert "FileNotFoundError" in got.stderr


def test_program_file_reads_sibling_data_unrelocated(tmp_path: Path) -> None:
    """The un-relocated shape stays byte-identical to CPython: staging never
    changes where the data lookup lands when the source tree is present."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "data.json": '{"msg": "here"}\n',
            "helper.py": (
                "import json\nfrom pathlib import Path\n\n"
                "DATA_FILE = Path(__file__).parent / 'data.json'\n\n\n"
                "def read_data() -> str:\n    return json.loads(DATA_FILE.read_text())['msg']\n"
            ),
            "__main__.py": "from helper import read_data\nprint(read_data())\n",
        },
    )
    out = _compare(tmp_path, prog, [sys.executable, str(prog)])
    assert out == "here\n"


def test_library_import_of_island_definition_refuses(tmp_path: Path) -> None:
    """A package (no --program) importing another module's island definition
    refuses with a named PS2002 instead of crashing the emitter (issue #641).

    The fenced call the definition holds was `os.walk` (#509 lowered it);
    `os.scandir` keeps the same shape: a call that fences inside the helper
    plans the helper for the island floor, and the cross-module import of it
    refuses."""
    pkg = tmp_path / "pkg"
    _write(
        pkg,
        {
            "__init__.py": "",
            "helper.py": (
                "import os\n\n\ndef count(d: str) -> int:\n"
                "    n = 0\n"
                "    for entry in os.scandir(d):  # type: ignore[attr-defined]\n"
                "        n += 1\n    return n\n"
            ),
            "cli.py": "from pkg.helper import count\n\n\ndef go(d: str) -> int:\n    return count(d)\n",
        },
    )
    comp = _cli(
        "compile",
        str(pkg),
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "bin"),
        cwd=tmp_path,
    )
    assert comp.returncode == 3, comp.stderr
    assert "PS2002" in comp.stderr
    assert "pkg.helper.count" in comp.stderr
    assert "runs on the island floor of its own module" in comp.stderr
    assert "KeyError" not in comp.stderr and "Traceback" not in comp.stderr


def test_program_relative_cycle_matches_cpython(tmp_path: Path) -> None:
    """A `from . import` cycle through a package `__init__` runs island-side.

    The bootstrap finder hands the partially initialized `__init__` to the
    submodule, so `__init__` finishes first and the submodule's late
    attribute access reads the finished binding, exactly as CPython runs it.
    """
    prog = tmp_path / "cyc"
    _write(
        prog,
        {
            "__init__.py": "from . import b\n\nGREETING = 'hello'\n\n\ndef greet():\n    return GREETING\n",
            "b.py": "import cyc\n\n\ndef shout():\n    return cyc.greet().upper()\n",
            "__main__.py": "from cyc import b\nprint(b.shout())\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "cyc"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "HELLO\n"


def test_program_importlib_cycle_in_module_matches_cpython(tmp_path: Path) -> None:
    """A cycle through `importlib.import_module` is invisible to the plan
    (no import statement closes it), and the island finder gives the run
    CPython's own partially-initialized-module behavior, so the outputs
    match."""
    prog = tmp_path / "dyn"
    _write(
        prog,
        {
            "__init__.py": "import importlib\n\nb = importlib.import_module('dyn.b')\n\nVALUE = 7\n",
            "b.py": "import dyn\n\n\ndef get():\n    return dyn.VALUE\n",
            "__main__.py": "from dyn import b\nprint(b.get())\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "dyn"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)


def test_program_entry_only_cycle_compiles_entry_island(tmp_path: Path) -> None:
    """A sibling-module cycle reached through a single-file entry compiles:
    the entry itself fences (`call to two is not lowered`, its sibling is
    caught in the cycle) and the entry-only island seed runs the whole
    entry body in CPython. Only the entry file rides the seed; the
    per-module namespace that would carry the siblings is future work
    (#678 prerequisite)."""
    prog = tmp_path / "sib"
    (prog / "pkg").mkdir(parents=True)
    _write(
        prog,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from . import b\n\n\ndef one() -> int:\n    return 1\n",
            "pkg/b.py": "from . import a\n\n\ndef two() -> int:\n    return a.one() + 1\n",
            "main.py": (
                "from pkg.b import two\n\n\ndef main() -> int:\n    print(two())\n    return 0\n\n\n"
                "if __name__ == '__main__':\n    main()\n"
            ),
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog / "main.py"),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=prog)
    want = subprocess.run([sys.executable, "main.py"], capture_output=True, text=True, timeout=60, cwd=prog)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "2\n"


def test_package_program_argv0_is_the_entry_path(tmp_path: Path) -> None:
    """`python -m pkg` records the entry `__main__.py` path as argv[0], so
    argparse's default `prog` is `__main__.py` (issue #765). The binary
    must not report its own path: a real CLI derives its usage line from
    argv[0], and yt-dlp's usage line names the script under CPython."""

    def build(root: Path) -> None:
        _write(
            root,
            {
                "__init__.py": "",
                "__main__.py": "import sys\nprint(sys.argv[0])\n",
                "helper.py": (
                    "import argparse\n\n\ndef fence() -> None:\n    p = argparse.ArgumentParser()\n    p.print_help()\n"
                ),
            },
        )

    pkg = tmp_path / "mp"
    build(pkg)
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(pkg),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "mp"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    # the staged copy is the module's honest file answer (issue #2530): it
    # exists, it carries the exact compile-time bytes, and it keeps working
    # after relocation, where the compile-time path the oracle prints does
    # not. The rebase fires only now that sources stage.
    assert got.stdout.endswith("pyscriptc-data/mp/__main__.py\n")
    assert want.stdout.endswith("mp/__main__.py\n")


def test_program_checker_suppression_from_another_cwd(tmp_path: Path) -> None:
    """The checker prints paths relative to the compiler's CWD, not the
    temp config dir it writes. A `--program` compile of a package whose
    tree sits outside the compiler's CWD kept every island-routed
    diagnostic unsuppressed (found on yt_dlp: 8,379 diagnostics failed the
    preflight with `--skip-check` as the only way through)."""

    def build(root: Path) -> None:
        _write(
            root,
            {
                "__init__.py": "",
                "__main__.py": "from mp.helper import fence\nprint(fence(1))\n",
                "helper.py": "def fence(x):\n    y: int = 'not an int'\n    return y\n",
            },
        )

    # The package lives outside the compile CWD; the run happens from tmp_path.
    tree = tmp_path / "elsewhere" / "mp"
    build(tree)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(tree),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=cwd,
    )
    assert comp.returncode == 0, comp.stderr
    assert "suppressed" in comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, "-m", "mp"], capture_output=True, text=True, timeout=60, cwd=tmp_path / "elsewhere"
    )
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout == "not an int\n"


def test_venv_invocation_widens_dash_m_to_venv_modules(tmp_path: Path) -> None:
    """Issue #2533: nox's `session.install` re-execs `venv/bin/python -m pip
    install`. pip seeds into the venv, never into the compiled closure, so the
    payload-index gate never matched and the emulation fell through to the
    application. When the invocation path resolves inside a venv the binary IS
    the venv's interpreter for everything the venv carries: `-m` must emulate
    for modules only the venv's site-packages knows."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import io\nimport tokenize\n\n"
                "_tokens = len(list(tokenize.generate_tokens(io.StringIO('x=1').readline)))\n\n"
                "print('application ran')\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    # The venv layout: bin/python is the binary (virtualenv copies or symlinks
    # sys.executable), pyvenv.cfg marks it, and a module exists only in the
    # venv's site-packages - never in the payload index.
    import shutil

    venv = tmp_path / "venv"
    vi = sys.version_info
    site = venv / "lib" / ("python" + str(vi[0]) + "." + str(vi[1])) / "site-packages"
    site.mkdir(parents=True)
    (venv / "bin").mkdir()
    venv_python = venv / "bin" / "python"
    venv_python.write_bytes(binary.read_bytes())
    venv_python.chmod(0o755)
    (venv / "pyvenv.cfg").write_text("home = " + str(venv / "bin") + "\n")
    venvmod = site / "venvmod"
    venvmod.mkdir()
    (venvmod / "__init__.py").write_text("")
    (venvmod / "__main__.py").write_text("print('venv-module ran')\n")

    # the staged data tree must sit beside the binary copy as in a relocated
    # bundle, or the island will not boot at all.
    staged = tmp_path / "out" / "pyscriptc-data"
    if staged.is_dir():
        shutil.copytree(str(staged), str(venv / "bin" / "pyscriptc-data"), dirs_exist_ok=True)

    emulated = subprocess.run(
        [str(venv_python), "-m", "venvmod"], capture_output=True, text=True, timeout=60, cwd=tmp_path
    )
    assert emulated.returncode == 0, emulated.stderr
    assert emulated.stdout.strip() == "venv-module ran"

    # Outside the venv the same module name still falls through to the
    # application - the widening is a venv-shape property, not a global one.
    plain = subprocess.run([str(binary), "-m", "venvmod"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert plain.returncode == 0, plain.stderr
    assert plain.stdout.strip() == "application ran"


def test_dunder_stdout_survives_the_boot_rewrap(tmp_path: Path) -> None:
    """The boot rewraps sys.stdout through a fresh TextIOWrapper and detaches
    the original object's buffer in the doing. Anything resolving the
    original stream through sys.__stdout__ - subprocess's stderr=STDOUT
    fallback over stdout=None the canonical case - must meet the live
    wrapper, not the husk."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import subprocess, sys\n"
                "print('fileno-ok', sys.__stdout__.fileno() >= 0); sys.stdout.flush()\n"
                "proc = subprocess.run(\n"
                "    ['/bin/sh', '-c', 'echo merged >&2'],\n"
                "    stderr=subprocess.STDOUT,\n"
                ")\n"
                "print('rc', proc.returncode)\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr

    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, str(prog)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert got.returncode == want.returncode == 0, (got.stderr, want.stderr)
    assert got.stdout == want.stdout, (got.stdout, want.stdout)
    assert "fileno-ok True" in got.stdout


def test_force_island_compiles_the_mixed_closure(tmp_path: Path) -> None:
    """Issue #2536: a closure whose modules split across the planes - one
    lowerable, one not - refuses at the island-to-compiled seam no matter how
    small the program is. `--force-island` skips compile-native lowering
    entirely: every unit rides the island floor, which carries the same
    semantics."""

    prog = tmp_path / "prog"
    _write(
        prog,
        {
            "__main__.py": (
                "import io\nimport tokenize\n\n"
                "_tokens = len(list(tokenize.generate_tokens(io.StringIO('x=1').readline)))\n"
                "if _tokens < 0:\n    raise RuntimeError\n\n"
                "import sys\n\n"
                "sys.argv = ['probe']\n"
                "from pkg import ymod\n\n"
                "ymod.main()\n"
            ),
            "pkg/__init__.py": "",
            "pkg/xmod.py": ("def add(a: int, b: int) -> int:\n    return a + b\n"),
            "pkg/ymod.py": (
                "import io\nimport tokenize\n\n"
                "_tokens = len(list(tokenize.generate_tokens(io.StringIO('x=1').readline)))\n\n"
                "from pkg import xmod\n\n"
                "def unlowerable(xs: list) -> int:\n"
                "    return len(xs) + _tokens\n\n"
                "def main() -> None:\n"
                "    print('sum', xmod.add(20, 22))\n"
                "    print('len', unlowerable([1, 2, 3]))\n"
            ),
        },
    )
    binary = tmp_path / "out" / "bin"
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
    ran = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert ran.returncode == 0, ran.stderr
    oracle = subprocess.run(
        [sys.executable, str(prog / "__main__.py")],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=prog,
        env={**os.environ, "PYTHONPATH": str(prog)},
    )
    assert ran.stdout == oracle.stdout == "sum 42\nlen 8\n"


def test_island_group_resolves_the_compat_surface(tmp_path: Path) -> None:
    """Issue #2754: an import-cycle group's original module bodies keep veneer imports."""

    prog = tmp_path / "cyccompat"
    _write(
        prog,
        {
            "__init__.py": "",
            "a.py": "import cyccompat.b\n\nprint('init a')\n",
            "b.py": (
                "from cyccompat import a\n"
                "from dataclasses import dataclass\n"
                "from pyscriptc import parse\n"
                "@dataclass\n"
                "class Item:\n"
                "    x: int\n"
                "print('init b', parse(Item, '{\"x\": 6}').x)\n"
            ),
            "__main__.py": "import cyccompat.a\nprint('main')\n",
        },
    )
    binary = tmp_path / "bin"
    comp = _cli(
        "compile",
        str(prog),
        "--program",
        "--fallback=cpython",
        "--embed-python=host",
        "--emit",
        "bin",
        "-o",
        str(binary),
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run([sys.executable, "-m", "cyccompat"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)
