# SPDX-License-Identifier: Apache-2.0
"""wfile.write answers the number of bytes it took, like CPython's writer."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        self.send_response(200)
        self.end_headers()
        sent: int = self.wfile.write(b"hello")
        none: int = self.wfile.write(b"")
        print("sent", sent, none)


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
    if not data.endswith(b"hello"):
        print("body missing")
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
