# SPDX-License-Identifier: Apache-2.0
"""rfile.read(n) advances the body cursor across repeated reads (issue #1700).

A POST with body `hello` reads `read(2)` then `read(3)` then `read(0)`:
CPython's buffered reader answers disjoint sequential slices `he` and
`llo` plus the empty bytes, where a clamp against the whole body would
restart at the beginning on every call. Reads stay inside the
Content-Length budget: past the end CPython's rfile is the live socket
reader and blocks, which is outside this probe by design (issue #1700).
Everything printed is a fact both sides agree on; the lane byte-compares
stdout, stderr and the exit code against the pinned CPython.
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        first: bytes = self.rfile.read(2)
        rest: bytes = self.rfile.read(3)
        empty: bytes = self.rfile.read(0)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(first + b"|" + rest + b"|" + empty)


def client(port: int) -> None:
    conn: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.connect(("127.0.0.1", port))
    conn.sendall(b"POST /x HTTP/1.0\r\nHost: probe\r\nContent-Length: 5\r\n\r\nhello")
    data: bytes = b""
    while True:
        chunk: bytes = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    print("slices", data.endswith(b"he|llo|"))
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
