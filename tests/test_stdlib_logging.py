"""logging: the script subset of the logger family.

`logging.getLogger(name)` returns a `Logger` whose record methods print to
stderr, and the module-level `debug`/`info`/`warning`/`error`/`critical`
stay on the root logger through the embedded-CPython island. With no
handler configured, CPython's last-resort stderr handler prints the bare
message; debug and info stay silent at the default WARNING level.

Each probe diffs stderr against the CPython oracle, and the fence cases
keep the rest of the module closed.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli, write_case

ROOT = Path(__file__).resolve().parents[1]


def _run_both(tmp_path: Path, name: str, body: list[str], extra: list[str] | None = None) -> tuple[str, str]:
    """Compile to a binary, run it and the CPython oracle, diff stderr."""
    path = write_case(tmp_path, name, "\n".join([*body, ""]))
    binary = tmp_path / path.stem
    got = run_cli("compile", str(path), *(extra or []), "--emit", "bin", "-o", str(binary))
    assert got.returncode == 0, got.stderr
    native = subprocess.run([str(binary)], capture_output=True, text=True)
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True, text=True)
    return native.stderr, oracle.stderr


def test_logger_records_match_cpython(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logger.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    log: logging.Logger = logging.getLogger('app.main')",
            "    log.debug('dbg')",
            "    log.info('inf')",
            "    log.warning('careful')",
            "    log.error('bad')",
            "    log.critical('worse')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert native.splitlines() == ["careful", "bad", "worse"]


def test_logger_name_is_carried(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logname.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    log: logging.Logger = logging.getLogger('worker')",
            "    log.warning('starting')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle


def test_module_level_logger_global_matches_cpython(tmp_path: Path) -> None:
    for assignment in (
        "logger = logging.getLogger(__name__)",
        "logger: logging.Logger = logging.getLogger(__name__)",
    ):
        native, oracle = _run_both(
            tmp_path,
            "logglobal.py",
            [
                "import logging",
                assignment,
                "",
                "",
                "def run() -> int:",
                "    logger.warning('module warning')",
                "    logger.error('module error')",
                "    return 0",
                "",
                'if __name__ == "__main__":',
                "    run()",
            ],
        )
        assert native == oracle
        assert native.splitlines() == ["module warning", "module error"]


def test_module_level_logger_probe_matches_cpython(tmp_path: Path) -> None:
    probe = ROOT / "probes" / "differential" / "logging_module_global.py"
    binary = tmp_path / "logging-module-global"
    built = run_cli("compile", str(probe), "--emit", "bin", "-o", str(binary), "--run")
    oracle = subprocess.run([sys.executable, str(probe)], cwd=ROOT, capture_output=True, text=True)
    assert oracle.returncode == built.returncode == 0, built.stderr
    assert oracle.stdout == built.stdout
    assert oracle.stderr == built.stderr


def test_module_level_logging_island(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logmod.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.error('mod err')",
            "    logging.info('mod info')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
        # The module-level call runs the island runtime, so the binary links
        # the host's libpython; the audit accepts it here on purpose.
        extra=["--allow-host-libpython"],
    )
    assert native == oracle
    assert native.splitlines() == ["ERROR:root:mod err"]


def test_logger_lowering_without_fences() -> None:
    from pyscriptc.lower import lower_source

    mod = lower_source(
        """import logging


def probe() -> int:
    log: logging.Logger = logging.getLogger('x')
    log.warning('w')
    log.error('e')
    log.exception('x')
    return 0
