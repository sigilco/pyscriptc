"""The consolidated command surface of #2280.

`build` positional polymorphism (a file compiles single, a directory builds
the project), the `audit` envelope sections, the deprecation shims of the
casualty commands, the hidden `reduce`, and the `--warn`/`--no-warn` tier.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.cli._main import _select_host_dependency_roots, main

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


def test_build_help_makes_the_wasi_invocation_discoverable(capsys) -> None:
    """Issue #2573: the canonical build command names the WASI targets and
    the otherwise non-obvious `--emit bin` requirement itself."""
    with pytest.raises(SystemExit) as raised:
        main(["build", "--help"])
    assert raised.value.code == 0
    help_text = capsys.readouterr().out
    assert "wasm32-wasi-musl" in help_text
    assert "wasm32-wasip3" in help_text
    assert "WASI builds use `--emit bin`" in help_text
    assert "executable artifact; required for a runnable WASI" in help_text
    assert "module or component" in help_text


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


def test_no_host_deps_drops_the_legacy_scan(capsys: pytest.CaptureFixture[str]) -> None:
    """#2527: the self-contained closure never reads host site-packages."""
    assert _select_host_dependency_roots(True, ["hypothesis", "charset_normalizer"]) == []
    err = capsys.readouterr().err
    assert "--no-host-deps leaves hypothesis, charset_normalizer out of the bundle" in err


def test_host_dependency_scan_stays_the_default(capsys: pytest.CaptureFixture[str]) -> None:
    roots = ["puredep"]
    assert _select_host_dependency_roots(False, roots) is roots
    assert capsys.readouterr().err == ""


def test_no_host_deps_marks_the_compile_report(tmp_path: Path) -> None:
    source = tmp_path / "prog.py"
    source.write_text("def main() -> int:\n    return 0\n", encoding="utf-8")
    output = tmp_path / "prog.ll"
    assert main(["compile", str(source), "--emit", "llvm", "--no-host-deps", "-o", str(output)]) == 0
    report = json.loads((tmp_path / "prog.ll.report.json").read_text(encoding="utf-8"))
    assert report["hostDependencyStaging"] == "disabled"


def test_warn_spec_resolution_matrix() -> None:
    """The resolver itself: order, resets, and the positive-only implication
    (issue #2316) - cheap because compiles are not."""
    from pyscriptc.cli._main import _warn_note_enabled, _warn_selection

    def enabled(tokens, code):
        return _warn_note_enabled(_warn_selection(tokens), code)

    assert enabled(None, "PS2007")
    assert enabled(["all"], "PS2007")
    assert not enabled(["none"], "PS2007")
    assert not enabled(["-PS2007"], "PS2007")
    assert enabled(["-PS2002"], "PS2007")
    assert enabled(["PS2007"], "PS2007")
    assert not enabled(["PS2002"], "PS2007")
    assert enabled(["none", "PS2007"], "PS2007")
    assert not enabled(["all", "-PS2007"], "PS2007")
    assert enabled(["-PS2007", "all"], "PS2007")
    assert enabled(["PS2002,PS2007"], "PS2007")
    assert not enabled(["PS2002,PS2007"], "PS2001")
    # empty code notes ride the base, never the overrides
    assert enabled(["-PS2007"], "")
    assert not enabled(["none"], "")


def test_warn_selectivity_filters_the_island_summary(tmp_path: Path) -> None:
    """End to end through the real CLI (issue #2316): the family negative
    silences, the family positive keeps, the report stream never shrinks."""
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
            env={**os.environ, "PYSC_STRICT": "0"},
        )

    negative = compile_once("--warn=-PS2007")
    assert negative.returncode == 0
    assert "island plane: main" not in negative.stderr
    report = tmp_path / "island-out.report.json"
    assert "PS2007" in report.read_text()
    out.unlink()
    positive = compile_once("--warn=PS2007")
    assert positive.returncode == 0
    assert "island plane: main" in positive.stderr
    out.unlink()
    unrelated = compile_once("--warn=PS2002")
    assert unrelated.returncode == 0
    assert "island plane: main" not in unrelated.stderr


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


# --- the options consolidation (issue #2369) ---


