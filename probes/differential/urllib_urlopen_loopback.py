# SPDX-License-Identifier: Apache-2.0
"""urllib.request.urlopen against a loopback server.

The probe binds a plaintext HTTP server on port 0, reads one response with
urllib.request.urlopen and prints only facts both implementations agree on.
The port itself differs between runs, so it is never printed.
"""

import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("X-Path", self.path)
        self.end_headers()
        body: bytes = b"loopback-ok"
        self.wfile.write(body)


def client(port: int) -> None:
    url: str = "http://127.0.0.1:" + str(port) + "/probe"
    response: urllib.request.HTTPResponse = urllib.request.urlopen(url)
    body: bytes = response.read()
    print("status", response.status == 200)
    print("body", body == b"loopback-ok")
    info: str = response.info()
    print("header", "X-Path: /probe" in info)


def run() -> int:
    server: HTTPServer = HTTPServer(("127.0.0.1", 0), Handler)
    worker: threading.Thread = threading.Thread(target=client, args=(server.server_port,))
    worker.start()
    server.handle_request()
    worker.join()
    server.server_close()
    return 0


run()
