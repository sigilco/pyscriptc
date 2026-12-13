"""The JSON-RPC 2.0 protocol layer end to end (issue #1836).

`examples/jsonrpc_calc.py` is a server over newline-delimited stdio: the
two-pass dispatch (envelope parse for the method name, typed re-parse
into the per-method request model), the spec's error shapes, and the
notification rules. These tests compile the example and speak wire
JSON-RPC to the binary, asserting the responses the spec requires.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT

ZIG = shutil.which("zig") is not None

ENV = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}

EXAMPLE = ROOT / "examples" / "jsonrpc_calc.py"


def _build(tmp_path: Path) -> Path:
    binary = tmp_path / "jsonrpc_calc"
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(EXAMPLE), "--emit", "bin", "-o", str(binary)],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return binary


def _speak(binary: Path, lines: list[str]) -> list[str]:
    proc = subprocess.run(
        [str(binary)],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return [line for line in proc.stdout.splitlines() if line.strip()]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_add_round_trip(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(binary, ['{"jsonrpc":"2.0","method":"add","params":{"a":2,"b":3},"id":1}'])
    assert out == ['{"jsonrpc":"2.0","id":1,"result":{"sum": 5}}']


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_echo_round_trip(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(binary, ['{"jsonrpc":"2.0","method":"echo","params":{"text":"hi"},"id":9}'])
    assert out == ['{"jsonrpc":"2.0","id":9,"result":{"text": "hi"}}']


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_method_not_found_is_the_spec_error(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(binary, ['{"jsonrpc":"2.0","method":"nope","id":4}'])
    assert out == ['{"jsonrpc":"2.0","id":4,"error":{"code":-32601,"message":"Method not found"}}']


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_invalid_params_is_the_spec_error(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(binary, ['{"jsonrpc":"2.0","method":"add","params":{"a":1},"id":5}'])
    assert out == ['{"jsonrpc":"2.0","id":5,"error":{"code":-32602,"message":"Invalid params"}}']


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_parse_error_answers_the_null_id(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(binary, ["{not json"])
    assert out == ['{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}']


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_notifications_answer_nothing(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    out = _speak(
        binary,
        [
            '{"jsonrpc":"2.0","method":"add","params":{"a":1,"b":1}}',
            '{"jsonrpc":"2.0","method":"unknown-notification"}',
            '{"jsonrpc":"2.0","method":"echo","params":{"text":"after"},"id":2}',
        ],
    )
    # The two notifications produce no output at all; the request after
    # them still answers, so the server survived the silent lines.
    assert out == ['{"jsonrpc":"2.0","id":2,"result":{"text": "after"}}']
