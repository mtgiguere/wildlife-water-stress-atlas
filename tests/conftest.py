"""Fixtures shared by the unit tests."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


@pytest.fixture
def serve():
    """Serve bytes at a local URL. ranges=False ignores Range, as some hosts do."""
    servers = []

    def start(body: bytes, ranges: bool = True) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if ranges:
                    first, last = self.headers["Range"].removeprefix("bytes=").split("-")
                    part = body[int(first) : int(last) + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {first}-{last}/{len(body)}")
                else:
                    part = body
                    self.send_response(200)
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/rivers.zip"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
