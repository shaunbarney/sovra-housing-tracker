"""Serve the housing workspace locally using only the Python standard library."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .companion import MAX_BYTES, atomic_write

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/dashboard.js": ("dashboard.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
BRIDGE = b"""
async function dashboardRequest(path, options) {
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error);
  return value;
}
Object.defineProperty(window, "sovra", { value: Object.freeze({
  standalone: true,
  readState: () => dashboardRequest("/state"),
  readSnapshot: () => dashboardRequest("/snapshot"),
  saveState: (value, expected_revision) => dashboardRequest("/state", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({value, expected_revision})
  })
}) });
"""


def read_file(path, limit, default):
    try:
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        return default
    if len(raw) > limit:
        raise ValueError("The saved dashboard file exceeds its size limit.")
    return json.loads(raw)


def open_dashboard(port, state, snapshot):
    class DashboardHandler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, format, *args):
            pass

        def send(self, status, mime, body):
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send(status, "application/json", json.dumps(value, ensure_ascii=True).encode())

        def request_allowed(self):
            host = f"127.0.0.1:{self.server.server_port}"
            if (self.headers.get("Host") != host
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"
                    or self.headers.get("Origin") not in (None, "http://" + host)):
                self.send_json(403, {"error": "Open the dashboard directly on this computer."})
                return False
            return True

        def saved_state(self):
            value = read_file(state, MAX_BYTES + 256, {"revision": 0, "value": {}})
            if (not isinstance(value, dict) or type(value.get("revision")) is not int
                    or not isinstance(value.get("value"), dict)):
                raise ValueError("Invalid saved dashboard state.")
            return value

        def do_GET(self):
            if not self.request_allowed():
                return
            try:
                if self.path == "/state":
                    self.send_json(200, self.saved_state())
                elif self.path == "/snapshot":
                    self.send_json(200, read_file(snapshot, 8 * 1024 * 1024, None))
                elif self.path == "/local-bridge.js":
                    self.send(200, "text/javascript", BRIDGE)
                elif self.path in ASSETS:
                    name, mime = ASSETS[self.path]
                    body = (WORKSPACE / name).read_bytes()
                    if self.path == "/":
                        body = body.replace(b'<script src="app.js"', b'<script src="local-bridge.js"></script>\n  <script src="app.js"', 1)
                    self.send(200, mime, body)
                else:
                    self.send_json(404, {"error": "Page unavailable."})
            except (ValueError, OSError):
                self.send_json(500, {"error": "The saved dashboard data could not be opened."})

        def do_POST(self):
            if not self.request_allowed():
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if (self.path != "/state" or self.headers.get("Origin") != origin
                    or self.headers.get_content_type() != "application/json"):
                self.send_json(403, {"error": "Open the dashboard directly to save changes."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BYTES + 256:
                    raise ValueError
                request = json.loads(self.rfile.read(length))
                revision, value = request["expected_revision"], request["value"]
                if type(revision) is not int or not isinstance(value, dict):
                    raise ValueError
                if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_BYTES:
                    raise ValueError
            except (ValueError, KeyError, TypeError, RecursionError):
                self.send_json(400, {"error": "The dashboard changes could not be read or are too large."})
                return
            try:
                if self.saved_state()["revision"] != revision:
                    self.send_json(409, {"error": "This dashboard changed elsewhere."})
                    return
                record = {"revision": revision + 1, "value": value}
                atomic_write(state, json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode())
            except (ValueError, OSError):
                self.send_json(500, {"error": "The dashboard changes could not be saved."})
                return
            self.send_json(200, record)

    return HTTPServer(("127.0.0.1", port), DashboardHandler)
