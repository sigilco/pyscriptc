# SPDX-License-Identifier: Apache-2.0
"""Repeated http.server rfile.read(n) calls advance the body cursor.

The probe sends one loopback POST body and reads it in three pieces inside
the Content-Length budget, plus one zero-length read. The booleans are
facts both sides agree on; the lane byte-compares stdout, stderr and the
exit code against the pinned CPython.
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        first: bytes = self.rfile.read(2)
        second: bytes = self.rfile.read(3)
        empty: bytes = self.rfile.read(0)
        print("parts", first == b"he", second == b"llo", empty == b"")
        self.send_response(201)
        self.end_headers()
        self.wfile.write(b"done")


def client(port: int) -> None:
    conn: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.connect(("127.0.0.1", port))
    conn.sendall(b"POST /upload HTTP/1.0\r\nHost: probe\r\nContent-Length: 5\r\n\r\nhello")
    data: bytes = b""
    while True:
        chunk: bytes = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    print("status", data.startswith(b"HTTP/1.0 201"))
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
