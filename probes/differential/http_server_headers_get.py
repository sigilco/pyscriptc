# SPDX-License-Identifier: Apache-2.0
"""headers.get answers the tagged str | None, telling absent from empty (issue #1707).

A request carrying `X-Probe: sent` and a present-but-empty `X-Empty:` reads
three ways: the absent `X-Missing` is None, the sent value is the string,
and the present empty header is the empty string, never None. Everything
printed is a fact both sides agree on; the lane byte-compares stdout,
stderr and the exit code against the pinned CPython.
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        missing: str | None = self.headers.get("X-Missing")
        present: str | None = self.headers.get("X-Probe")
        empty: str | None = self.headers.get("X-Empty")
        out: str = ""
        if missing is None:
            out = out + "missing-none "
        else:
            out = out + "missing-str "
        if present is None:
            out = out + "present-none "
        else:
            out = out + "present:" + present + " "
        if empty is None:
            out = out + "empty-none"
        elif empty == "":
            out = out + "empty-emptystr"
        else:
            out = out + "empty-other"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(out.encode())


def client(port: int) -> None:
    conn: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.connect(("127.0.0.1", port))
    conn.sendall(b"GET / HTTP/1.0\r\nHost: probe\r\nX-Probe: sent\r\nX-Empty:\r\n\r\n")
    data: bytes = b""
    while True:
        chunk: bytes = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    print("verdict", data.endswith(b"missing-none present:sent empty-emptystr"))
    conn.close()


def run() -> int:
    srv: HTTPServer = HTTPServer(("127.0.0.1", 0), Handler)
    worker: threading.Thread = threading.Thread(target=client, args=(srv.server_port,))
    worker.start()
    srv.handle_request()
    worker.join()
    srv.server_close()
    return 0


run()
