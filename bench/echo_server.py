#!/usr/bin/env python3
"""Tiny keep-alive HTTP echo upstream (stdlib only) for the end-to-end benchmark.

GET/any path -> JSON {"ok":true,"echo":"<path>?<query>","upstream":"python"} with status 200.
Used as the real-socket upstream behind the Blood gateway in bench/e2e.py.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def _respond(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        payload = json.dumps(
            {"ok": True, "echo": (self.path or "/") + (body.decode("utf-8", "replace")), "upstream": "python"},
            separators=(",", ":"),
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _respond
    do_POST = _respond
    do_PUT = _respond

    def log_message(self, *args):
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8117
    srv = ThreadingHTTPServer(("127.0.0.1", port), Echo)
    srv.serve_forever()


if __name__ == "__main__":
    main()
