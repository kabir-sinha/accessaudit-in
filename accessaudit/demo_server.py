"""Local HTTP server for the demo site (used by `accessaudit demo/bench` and tests).

Extra routes to exercise edge cases:
  /slow.html      -> clean page after a delay (tests timeouts / settle wait)
  /redirect       -> 302 to clean.html (tests final_url)
  /missing.html   -> 404
  /data.json      -> non-HTML content type
"""
from __future__ import annotations

import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path


class _Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output quiet
        pass

    def do_GET(self):
        if self.path.startswith("/slow.html"):
            time.sleep(2.0)
            self.path = "/clean.html"
        elif self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "/clean.html")
            self.end_headers()
            return
        elif self.path.startswith("/big.html"):
            # 5,000 links + 1,000 unlabeled images: performance / caps test
            rows = "".join(f'<li><a href="#a{i}">Item {i}</a> <img src="x.png" width="4" height="4"></li>'
                           if i < 1000 else f'<li><a href="#a{i}">Item {i}</a></li>' for i in range(5000))
            body = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Big page</title></head>'
                    f'<body><main><h1>Big</h1><ul>{rows}</ul></main></body></html>').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif self.path.startswith("/empty.html"):
            body = b'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Empty</title></head><body><main><h1>Nothing to focus</h1></main></body></html>'
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif self.path.startswith("/data.json"):
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()


def demo_site_dir() -> Path:
    return Path(str(resources.files("accessaudit").joinpath("demo_site")))


class DemoServer:
    def __init__(self, port: int = 0, directory: Path | None = None):
        """directory: serve a copy of the demo site instead (tests use it to simulate a second audit wave)."""
        handler = partial(_Handler, directory=str(directory or demo_site_dir()))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
