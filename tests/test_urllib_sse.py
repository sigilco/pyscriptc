"""Server-sent events as userland parsing over urlopen (issue #1835).

The compile-native transport answers a lazy file-like response the way
CPython does: `readline()` pulls lines as they arrive off the wire instead
of buffering the whole transfer, so SSE is the userland parse it is in
CPython — no client construct needed. `readline` mirrors CPython's file
spelling exactly — the newline is kept, so a blank keepalive line answers
b"\n" and only EOF answers empty — and `close()` stops the transfer.

The test programs are valid CPython: the same file runs interpreted
against the same listener. The tests bind a loopback listener that writes
SSE frames, so a buffered client would answer everything at once while
the streaming reader observes the lines in order.
"""

from __future__ import annotations

import socket
import threading
from pathlib import Path

from tests.test_gates import compile_run, write_case

BODY = "data: hello\n\ndata: world\n\n: keepalive\n\ndata: bye\n\n"


def _serve(sock: socket.socket, script: list[bytes]) -> None:
    conn, _ = sock.accept()
    with conn:
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = conn.recv(4096)
            if not chunk:
                return
            request += chunk
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
        conn.sendall(head)
        for piece in script:
            conn.sendall(piece)
        # The close frames the EOF: the stream reader sees the lines, then
        # the empty readline.


def _listener(script: list[bytes]) -> str:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    thread = threading.Thread(target=_serve, args=(sock, script), daemon=True)
    thread.start()
    host, port = sock.getsockname()
    return f"http://{host}:{port}"


def _case(tmp_path: Path, name: str, body: str) -> Path:
    return write_case(tmp_path, name, body)


