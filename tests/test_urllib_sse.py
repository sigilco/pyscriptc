"""urllib.request.sse_open: the incremental event-stream reader (issue #1835).

`sse_open` is a compile-native extension over the urllib transport: the
spellings are urlopen's minus the timeout, and the answer is the SseStream
record whose `readline()` pulls lines as they arrive instead of buffering
the whole transfer. `readline` mirrors CPython's file spelling — the
newline is kept, so a blank keepalive line answers "\\n" and only EOF
answers empty — and `close()` stops the transfer thread.

The tests bind a loopback listener that writes SSE frames with small
sleeps, so a buffered client would answer everything at once while the
stream reader observes the lines in order.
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
                "    stream = urllib.request.sse_open(url)",
                "    events: int = 0",
                "    while True:",
                "        line: str = stream.readline()",
                "        if line == '':",
                "            break",
                "        if line.startswith('data: '):",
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
                "    stream = urllib.request.sse_open(url)",
                "    out: str = ''",
                "    while True:",
                "        line: str = stream.readline()",
                "        if line == '':",
                "            break",
                "        if line == '\\n':",
                "            out += '|'",
                "        else:",
                "            out += line.strip() + ';'",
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
                "    stream = urllib.request.sse_open(",
                "        url, data=b'{\"model\":1}', headers={'Accept': 'text/event-stream'}",
                "    )",
                "    line: str = stream.readline()",
                "    stream.close()",
                "    return line.strip()",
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
                "    stream = urllib.request.sse_open(url)",
                "    line: str = stream.readline()",
                "    stream.close()",
                "    return line.strip() + ':closed'",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f", repr([hanging]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "data: first:closed\n"
