"""Two-worlds receipt: the upload flow byte-identical interpreted/compiled.

A capture server (plain http.server in a thread) receives the upload POST
and records the raw body + auth header; the compiled binary and the
interpreted package upload the same fixture wheel to it, and the captured
wires must agree byte-for-byte: same multipart encoding, same field order,
same basic-auth header.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "twinenative-bin"

METADATA_TEXT = (
    "Metadata-Version: 2.1\n"
    "Name: receiptdist\n"
    "Version: 1.0.0\n"
    "Summary: the twinenative receipt distribution\n"
    "Author: the lane\n"
    "License: MIT\n"
    "\n"
    "the long description body\n"
)


def make_fixture_wheel(path: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("receiptdist-1.0.0.dist-info/METADATA", METADATA_TEXT)
        zf.writestr("receiptdist/__init__.py", '"""fixture"""\n')


class CaptureServer:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.auths: list[str] = []

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                body = self.rfile.read(length)
                outer.bodies.append(body)
                outer.auths.append(self.headers.get("authorization", ""))
                self.send_response(200)
                self.send_header("content-length", "0")
                self.end_headers()

            def log_message(self, fmt: str, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.daemon = True
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()


def _compiled_binary() -> None:
    if BIN.exists():
        return
    prog = Path(tempfile.mkdtemp(prefix="twprog_")) / "twineprog"
    prog.mkdir()
    shutil.copytree(PKG / "twinenative", prog / "twinenative")
    shutil.copy(PKG / "twinenative" / "__main__.py", prog / "__main__.py")
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(prog),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(BIN),
        ],
        capture_output=True,
        timeout=900,
    )
    assert out.returncode == 0, out.stderr.decode()[-500:]


def _run_client(args: list[str], env_extra: dict[str, str]) -> str:
    env = dict(os.environ)
    env.update(env_extra)
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    return out.stdout


def test_upload_byte_identical_both_worlds() -> None:
    wheel = str(HERE / "receiptdist-1.0.0-py3-none-any.whl")
    make_fixture_wheel(wheel)
    _compiled_binary()

    server = CaptureServer()
    url = "http://127.0.0.1:" + str(server.port) + "/upload"
    try:
        env_py = {"PYTHONPATH": str(PKG), "KEYRINGNATIVE_PASSWORD_PYPI": "lane-token"}
        py_out = _run_client([sys.executable, "-m", "twinenative", url, wheel], env_py)
        bin_out = _run_client([str(BIN), url, wheel], {"KEYRINGNATIVE_PASSWORD_PYPI": "lane-token"})
    finally:
        server.stop()

    assert "name: receiptdist" in py_out
    assert "version: 1.0.0" in py_out
    assert "status: 200" in py_out
    assert py_out == bin_out, "client stdout diverges:\n" + py_out + "\n---\n" + bin_out

    assert len(server.bodies) == 2
    body_py, body_bin = server.bodies
    assert body_py == body_bin, "the multipart wire bodies diverge"
    assert b'name="content"; filename="receiptdist-1.0.0-py3-none-any.whl"' in body_py
    assert server.auths[0] == server.auths[1]
    assert server.auths[0].startswith("Basic ")
    # the multipart body carries the metadata fields
    assert b'name="name"' in body_py
    assert b"receiptdist" in body_py
    assert b'name="version"' in body_py


def test_b64encode_text_vectors() -> None:
    sys.path.insert(0, str(PKG))
    import importlib

    twinenative = importlib.import_module("twinenative")
    assert twinenative.b64encode_text("") == ""
    assert twinenative.b64encode_text("f") == "Zg=="
    assert twinenative.b64encode_text("fo") == "Zm8="
    assert twinenative.b64encode_text("foo") == "Zm9v"
    assert twinenative.b64encode_text("foob") == "Zm9vYg=="
    assert twinenative.b64encode_text("__token__:x") == "X190b2tlbl9fOng="


def test_parse_metadata_continuation() -> None:
    sys.path.insert(0, str(PKG))
    import importlib

    twinenative = importlib.import_module("twinenative")
    pairs = twinenative.parse_metadata(METADATA_TEXT)
    assert twinenative.metadata_value(pairs, "Name") == "receiptdist"
    assert twinenative.metadata_value(pairs, "version") == "1.0.0"
    # the blank line ends the headers: the description is not a header
    assert twinenative.metadata_value(pairs, "the long description body") == ""
