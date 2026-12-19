"""The consolidated command surface of #2280.

`build` positional polymorphism (a file compiles single, a directory builds
the project), the `audit` envelope sections, the deprecation shims of the
casualty commands, the hidden `reduce`, and the `--warn`/`--no-warn` tier.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.cli._main import main

PROBE = """import json

def main() -> None:
    print(json.dumps({"ok": 1}))

main()
"""

ISLAND_PROBE = """import os

def main() -> None:
    for entry in os.scandir("/tmp"):
        print(entry.name)

main()
"""


@pytest.fixture()
def probe(tmp_path: Path) -> Path:
    source = tmp_path / "prog.py"
    source.write_text(PROBE)
    return source


def test_build_file_mode_compiles_and_runs(probe: Path, tmp_path: Path) -> None:
    out = tmp_path / "prog-out"
    rc = main(["build", str(probe), "--emit", "bin", "-o", str(out), "--strict"])
    assert rc == 0
    ran = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert ran.stdout.strip() == '{"ok": 1}'


def test_build_file_mode_matches_compile_artifact(probe: Path, tmp_path: Path) -> None:
    """The file positional IS the compile pipeline: same source, same -o path,
    byte-identical artifact either spelling."""
    out = tmp_path / "same-out"
    assert main(["build", str(probe), "--emit", "bin", "-o", str(out), "--strict"]) == 0
    via_build = out.read_bytes()
    out.unlink()
    assert main(["compile", str(probe), "--emit", "bin", "-o", str(out), "--strict"]) == 0
    assert out.read_bytes() == via_build


def test_compile_shim_prints_the_deprecation_pointer(probe: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv("PYSC_NO_DEPRECATION", raising=False)
    out = tmp_path / "prog-out"
    main(["compile", str(probe), "--emit", "obj", "-o", str(out)])
    assert "`build <file>` carries the same pipeline" in capsys.readouterr().err


def test_the_deprecation_pin_silences_the_pointer(probe: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("PYSC_NO_DEPRECATION", "1")
    out = tmp_path / "prog-out"
    main(["compile", str(probe), "--emit", "obj", "-o", str(out)])
    assert "deprecated" not in capsys.readouterr().err


def test_audit_default_section_is_assess(probe: Path, capsys) -> None:
    assert main(["audit", str(probe), "--json"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert sorted(envelope) == ["assess"]


def test_audit_envelope_keys_the_requested_sections(probe: Path, capsys) -> None:
    assert main(["audit", str(probe), "--config", "--coverage", "--json"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert sorted(envelope) == ["config", "coverage"]
    assert "typing" in envelope["config"]


def test_casualty_shims_print_and_forward(probe: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv("PYSC_NO_DEPRECATION", raising=False)
    assert main(["config", str(probe), "--json"]) == 0
    captured = capsys.readouterr()
    assert "`config` is deprecated; `audit --config`" in captured.err
    data = json.loads(captured.out)
    assert "typing" in data


def test_reduce_leaves_the_help_surface(capsys) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--help"])
    assert raised.value.code == 0
    assert "reduce" not in capsys.readouterr().out


def test_reduce_still_runs(capsys) -> None:
    # hidden does not mean gone: the parser still accepts the command, so its
    # help exits 0 like every visible command's
    with pytest.raises(SystemExit) as raised:
        main(["reduce", "--help"])
    assert raised.value.code == 0


def test_no_warn_silences_the_island_summary(tmp_path: Path) -> None:
    """Through the real entry point: the island lane needs the shell shape of
    the CLI, and the warning is user-facing output, so the test reads what a
    user reads."""
    source = tmp_path / "island.py"
    source.write_text(ISLAND_PROBE)
    out = tmp_path / "island-out"

    def compile_once(*extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pyscriptc",
                "compile",
                str(source),
                "--emit",
                "bin",
                "-o",
                str(out),
                "--allow-host-libpython",
                *extra,
            ],
            capture_output=True,
            text=True,
            timeout=240,
            # conftest pins PYSC_STRICT=1 session-wide; the island plane is
            # the lenient tier, so this probe unsets the pin
            env={**os.environ, "PYSC_STRICT": "0"},
        )

    loud = compile_once()
    assert loud.returncode == 0
    assert "island plane" in loud.stderr
    out.unlink()
    quiet = compile_once("--no-warn")
    assert quiet.returncode == 0
    assert "island plane" not in quiet.stderr
    # the report stream is machine data, not warnings: complete either way
    report = tmp_path / "island-out.report.json"
    assert report.exists()


def test_doctor_logs_operation(capsys) -> None:
    assert main(["doctor", "--logs"]) == 0


def test_doctor_telemetry_status(capsys) -> None:
    assert main(["doctor", "--telemetry"]) == 0
    assert "telemetry:" in capsys.readouterr().out


def test_audit_json_envelope_is_machine_readable(probe: Path, capsys) -> None:
    """The consolidation test that matters for agents: several sections parse
    as one JSON document, never concatenated text."""
    main(["audit", str(probe), "--config", "--imports", "--json"])
    out = capsys.readouterr().out
    envelope = json.loads(out)  # raises if the envelope is not exactly one document
    assert isinstance(envelope, dict)


def test_build_program_flag_routes_a_directory_to_the_compile_pipeline(tmp_path: Path) -> None:
    """`python -m pkg` parity: a directory with --program is the package-as-
    program shape compile carried, not project mode."""
    pkg = tmp_path / "progmod"
    pkg.mkdir()
    (pkg / "__main__.py").write_text('def main() -> None:\n    print("program ran")\n\nmain()\n')
    out = tmp_path / "prog-out"
    rc = main(["build", str(pkg), "--program", "--emit", "bin", "-o", str(out), "--strict"])
    assert rc == 0
    ran = subprocess.run([str(out)], capture_output=True, text=True, timeout=30)
    assert ran.stdout.strip() == "program ran"
