"""Standalone graphical entry point.

Runs on the Python standard library only:

* ``http.server`` serves the browser UI from ``web/``;
* a small RFC 6455 WebSocket implementation (no external deps) pushes state
  updates and receives user actions;
* the browser page is the independent graphical entry; run
  ``python -m acs.main`` and open the printed URL.

A ``--headless`` switch drives the same actions without a browser and writes
an HTML report to ``reports/``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .app import RigApp
from .flipbook import (build_flipbook, card_svgs, record_result,
                       render_flipbook_html)

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WsConnection:
    def __init__(self, sock):
        self.sock = sock
        self.send_lock = threading.Lock()

    def accept_handshake(self, key):
        accept = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode()).digest()
        ).decode()
        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        self.sock.sendall(response.encode())

    def send_json(self, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        header = bytearray([0x81])  # FIN + text; server frames are unmasked
        n = len(data)
        if n < 126:
            header.append(n)
        elif n < 65536:
            header.append(126)
            header.extend(struct.pack(">H", n))
        else:
            header.append(127)
            header.extend(struct.pack(">Q", n))
        with self.send_lock:
            self.sock.sendall(bytes(header) + data)

    def recv_json(self):
        def recvn(k):
            chunks = []
            while k:
                chunk = self.sock.recv(k)
                if not chunk:
                    raise ConnectionError("socket closed")
                chunks.append(chunk)
                k -= len(chunk)
            return b"".join(chunks)

        b1, b2 = recvn(2)
        opcode = b1 & 0x0F
        masked = b2 & 0x80
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", recvn(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", recvn(8))[0]
        mask = recvn(4) if masked else None
        chunks = []
        remaining = length
        while remaining:
            chunk = recvn(min(remaining, 65536))
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:
            raise ConnectionError("client closed")
        if opcode == 0x9:  # ping -> pong
            with self.send_lock:
                self.sock.sendall(b"\x8a\x00")
            return self.recv_json()
        return json.loads(payload.decode("utf-8"))


class ActionHandler:
    """Maps JSON actions from the browser onto RigApp calls."""

    def __init__(self, app: RigApp):
        self.app = app

    def dispatch(self, action: dict) -> dict:
        kind = action.get("type")
        app = self.app
        if kind == "ping":
            return {"type": "state", "state": app.state()}
        if kind == "scrub":
            app.scrub(int(action["frame"]))
        elif kind == "step":
            app.step_frame(int(action["delta"]))
        elif kind == "scenario":
            app.load_scenario(action["name"])
            app.evaluate()
        elif kind == "mode":
            app.set_mode(action["mode"])
            app.evaluate()
        elif kind == "reorder":
            app.reorder(list(action["names"]))
            app.evaluate()
        elif kind == "move":
            app.move_constraint(action["name"], int(action["index"]))
            app.evaluate()
        elif kind == "swap":
            app.swap_constraints(action["a"], action["b"])
            app.evaluate()
        elif kind == "influence":
            app.set_influence(action["name"], float(action["value"]))
            app.evaluate()
        elif kind == "enabled":
            app.set_enabled(action["name"], bool(action["enabled"]))
            app.evaluate()
        elif kind == "nudge_head":
            app.nudge_head(float(action.get("roll", 0.0)),
                           float(action.get("pitch", 0.0)))
        elif kind == "drag_head":
            app.drag_head(
                float(action["x"]), float(action["y"]),
                int(action.get("width", app.camera.width)),
                int(action.get("height", app.camera.height)),
            )
        elif kind == "orbit":
            import math
            app.orbit_camera(math.radians(float(action["az"])),
                             math.radians(float(action["el"])))
        elif kind == "zoom":
            app.zoom_camera(float(action["factor"]))
        elif kind == "save_view":
            app.save_viewpoint(action["name"])
        elif kind == "restore_view":
            app.restore_viewpoint(action["name"])
        elif kind == "recompute_no_cache":
            app.re_evaluate_no_cache()
        elif kind == "flipbook_record":
            result = build_flipbook(app)
            payload = record_result(result)
            payload["cards_svg"] = card_svgs(app, result)
            return {"type": "flipbook", "data": payload}
        elif kind == "flipbook_html":
            result = build_flipbook(app)
            return {"type": "flipbook_html",
                    "html": render_flipbook_html(app, result),
                    "data": record_result(result)}
        elif kind == "reference_check":
            return {"type": "reference", "data": app.reference_check(),
                    "state": app.state()}
        elif kind == "render":
            return {"type": "svg", "svg": app.render_svg(
                title=action.get("title", "")), "state": app.state()}
        else:
            return {"type": "error", "message": f"unknown action {kind!r}"}
        return {"type": "state", "state": app.state()}


def make_http_handler(app: RigApp):
    handler = ActionHandler(app)

    class HttpHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/ws":
                self.handle_ws()
                return
            path = parsed.path
            if path in ("/", "/index.html"):
                return self.serve_file("index.html", "text/html; charset=utf-8")
            if path == "/app.js":
                return self.serve_file("app.js", "application/javascript; charset=utf-8")
            if path == "/style.css":
                return self.serve_file("style.css", "text/css; charset=utf-8")
            self.send_response(404)
            self.end_headers()

        def serve_file(self, name, ctype):
            full = os.path.join(WEB_DIR, name)
            try:
                with open(full, "rb") as fh:
                    body = fh.read()
            except FileNotFoundError:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def handle_ws(self):
            key = self.headers.get("Sec-WebSocket-Key", "")
            ws = WsConnection(self.connection)
            ws.accept_handshake(key)
            ws.send_json({"type": "state", "state": app.state()})
            while True:
                try:
                    action = ws.recv_json()
                    reply = handler.dispatch(action)
                    ws.send_json(reply)
                except (ConnectionError, BrokenPipeError, OSError):
                    break

    return HttpHandler


def serve(host="127.0.0.1", port=8765, open_browser=True):
    app = RigApp()
    app.timeline.apply_frame(1)
    app.evaluate()
    httpd = ThreadingHTTPServer((host, port), make_http_handler(app))
    url = f"http://{host}:{port}/"
    print(f"动作约束栈图形入口已启动: {url}")
    print("按 Ctrl+C 退出。")
    if open_browser:
        _try_open_browser(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
    return httpd


def _try_open_browser(url):
    import shutil
    import subprocess
    for cmd in ("xdg-open", "open"):
        if shutil.which(cmd):
            try:
                subprocess.Popen([cmd, url],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
