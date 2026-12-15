# SPDX-License-Identifier: Apache-2.0
"""urllib.error.HTTPError carries the response status on the exception.

CPython's HTTPError exposes the status the server answered as `.status`
(also `.code`), and status-driven control flow is the core of every
scraping and probing tool (issue #1896). The runtime raise builds the
payload record the field read dereferences: the probe reads `exc.status`
off a caught HTTPError, which segfaulted compiled before the fix. Loopback
server shape mirrors urllib_urlopen_loopback.py.
"""

import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"missing")


def client(port: int) -> None:
    url: str = "http://127.0.0.1:" + str(port) + "/missing"
    try:
        urllib.request.urlopen(url)
        print("no-raise")
    except urllib.error.HTTPError as exc:
        print("status", exc.status)
        print("is404", exc.status == 404)


def run() -> int:
    server: HTTPServer = HTTPServer(("127.0.0.1", 0), Handler)
    worker: threading.Thread = threading.Thread(target=client, args=(server.server_port,))
    worker.start()
    server.handle_request()
    worker.join()
    server.server_close()
    return 0


run()