def test_options_count_ratchet() -> None:
    """The compile surface's option count is data: growth needs justification."""
    from pyscriptc.cli._main import build_parser

    pins = json.loads((Path(__file__).parent / "cli_options_count.json").read_text(encoding="utf-8"))
    parser = build_parser()
    compile_parser = parser._subparsers._group_actions[0].choices["compile"]
    count = len([action for action in compile_parser._actions if action.option_strings])
    assert count <= pins["compile"], (
        f"the compile surface grew to {count} options over the pinned {pins['compile']}: "
        "justify the growth in the PR body and regenerate tests/cli_options_count.json"
    )


@pytest.mark.parametrize(
    ("old_flag", "new_spelling"),
    (
        ("--allow-host-libpython", "--embed-python host"),
        ("--island", "--fallback=cpython"),
        ("--timings", "--debug timings"),
    ),
)
def test_retired_flags_print_the_deprecation_pointer(
    probe: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    old_flag: str,
    new_spelling: str,
) -> None:
    monkeypatch.delenv("PYSC_NO_DEPRECATION", raising=False)
    out = tmp_path / "prog-out"
    argv = ["build", str(probe), "--emit", "llvm", "-o", str(out), "--strict", old_flag]
    rc = main(argv)
    assert rc == 0
    err = capsys.readouterr().err
    assert f"note: `{old_flag}` is deprecated; `{new_spelling}`" in err
    assert "the alias retires next release" in err


def test_linker_prints_the_deprecation_pointer(
    probe: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYSC_NO_DEPRECATION", raising=False)
    out = tmp_path / "prog-out"
    rc = main(["build", str(probe), "--emit", "llvm", "-o", str(out), "--strict", "--linker", "clang"])
    assert rc == 0
    err = capsys.readouterr().err
    assert "note: `--linker` is deprecated; `--driver` carries the same toolchain" in err


def test_no_deprecation_env_silences_the_pointers(
    probe: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYSC_NO_DEPRECATION", "1")
    out = tmp_path / "prog-out"
    rc = main(["build", str(probe), "--emit", "llvm", "-o", str(out), "--strict", "--timings"])
    assert rc == 0
    assert "deprecated" not in capsys.readouterr().err


def test_embed_python_host_implies_the_acceptance(probe: Path, tmp_path: Path) -> None:
    """`--embed-python host` IS the acceptance: the post-link audit warns instead
    of refusing, without --allow-host-libpython anywhere."""

    from pyscriptc.cli._main import _compile_env_defaults

    args = argparse.Namespace(
        embed_python="host",
        allow_host_libpython=False,
        strict=None,
        strict_modules="",
        driver=None,
        linker=None,
        target=None,
        sanitize=None,
        debug_info=False,
        emit="bin",
    )
    _compile_env_defaults(args)
    assert args.allow_host_libpython is True


def test_embed_python_auto_does_not_imply_the_acceptance() -> None:
    """`auto` resolving to host keeps the audit gate: only the deliberate
    `host` spelling is the acceptance."""

    from pyscriptc.cli._main import _compile_env_defaults

    args = argparse.Namespace(
        embed_python="auto",
        allow_host_libpython=False,
        strict=None,
        strict_modules="",
        driver=None,
        linker=None,
        target=None,
        sanitize=None,
        debug_info=False,
        emit="bin",
    )
    _compile_env_defaults(args)
    assert args.allow_host_libpython is False


def test_debug_timings_topic_is_the_stages_table() -> None:
    from pyscriptc.debug import parse_topics

    assert parse_topics("timings") == {"stages"}
    assert parse_topics("timings,cc") == {"stages", "cc"}


def test_bundling_group_in_help() -> None:
    """The bundle knobs group under one help section."""
    from pyscriptc.cli._main import build_parser

    parser = build_parser()
    compile_parser = parser._subparsers._group_actions[0].choices["compile"]
    groups = {group.title: group for group in compile_parser._action_groups}
    assert "bundling" in groups
    dests = {action.dest for action in groups["bundling"]._group_actions}
    assert dests == {
        "embed_python",
        "embed_stdlib",
        "bundle_exclude",
        "no_host_deps",
        "embed_headers",
        "onefile",
        "strip_runtime",
    }
