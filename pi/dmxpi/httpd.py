"""Web UI and JSON API.

  GET  /                 the web UI (one self-contained page)
  GET  /api/state?rev=N  long-poll: answers when the state differs from revision N
  POST /api/cmd          one JSON command, same protocol as Bluetooth
  GET  /api/export       the backup, as a file
  POST /mcp              AI tools, once switched on (see mcp.py)
  POST /api/update       a signed bundle (.tgz) as the body, signature in X-Dmxpi-Sig
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import mcp
from .updater import MAX_BUNDLE, UpdateError

WEB = Path(__file__).parent / "web"


def make_server(controller, port):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "dmxpi"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

        def _body(self, limit):
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                n = -1
            if not 0 <= n <= limit:
                self.close_connection = True
                self._json({"ok": False, "err": "bad request size"}, 413)
                return None
            return self.rfile.read(n)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path in ("/library.json", "/scenes.json") and (WEB / u.path[1:]).exists():
                self._send(200, (WEB / u.path[1:]).read_bytes(), "application/json")     # the libraries the app would bring
            elif u.path == "/api/state":
                try:
                    rev = int(parse_qs(u.query).get("rev", ["-1"])[0])
                except ValueError:
                    rev = -1
                token = self.headers.get("X-Dmxpi-Token", "")
                if not controller.session_for(token).authed:
                    return self._json({"ok": False, "err": "locked", "locked": True}, 401)
                self._json(controller.wait_state(rev, 25))
            elif u.path == "/api/export":
                if not controller.session_for(self.headers.get("X-Dmxpi-Token", "")).authed:
                    return self._json({"ok": False, "err": "locked", "locked": True}, 401)
                self._send(200, json.dumps(controller.backup(None), indent=1).encode(), "application/json")
            elif u.path == "/mcp":          # there is nothing this server would say without being asked
                self.send_response(405)
                self.send_header("Allow", "POST")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._json({"ok": False, "err": "not found"}, 404)

        def _mcp(self):
            body = self._body(2 << 20)
            if body is None:
                return
            origin = self.headers.get("Origin")         # a page from somewhere else, open in a browser on this network
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                return self._json({"error": "wrong origin"}, 403)
            if not controller.cfg["mcp"].get("on"):
                return self._json({"error": "AI tools are switched off on this controller. Switch them on in Setup."}, 404)
            kind, _, key = self.headers.get("Authorization", "").partition(" ")
            if kind.lower() != "bearer" or not controller.mcp_ok(key.strip()):
                self.send_response(401)
                self.send_header("WWW-Authenticate", "Bearer")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            try:
                msg = json.loads(body)
            except ValueError:
                return self._json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "bad JSON"}}, 400)
            out = mcp.answer(controller, msg)
            if out is None:                             # a notification: nothing to say
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._json(out)

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/mcp":
                return self._mcp()
            # Requiring a non-form content type means another website open in a browser on
            # this network can't drive the controller with a cross-site form post.
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if u.path == "/api/cmd":
                body = self._body(65536)
                if body is None:
                    return
                if ctype != "application/json":
                    return self._json({"ok": False, "err": "send application/json"}, 415)
                try:
                    msg = json.loads(body)
                except ValueError:
                    return self._json({"ok": False, "err": "bad JSON"}, 400)
                token = msg.get("token") if isinstance(msg, dict) else None
                self._json(controller.handle(msg, controller.session_for(token)))
            elif u.path == "/api/update":
                body = self._body(MAX_BUNDLE)
                if body is None:
                    return
                if ctype != "application/octet-stream":
                    return self._json({"ok": False, "err": "send application/octet-stream"}, 415)
                if not controller.session_for(self.headers.get("X-Dmxpi-Token", "")).authed:
                    return self._json({"ok": False, "err": "locked", "locked": True}, 401)
                try:
                    res = controller.updater.install_blob(body, self.headers.get("X-Dmxpi-Sig", ""))
                    self._json(dict(controller.finish_update(res), ok=True))
                except UpdateError as e:
                    self._json({"ok": False, "err": str(e)}, 400)
            else:
                self._json({"ok": False, "err": "not found"}, 404)

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server(("", port), Handler)
