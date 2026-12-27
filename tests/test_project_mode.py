"""Project mode: one binary per `[project.scripts]` entry point.

The oracle is CPython itself: importing the entry module and calling the
attribute, then exiting with its return value, must produce the same stdout
and exit code as the built binary.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_deps_compile import PURE_WHEEL, _pylock, _wheel_entry, sha
from tests.test_gates import run_cli

from pyscriptc import cli, deps
from pyscriptc.config import ConfigError, entry_points, project_roots
from pyscriptc.project import _retarget_entry, lower_script
from pyscriptc.tirserde import node_to_dict

_IR_KEYS = frozenset({"kind", "functions", "classes", "body", "span"})
_SRC = Path(__file__).resolve().parents[1] / "src" / "pyscriptc"


def write_project(tmp_path: Path, name: str, files: dict[str, str], pyproject: str) -> Path:
    root = tmp_path / name
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root


def oracle_run(root: Path, module: str, attr: str) -> subprocess.CompletedProcess[str]:
    code = f"import sys\nimport {module}\nsys.exit({module}.{attr}())\n"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=root / "src",
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(root / "src")},
        capture_output=True,
        text=True,
    )


def build_script(root: Path, name: str, tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    return run_cli("build", str(root), "--script", script, "--skip-check", "--out-dir", str(tmp_path / "build"))


def assert_matches_cpython(
    root: Path, tmp_path: Path, script: str, module: str, attr: str, argv: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    got = build_script(root, script, tmp_path, script)
    assert got.returncode == 0, got.stderr
    binary = Path(got.stdout.strip().splitlines()[-1])
    expected = oracle_run(root, module, attr)
    actual = subprocess.run([str(binary), *(argv or [])], capture_output=True, text=True)
    assert actual.stdout == expected.stdout, f"stderr: {actual.stderr}\nexpected: {expected.stdout}"
    assert actual.returncode == expected.returncode
    return actual


SIMPLE_PYPROJECT = '[project]\nname = "mylib"\nversion = "0.1.0"\n\n[project.scripts]\nhello = "mylib.hello:main"\n'


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_script_build_matches_cpython(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "NAME = 'mylib'\n",
            "src/mylib/hello.py": "from . import NAME\n\nprint('hello module')\n\n\n"
            "def main() -> int:\n    print('hello from', NAME)\n    return 0\n",
        },
        SIMPLE_PYPROJECT,
    )
    assert_matches_cpython(root, tmp_path, "hello", "mylib.hello", "main")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_a_whole_program_island_tree_invokes_the_console_script_attribute(tmp_path: Path) -> None:
    # The whole-program island bootstrap used to exec the entry module's
    # body and stop: the console script's attribute was never called, so a
    # fenced tree's binary exited 0 with no output. The bootstrap now runs
    # the console-script contract: import the entry module, call the
    # attribute, exit with its return value.
    root = write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "",
            "src/mylib/data.py": 'import json\n\nVALUE = json.loads("6")\n\n\ndef dyn() -> int:\n    return VALUE\n',
            "src/mylib/hello.py": "from .data import dyn\n\n\n"
            "def main() -> int:\n    print('value is', dyn())\n    return 0\n",
        },
        SIMPLE_PYPROJECT,
    )
    got = run_cli(
        "build",
        str(root),
        "--script",
        "hello",
        "--skip-check",
        "--no-strict",
        "--allow-host-libpython",
        "--out-dir",
        str(tmp_path / "build"),
    )
    assert got.returncode == 0, got.stderr
    binary = Path(got.stdout.strip().splitlines()[-1])
    actual = subprocess.run([str(binary)], capture_output=True, text=True)
    expected = oracle_run(root, "mylib.hello", "main")
    assert actual.stdout == expected.stdout, f"stderr: {actual.stderr}"
    assert actual.returncode == expected.returncode


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_flat_force_island_console_script_invokes_the_attribute(tmp_path: Path) -> None:
    """Issue #2554: `main:main` is not namespaced as `<project>.main`, and the
    force-island flag reaches the console-script pipeline."""
    root = write_project(
        tmp_path,
        "declflat",
        {
            "main.py": "print('module body ran')\n\n\ndef main() -> None:\n    print('entry ran')\n",
        },
        '[project]\nname = "declflat"\nversion = "0.1.0"\n\n[project.scripts]\ndeclflat = "main:main"\n',
    )
    got = run_cli(
        "build",
        str(root),
        "--script",
        "declflat",
        "--force-island",
        "--skip-check",
        "--no-strict",
        "--allow-host-libpython",
        "--out-dir",
        str(tmp_path / "build"),
    )
    assert got.returncode == 0, got.stderr
    binary = Path(got.stdout.strip().splitlines()[-1])
    actual = subprocess.run([str(binary)], capture_output=True, text=True)
    assert actual.returncode == 0
    assert actual.stdout == "module body ran\nentry ran\n"
    assert actual.stderr == ""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_exit_code_is_the_attribute_return_value(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "",
            "src/mylib/hello.py": "def main() -> int:\n    return 7\n",
        },
        SIMPLE_PYPROJECT,
    )
    assert_matches_cpython(root, tmp_path, "hello", "mylib.hello", "main")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_two_scripts_build_independently(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "NAME = 'mylib'\n",
            "src/mylib/hello.py": "from . import NAME\n\n\n"
            "def main() -> int:\n    print('hello', NAME)\n    return 7\n",
            "src/mylib/bye.py": "from .hello import main\n\n\ndef run() -> int:\n    main()\n    return 0\n",
        },
        '[project]\nname = "mylib"\nversion = "0.1.0"\n\n[project.scripts]\n'
        'hello = "mylib.hello:main"\nbye = "mylib.bye:run"\n',
    )
    assert_matches_cpython(root, tmp_path, "hello", "mylib.hello", "main")
    assert_matches_cpython(root, tmp_path, "bye", "mylib.bye", "run")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_package_module_entry(tmp_path: Path) -> None:
    # `app = "app:main"`: the package's own __init__ is the entry module.
    root = write_project(
        tmp_path,
        "app",
        {
            "src/app/__init__.py": "VERSION = '0.1'\n\n\ndef main() -> int:\n    print('app', VERSION)\n    return 0\n",
        },
        '[project]\nname = "app"\nversion = "0.1.0"\n\n[project.scripts]\napp = "app:main"\n',
    )
    assert_matches_cpython(root, tmp_path, "app", "app", "main")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_sys_argv_reaches_the_binary(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "tool",
        {
            "src/tool/__init__.py": "",
            "src/tool/cli.py": "import sys\n\n\ndef main() -> int:\n    print('tool', len(sys.argv))\n    return 0\n",
        },
        '[project]\nname = "tool"\nversion = "0.1.0"\n\n[project.scripts]\ntool = "tool.cli:main"\n',
    )
    got = build_script(root, "tool", tmp_path, "tool")
    assert got.returncode == 0, got.stderr
    binary = Path(got.stdout.strip().splitlines()[-1])
    actual = subprocess.run([str(binary), "a", "b"], capture_output=True, text=True)
    assert actual.stdout == "tool 3\n"


def test_a_fenced_tree_refuses_with_the_fence(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "",
            "src/mylib/hello.py": "from typing import TypeVar\n\n\ndef main(x: TypeVar) -> int:\n    return 1\n",
        },
        SIMPLE_PYPROJECT,
    )
    got = run_cli("build", str(root), "--skip-check")
    assert got.returncode == 3, got.stderr
    assert "PS1104" in got.stderr


def test_a_missing_module_names_the_script_and_roots(tmp_path: Path) -> None:
    root = write_project(tmp_path, "mylib", {"src/mylib/__init__.py": ""}, SIMPLE_PYPROJECT)
    got = run_cli("build", str(root))
    assert got.returncode != 0
    assert "mylib.hello not found under the project roots src" in got.stderr


def test_an_unknown_script_name_is_rejected(tmp_path: Path) -> None:
    root = write_project(tmp_path, "mylib", {"src/mylib/__init__.py": ""}, SIMPLE_PYPROJECT)
    got = run_cli("build", str(root), "--script", "nope")
    assert got.returncode == 2
    assert "no console script 'nope'" in got.stderr
    assert "known: hello" in got.stderr


def test_a_project_without_scripts_says_so(tmp_path: Path) -> None:
    root = write_project(tmp_path, "mylib", {"src/mylib/__init__.py": ""}, '[project]\nname = "mylib"\n')
    got = run_cli("build", str(root))
    assert got.returncode == 1
    assert "no [project.scripts] table" in got.stderr


def test_build_outside_a_project_refuses(tmp_path: Path) -> None:
    # the consolidated polymorphism (#2280): an empty directory is neither a
    # project nor a package, so the compile pipeline's verdict answers
    got = run_cli("build", str(tmp_path))
    assert got.returncode != 0
    assert "no Python files" in got.stderr


def test_entry_points_read_and_validate(tmp_path: Path) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text(
        "[project]\nname = 'x'\n\n[project.scripts]\nhello = 'mylib.hello:main'\nflat = 'cli:run'\n"
        "cao-server = 'cao.cli:main'\n"
    )
    assert entry_points(path) == {"hello": "mylib.hello:main", "flat": "cli:run", "cao-server": "cao.cli:main"}
    path.write_text("[project]\nname = 'x'\n")
    assert entry_points(path) == {}
    path.write_text("[project]\nname = 'x'\n\n[project.scripts]\nbad = 'nocolon'\n")
    with pytest.raises(ConfigError, match="module:attribute"):
        entry_points(path)
    path.write_text("[project]\nname = 'x'\n\n[project.scripts]\nbad = 'no-dash:main'\n")
    with pytest.raises(ConfigError, match="module path"):
        entry_points(path)
    path.write_text("[project]\nname = 'x'\n\n[project.scripts]\nbad = 'm:not an attr'\n")
    with pytest.raises(ConfigError, match="attribute name"):
        entry_points(path)


def test_hyphenated_script_name_builds_verbatim(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "cao",
        {
            "src/cao/__init__.py": "",
            "src/cao/cli.py": "def main() -> int:\n    print('cao')\n    return 0\n",
        },
        '[project]\nname = "cao"\nversion = "0.1.0"\n\n[project.scripts]\ncao-server = "cao.cli:main"\n',
    )
    got = run_cli("build", str(root), "--script", "cao-server", "--skip-check", "--out-dir", str(tmp_path / "build"))
    assert got.returncode == 0, got.stderr
    binary = Path(got.stdout.strip().splitlines()[-1])
    assert binary.name == "cao-server"
    assert binary.exists()
    actual = subprocess.run([str(binary)], capture_output=True, text=True)
    assert actual.returncode == 0
    assert actual.stdout == "cao\n"


def test_project_roots_default_and_override(tmp_path: Path) -> None:
    path = tmp_path / "pyproject.toml"
    (tmp_path / "src").mkdir()
    path.write_text("[project]\nname = 'x'\n")
    assert project_roots(path) == ("src",)
    path.write_text("[project]\nname = 'x'\n\n[tool.pyscriptc]\nsrc = 'lib'\n")
    assert project_roots(path) == (".",)
    (tmp_path / "lib").mkdir()
    assert project_roots(path) == ("lib",)
    path.write_text("[project]\nname = 'x'\n\n[tool.pyscriptc]\nsrc = ['a', 'b']\n")
    (tmp_path / "b").mkdir()
    assert project_roots(path) == ("b",)


def test_config_reports_the_scripts(tmp_path: Path) -> None:
    root = write_project(
        tmp_path,
        "mylib",
        {"src/mylib/__init__.py": "", "src/mylib/hello.py": ""},
        '[project]\nname = "mylib"\n\n[project.scripts]\nhello = "mylib.hello:main"\n',
    )
    got = run_cli("config", str(root), "--json")
    assert got.returncode == 0, got.stderr
    assert '"hello": "mylib.hello:main"' in got.stdout
    got = run_cli("config", str(root))
    assert "hello: mylib.hello:main" in got.stdout


def _named_ir_reads(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value in _IR_KEYS:
            count += 1
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value in _IR_KEYS
        ):
            count += 1
    return count


def test_project_has_no_raw_dict_ir_reads() -> None:
    assert _named_ir_reads(_SRC / "project.py") == 0


def test_retarget_entry_builds_the_console_script_wrapper() -> None:
    """The synthesized main is the same dict IR the raw literals used to spell."""

    module = {
        "sourceFile": "src/mylib/hello.py",
        "entry": "mylib.hello.__entry__",
        "functions": [
            {
                "name": "mylib.hello.__entry__",
                "params": [],
                "returnType": {"kind": "none"},
                "locals": [],
                "body": [],
            },
            {
                "name": "mylib.hello.main",
                "params": [],
                "returnType": {"kind": "int"},
                "locals": [],
                "body": [],
            },
        ],
    }
    _retarget_entry(module, "mylib.hello", "main")
    assert module["entry"] == "main"
    wrapper = next(fn for fn in module["functions"] if fn["name"] == "main")
    assert wrapper["returnType"] == {"kind": "none"}
    assert wrapper["params"] == []
    assert wrapper["locals"] == []
    span = {"file": "src/mylib/hello.py", "line": 1, "col": 1, "endLine": 1, "endCol": 1}
    assert node_to_dict(wrapper["body"]) == [
        {
            "kind": "expr",
            "expr": {
                "kind": "call",
                "callee": {"kind": "function", "name": "mylib.hello.__entry__"},
                "args": [],
                "type": {"kind": "none"},
                "span": span,
            },
            "span": span,
        },
        {
            "kind": "expr",
            "expr": {
                "kind": "call",
                "callee": {"kind": "module", "module": "sys", "name": "exit"},
                "args": [
                    {
                        "kind": "call",
                        "callee": {"kind": "function", "name": "mylib.hello.main"},
                        "args": [],
                        "type": {"kind": "int"},
                        "span": span,
                    }
                ],
                "type": {"kind": "none"},
                "span": span,
                "symbol": "exit",
            },
            "span": span,
        },
    ]


def test_retarget_entry_leaves_a_missing_attribute_alone() -> None:
    module = {"sourceFile": "a.py", "entry": "main", "functions": [{"name": "other", "returnType": {"kind": "int"}}]}
    _retarget_entry(module, "mylib.hello", "main")
    assert module["entry"] == "main"
    assert [fn["name"] for fn in module["functions"]] == ["other"]


# ------------------------------------------------------------ issue #1467
# The console-script build goes through the main compile pipeline: the
# pyproject's dependency context feeds the compile of each script, the
# report carries script provenance, and the embed/bundle flags of a direct
# compile exist on `build` too.

needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="needs clang")

DEPS_PYPROJECT = (
    '[project]\nname = "mylib"\nversion = "0.1.0"\ndependencies = ["tinydep"]\n\n'
    '[project.scripts]\nhello = "mylib.hello:main"\n'
)

DEP_HELLO = (
    "import tinydep\n\n\ndef main() -> int:\n"
    "    print(tinydep.greet('project'))\n    print(tinydep.VERSION)\n    return 0\n"
)


@pytest.fixture
def fake_deps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """uv and the wheel fetch faked: `tinydep` resolves to the pure wheel."""
    lock = _pylock([_wheel_entry("tinydep", "1.0", "tinydep-1.0-py3-none-any.whl", sha(PURE_WHEEL))])
    blobs = {"tinydep-1.0-py3-none-any.whl": PURE_WHEEL}

    def run_uv(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["pip", "compile"]:
            Path(argv[argv.index("-o") + 1]).write_text(lock, encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "export":
            return subprocess.CompletedProcess(argv, 0, lock, "")
        raise AssertionError(argv)

    def urlopen(url: str) -> bytes:
        return blobs[url.rsplit("/", 1)[-1]]

    monkeypatch.setattr(deps, "_run_uv", run_uv)
    monkeypatch.setattr(deps, "_urlopen", urlopen)
    monkeypatch.setenv("PYSC_UV", "uv")
    monkeypatch.setenv("PYSC_NO_TELEMETRY", "1")
    monkeypatch.setenv("PYSC_CACHE_DIR", str(tmp_path / "cache"))


def dep_project(tmp_path: Path) -> Path:
    return write_project(
        tmp_path,
        "mylib",
        {
            "src/mylib/__init__.py": "",
            "src/mylib/hello.py": DEP_HELLO,
        },
        DEPS_PYPROJECT,
    )


def test_lower_script_takes_the_dependency_roots(tmp_path: Path) -> None:
    """The lowering seam: dep roots reach `lower_directory` through `lower_script`."""
    wheel = tmp_path / "dep" / "tinydep"
    wheel.mkdir(parents=True)
    (wheel / "__init__.py").write_text("from .core import greet\n\nVERSION = '1.0'\n", encoding="utf-8")
    (wheel / "core.py").write_text("def greet(name: str) -> str:\n    return 'hi ' + name\n", encoding="utf-8")
    root = write_project(
        tmp_path,
        "mylib",
        {"src/mylib/__init__.py": "", "src/mylib/hello.py": DEP_HELLO},
        SIMPLE_PYPROJECT,
    )
    module_ir, _text = lower_script(root / "pyproject.toml", "hello", dep_roots=[wheel.parent])
    assert module_ir["fences"] == []
    names = {fn["name"] for fn in module_ir["functions"]}
    assert "tinydep.core.greet" in names


def test_the_script_tree_root_activates_dependency_resolution(fake_deps: None, tmp_path: Path) -> None:
    """The pyproject is the dependency context: `[project].dependencies` resolves."""
    from pyscriptc import project

    root = dep_project(tmp_path)
    tree = project.tree_root(root / "pyproject.toml", "mylib.hello")
    assert tree == root / "src" / "mylib"
    report = deps.compile_report(tree)
    assert report is not None
    assert [p["name"] for p in report["packages"]] == ["tinydep"]
    assert len(report["sourceRoots"]) == 1


@needs_clang
@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_a_script_with_a_declared_dependency_runs_without_the_dev_env(fake_deps: None, tmp_path: Path) -> None:
    """[project.scripts] + [project].dependencies: the binary carries the dep."""
    root = dep_project(tmp_path)
    got = cli.main(["build", str(root), "--skip-check", "--out-dir", str(tmp_path / "build")])
    assert got == 0
    binary = tmp_path / "build" / "hello"
    assert binary.is_file()
    # The artifact runs with no developer environment: no PYTHONPATH at all.
    ran = subprocess.run(
        [str(binary)],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)},
    )
    # The oracle: CPython with the project source and the unpacked wheel.
    report = deps.run_deps(root)
    pure_root = next(Path(p["source_root"]) for p in report["packages"] if p["lane"] == "pure")
    expected = subprocess.run(
        [sys.executable, "-c", "import sys\nimport mylib.hello\nsys.exit(mylib.hello.main())\n"],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": f"{root / 'src'}:{pure_root}"},
    )
    assert ran.stdout == expected.stdout
    assert ran.returncode == expected.returncode
    # The report a direct compile emits, plus the script provenance.
    data = json.loads((tmp_path / "build" / "hello.report.json").read_text(encoding="utf-8"))
    assert data["script"] == {
        "name": "hello",
        "entry": "mylib.hello:main",
        "project": str(root / "pyproject.toml"),
    }


def test_build_takes_the_embed_and_bundle_flags() -> None:
    """The dependency-resolution seam under `env -i` (#1462 pending): the flags parse."""
    args = cli.build_parser().parse_args(
        [
            "build",
            ".",
            "--embed-python",
            "bundle",
            "--embed-stdlib",
            "minimal",
            "--bundle-exclude",
            "fastdep",
            "--no-host-deps",
            "--island",
            "--onefile",
            "--strip-runtime",
            "--allow-host-libpython",
        ]
    )
    assert args.embed_python == "bundle"
    assert args.embed_stdlib == "minimal"
    assert args.bundle_exclude == ["fastdep"]
    assert args.no_host_deps
    assert args.island
    assert args.onefile
    assert args.strip_runtime
    assert args.allow_host_libpython