def test_reads_the_events_line_by_line(tmp_path: Path) -> None:
    listener = _listener([BODY.encode("utf-8")])
    path = _case(
        tmp_path,
        "sse_lines.py",
        "\n".join(
            [
                "import urllib.request",
                "",
                "def f(url: str) -> int:",
                "    stream = urllib.request.urlopen(url)",
                "    events: int = 0",
                "    while True:",
                "        line: bytes = stream.readline()",
                "        if line == b'':",
                "            break",
                "        if line.startswith(b'data: '):",
                "            events += 1",
                "    stream.close()",
                "    return events",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f", repr([listener]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "3\n"


def test_blank_lines_are_not_eof(tmp_path: Path) -> None:
    listener = _listener([b"data: one\n", b"\n", b"\n", b"data: two\n"])
    path = _case(
        tmp_path,
        "sse_blanks.py",
        "\n".join(
            [
                "import urllib.request",
                "",
                "def f(url: str) -> str:",
                "    stream = urllib.request.urlopen(url)",
                "    out: str = ''",
                "    while True:",
                "        line: bytes = stream.readline()",
                "        if line == b'':",
                "            break",
                "        if line == b'\\n':",
                "            out += '|'",
                "        else:",
                "            out += line.strip().decode() + ';'",
                "    stream.close()",
                "    return out",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f", repr([listener]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "data: one;||data: two;\n"


def test_post_body_and_headers_reach_the_server(tmp_path: Path) -> None:
    seen: list[bytes] = []
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)

    def serve() -> None:
        conn, _ = sock.accept()
        with conn:
            request = b""
            while b"\r\n\r\n" not in request:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                request += chunk
            # read the content-length body
            while request.count(b"\r\n") < 200 and len(request.split(b"\r\n\r\n", 1)[1]) < 11:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                request += chunk
            seen.append(request)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\ndata: ok\n\n")

    threading.Thread(target=serve, daemon=True).start()
    host, port = sock.getsockname()
    listener = f"http://{host}:{port}"
    path = _case(
        tmp_path,
        "sse_post.py",
        "\n".join(
            [
                "import urllib.request",
                "",
                "def f(url: str) -> str:",
                "    req = urllib.request.Request(",
                "        url, data=b'{\"model\":1}', headers={'Accept': 'text/event-stream'}",
                "    )",
                "    stream = urllib.request.urlopen(req)",
                "    line: bytes = stream.readline()",
                "    stream.close()",
                "    return line.strip().decode()",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f", repr([listener]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "data: ok\n"
    assert b"Accept: text/event-stream" in seen[0]
    assert b'{"model":1}' in seen[0]


def test_close_midstream_does_not_hang(tmp_path: Path) -> None:
    # The server writes one line then holds the connection open; the close
    # must stop the worker instead of blocking on the idle transfer.
    # keep the socket open by never finishing the script — _serve returns
    # after sending, closing the conn. Simulate a hanging server instead:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)

    def serve_hang() -> None:
        conn, _ = sock.accept()
        with conn:
            request = b""
            while b"\r\n\r\n" not in request:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                request += chunk
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\ndata: first\n"
            )
            try:
                # hold the stream open; the client close must not wait on us
                while conn.recv(4096):
                    pass
            except OSError:
                pass

    threading.Thread(target=serve_hang, daemon=True).start()
    host, port = sock.getsockname()
    hanging = f"http://{host}:{port}"
    path = _case(
        tmp_path,
        "sse_close.py",
        "\n".join(
            [
                "import urllib.request",
                "",
                "def f(url: str) -> str:",
                "    stream = urllib.request.urlopen(url)",
                "    line: bytes = stream.readline()",
                "    stream.close()",
                "    return line.strip().decode() + ':closed'",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f", repr([hanging]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "data: first:closed\n"


SSE_SERVER = """\
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: one\\n\\n")
        self.wfile.flush()
        self.wfile.write(b"data: two\\n\\n")
        self.wfile.flush()


def client(port: int) -> None:
    conn: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.connect(("127.0.0.1", port))
    conn.sendall(b"GET /events HTTP/1.0\\r\\nHost: probe\\r\\n\\r\\n")
    data: bytes = b""
    while True:
        chunk: bytes = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    print("http11", data.startswith(b"HTTP/1.1 200"))
    print("chunked", b"Transfer-Encoding: chunked" in data)
    print("frame1", b"b\\r\\ndata: one\\n\\n\\r\\n" in data)
    print("frame2", b"b\\r\\ndata: two\\n\\n\\r\\n" in data)
    print("terminal", data.endswith(b"0\\r\\n\\r\\n"))
    conn.close()


def run() -> int:
    srv: HTTPServer = HTTPServer(("127.0.0.1", 0), Handler)
    worker: threading.Thread = threading.Thread(target=client, args=(srv.server_port,))
    worker.start()
    srv.handle_request()
    worker.join()
    srv.server_close()
    return 0
"""


def test_server_streams_chunked_on_flush(tmp_path: Path) -> None:
    path = _case(tmp_path, "sse_server.py", SSE_SERVER)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "http11 True\nchunked True\nframe1 True\nframe2 True\nterminal True\n0\n"


def test_server_buffered_responses_stay_oneshot(tmp_path: Path) -> None:
    # A handler that never flushes keeps the one-shot assembly: no chunked
    # framing, no HTTP/1.1 — the flush opt-in is the only thing that
    # switches the wire shape.
    body = SSE_SERVER.replace("        self.wfile.flush()\n", "")
    body = body.replace(
        'print("http11", data.startswith(b"HTTP/1.1 200"))', 'print("http10", data.startswith(b"HTTP/1.0 200"))'
    )
    body = body.replace(
        'print("frame1", b"b\\r\\ndata: one\\n\\n\\r\\n" in data)',
        'print("plain", b"data: one\\n\\ndata: two\\n\\n" in data)',
    )
    body = body.replace('    print("frame2", b"b\\r\\ndata: two\\n\\n\\r\\n" in data)\n', "")
    body = body.replace(
        'print("terminal", data.endswith(b"0\\r\\n\\r\\n"))', 'print("noterm", not data.endswith(b"0\\r\\n\\r\\n"))'
    )
    path = _case(tmp_path, "sse_buffered.py", body)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "http10 True\nchunked False\nplain True\nnoterm True\n0\n"