"""
    )
    assert mod["fences"] == []


def test_basic_config_level_and_format_match_cpython(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logcfg.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.basicConfig(level=logging.DEBUG, format='%(levelname)s %(name)s: %(message)s')",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.debug('dbg')",
            "    log.info('inf')",
            "    log.warning('careful')",
            "    log.error('bad')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert native.splitlines() == [
        "DEBUG app: dbg",
        "INFO app: inf",
        "WARNING app: careful",
        "ERROR app: bad",
    ]


def test_basic_config_level_only_uses_basic_format(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logcfglevel.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.basicConfig(level=logging.ERROR)",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.warning('quiet')",
            "    log.error('loud')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert native.splitlines() == ["ERROR:app:loud"]


def test_basic_config_percent_escape_matches_cpython(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logpctpct.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.basicConfig(format='100%% %(levelname)s %(message)s')",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.error('pct')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert native.splitlines() == ["100% ERROR pct"]


def test_basic_config_second_call_is_a_noop(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logcfgtwice.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.basicConfig(level=logging.ERROR)",
            "    logging.basicConfig(level=logging.DEBUG)",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.info('still quiet')",
            "    log.error('still loud')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert native.splitlines() == ["ERROR:app:still loud"]


def test_basic_config_reaches_the_module_level_island(tmp_path: Path) -> None:
    native, oracle = _run_both(
        tmp_path,
        "logcfgmod.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')",
            "    logging.info('module-info')",
            "    logging.warning('module-warn')",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.info('logger-info')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
        extra=["--allow-host-libpython"],
    )
    assert native == oracle
    assert native.splitlines() == ["INFO module-info", "WARNING module-warn", "INFO logger-info"]


def test_module_level_call_implies_configuration(tmp_path: Path) -> None:
    # CPython's module-level convenience call runs an implicit basicConfig:
    # the root logger gains a BASIC_FORMAT handler, so the native logger that
    # records afterwards prints through the same format in both worlds.
    native, oracle = _run_both(
        tmp_path,
        "logimplicit.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    logging.error('mod-first')",
            "    log: logging.Logger = logging.getLogger('app')",
            "    log.error('native-second')",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
        extra=["--allow-host-libpython"],
    )
    assert native == oracle
    assert native.splitlines() == ["ERROR:root:mod-first", "ERROR:app:native-second"]


def test_basic_config_fences(tmp_path: Path) -> None:
    cases = [
        ("cfgpos.py", "logging.basicConfig(logging.DEBUG)", "logging.basicConfig is keyword-only"),
        ("cfgfile.py", "logging.basicConfig(filename='x.log')", "logging.basicConfig lowers level and format only"),
        ("cfgvar.py", "logging.basicConfig(format=fmt)", "logging.basicConfig format is a str constant"),
        (
            "cfgkey.py",
            "logging.basicConfig(format='%(filename)s %(message)s')",
            "logging format key filename is not lowered",
        ),
    ]
    for name, expr, text in cases:
        source = f"import logging\ndef probe() -> int:\n    fmt: str = '%(message)s'\n    {expr}\n    return 1\n"
        path = write_case(tmp_path, name, source)
        got = run_cli(
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / f"{name}.ll"),
        )
        assert got.returncode != 0, name
        assert text in got.stderr, (name, got.stderr)


def test_other_logging_names_stay_fenced(tmp_path: Path) -> None:
    cases = [
        ("handler.py", "logging.Handler", "logging.Handler is not in the lowered subset of logging"),
        ("level.py", "log.setLevel(10)", "Logger.setLevel is not a method"),
    ]
    for name, expr, text in cases:
        source = (
            "import logging\n"
            "def probe() -> int:\n"
            "    log: logging.Logger = logging.getLogger('x')\n"
            f"    {expr}\n"
            "    return 1\n"
        )
        path = write_case(tmp_path, name, source)
        got = run_cli(
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / f"{name}.ll"),
        )
        assert got.returncode == 3, f"{name}\n{got.stderr}"
        assert text in got.stderr, f"{name}\n{got.stderr}"


def test_math_isfinite_matches_cpython(tmp_path: Path) -> None:
    from tests.test_gates import compile_run, oracle, write_case

    source = "\n".join(
        [
            "import math",
            "",
            "",
            "def run() -> int:",
            "    total: int = 0",
            "    if math.isfinite(1.5):",
            "        total = total + 1",
            "    if math.isfinite(math.inf):",
            "        total = total + 10",
            "    if math.isfinite(math.nan):",
            "        total = total + 100",
            "    if math.isfinite(-2.5):",
            "        total = total + 1000",
            "    print(total)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "fin.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert got.stdout.splitlines()[0] == "1001"


def test_logger_percent_s_of_an_exception(tmp_path: Path) -> None:
    # `log.warning("with %s", exc)` — the printf-logging idiom — stringifies
    # the exception exactly like str(exc): the `%s` conversion consumes
    # verbatim text, so the rewrite is byte-exact. Mixed positions and
    # width-specified `%s` spellings included.
    native, oracle = _run_both(
        tmp_path,
        "logexc.py",
        [
            "import logging",
            "",
            "",
            "def run() -> int:",
            "    log: logging.Logger = logging.getLogger('x')",
            "    try:",
            "        raise ValueError('boom')",
            "    except ValueError as exc:",
            "        log.warning('with %s', exc)",
            "        log.warning('mixed %s and %s', 'a', exc)",
            "        log.warning('%5s', exc)",
            "    return 0",
            "",
            'if __name__ == "__main__":',
            "    run()",
        ],
    )
    assert native == oracle
    assert "with boom" in native
