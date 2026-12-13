"""The layer-4 agent receipt end to end (issue #1837).

`examples/agent_loop.py` is the pydantic-ai value shape compile-native:
a tool-using loop over typed wire models, tools as typed functions, the
final answer validated through the typed-parse generator with the error
fed back for one retry. These tests compile the example and run it
against a mock provider speaking the exact chat-completions wire shape,
asserting the byte-exact typed output.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from tests.test_gates import ROOT

ZIG = shutil.which("zig") is not None

ENV = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}

EXAMPLE = ROOT / "examples" / "agent_loop.py"

REPORT = {"city": "Lisbon", "temp_c": 21, "summary": "Clear and mild in Lisbon."}


def _build(tmp_path: Path) -> Path:
    binary = tmp_path / "agent_loop"
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(EXAMPLE), "--emit", "bin", "-o", str(binary)],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return binary


def _serve(responder) -> tuple[HTTPServer, threading.Thread, list]:
    """A mock provider on an ephemeral port. `responder(messages)` answers
    the response dict; the exchange log records every request's last
    message so the test can assert what the agent sent back."""
    log: list = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            log.append(body)
            out = responder(body["messages"])
            data = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, log


def _run(binary: Path, port: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(binary), f"http://127.0.0.1:{port}", "mock-key"],
        capture_output=True,
        text=True,
        timeout=60,
    )


def _tool_then_answer(messages: list) -> dict:
    """The scripted provider: a get_weather tool call first, the validated
    answer once the tool result comes back."""
    last = messages[-1]
    if last["role"] == "tool":
        return {"id": "r2", "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(REPORT)}}]}
    return {
        "id": "r1",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "get_weather", "arguments": json.dumps({"city": "Lisbon"})},
                        }
                    ],
                },
            }
        ],
    }


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_tool_loop_round_trip(tmp_path: Path) -> None:
    binary = _build(tmp_path)
    server, thread, log = _serve(_tool_then_answer)
    try:
        proc = _run(binary, server.server_port)
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "city: Lisbon\ntemp_c: 21\nsummary: Clear and mild in Lisbon.\n"
    # the loop ran exactly two exchanges: the tool call, then the answer
    assert len(log) == 2
    # the second request carries the assistant tool call and the tool
    # result in the history, the way the provider contract requires
    roles = [m["role"] for m in log[1]["messages"]]
    assert roles == ["user", "assistant", "tool"]
    tool_msg = log[1]["messages"][2]
    assert tool_msg["tool_call_id"] == "c1"
    result = json.loads(tool_msg["content"])
    assert result["temp_c"] == 21 and result["city"] == "Lisbon"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_retry_on_validation_failure(tmp_path: Path) -> None:
    """The first final answer is malformed (a scalar, not the report
    object); the loop feeds the validation error back and the second
    answer validates."""
    binary = _build(tmp_path)

    def responder(messages: list) -> dict:
        last = messages[-1]
        if last["role"] == "tool":
            return {"id": "r2", "choices": [{"index": 0, "message": {"role": "assistant", "content": "42"}}]}
        if last["role"] == "user" and "did not validate" in last.get("content", ""):
            return {
                "id": "r3",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(REPORT)}}],
            }
        return _tool_then_answer(messages)

    server, thread, log = _serve(responder)
    try:
        proc = _run(binary, server.server_port)
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "city: Lisbon\ntemp_c: 21\nsummary: Clear and mild in Lisbon.\n"
    assert len(log) == 3
    feedback = log[2]["messages"][-1]
    assert feedback["role"] == "user"
    assert "did not validate" in feedback["content"]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_request_wire_shape(tmp_path: Path) -> None:
    """The outgoing request carries the tools schema and the bearer auth
    the provider contract expects."""
    binary = _build(tmp_path)
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["auth"] = self.headers.get("Authorization")
            seen["ctype"] = self.headers.get("Content-Type")
            seen["body"] = body
            out = {
                "id": "r1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(REPORT)}}],
            }
            data = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        proc = _run(binary, server.server_port)
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    assert seen["auth"] == "Bearer mock-key"
    assert seen["ctype"] == "application/json"
    tools = seen["body"]["tools"]
    assert tools[0]["function"]["name"] == "get_weather"
    assert seen["body"]["model"] == "mock-model"
