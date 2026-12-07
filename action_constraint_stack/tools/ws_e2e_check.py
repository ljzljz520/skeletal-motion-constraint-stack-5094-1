"""End-to-end check of the hand-rolled WebSocket using only the stdlib."""
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from acs.main import main

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_connect(port):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        resp += sock.recv(1024)
    assert b"101 Switching Protocols" in resp, resp
    # Any bytes beyond the handshake headers belong to the first WS frame.
    leftover = resp.split(b"\r\n\r\n", 1)[1]
    return sock, leftover


def ws_send(sock, obj):
    data = json.dumps(obj).encode()
    frame = bytearray([0x81])
    n = len(data)
    if n < 126:
        frame.append(0x80 | n)
    elif n < 65536:
        frame.append(0x80 | 126)
        frame.extend(struct.pack(">H", n))
    else:
        frame.append(0x80 | 127)
        frame.extend(struct.pack(">Q", n))
    mask = os.urandom(4)
    frame.extend(mask)
    frame.extend(bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
    sock.sendall(bytes(frame))


_BUFFER = {}


def recvn(sock, k):
    buf = _BUFFER.setdefault(id(sock), b"")
    while len(buf) < k:
        chunk = sock.recv(65536)
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    out, buf = buf[:k], buf[k:]
    _BUFFER[id(sock)] = buf
    return out


def ws_recv(sock):
    frames = []
    while True:
        b1, b2 = recvn(sock, 2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", recvn(sock, 2))[0]
        elif n == 127:
            n = struct.unpack(">Q", recvn(sock, 8))[0]
        mask = recvn(sock, 4) if masked else None
        payload = recvn(sock, n)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        frames.append(payload)
        if opcode != 0x0:  # final frame of a message
            break
    return json.loads(b"".join(frames).decode())


def run():
    port = 8801
    threading.Thread(
        target=main,
        kwargs={"argv": ["--no-browser", "--port", str(port)]},
        daemon=True,
    ).start()
    time.sleep(1.0)

    sock, leftover = ws_connect(port)
    if leftover:
        _BUFFER[id(sock)] = leftover
    initial = ws_recv(sock)
    assert initial["type"] == "state"
    assert len(initial["state"]["constraints"]) == 6
    assert initial["state"]["svg"].startswith("<svg")
    print("initial state ok; constraints:",
          [c["name"] for c in initial["state"]["constraints"]])

    # switch to ring scenario and confirm pre-write cycle localisation
    ws_send(sock, {"type": "scenario", "name": "mutual_aim"})
    msg = ws_recv(sock)
    st = msg["state"]
    assert st["cycles"], "cycle expected"
    assert st["report"]["ok"] is False
    print("ring located via ws:", st["cycles"])

    # soft break: switch scenario, set mode, then evaluate
    ws_send(sock, {"type": "scenario", "name": "mutual_aim_soft"})
    ws_recv(sock)
    ws_send(sock, {"type": "mode", "mode": "soft"})
    msg = ws_recv(sock)
    assert msg["state"]["report"]["ok"], msg["state"]["report"].get("message")
    print("soft break via ws ok:",
          [d["constraint"] for d in msg["state"]["report"]["disconnected"]])

    # reverse scrub produces a miss
    ws_send(sock, {"type": "scenario", "name": "same_bone"})
    ws_recv(sock)
    ws_send(sock, {"type": "mode", "mode": "strict"})
    ws_recv(sock)
    ws_send(sock, {"type": "scrub", "frame": 3})
    ws_recv(sock)
    ws_send(sock, {"type": "scrub", "frame": 2})
    msg = ws_recv(sock)
    assert msg["state"]["report"]["scrub_direction"] == "reverse"
    print("reverse scrub direction ok:",
          msg["state"]["report"]["scrub_direction"])

    # reorder via move
    order_before = [c["name"] for c in msg["state"]["constraints"]]
    ws_send(sock, {"type": "move", "name": "head_bend_limit", "index": 0})
    msg = ws_recv(sock)
    order_after = [c["name"] for c in msg["state"]["constraints"]]
    assert order_after[0] == "head_bend_limit"
    assert order_after != order_before
    print("reorder ok:", order_after)

    # viewpoint round trip
    ws_send(sock, {"type": "save_view", "name": "custom_view"})
    ws_recv(sock)
    ws_send(sock, {"type": "orbit", "az": 40, "el": 10})
    ws_recv(sock)
    ws_send(sock, {"type": "restore_view", "name": "custom_view"})
    msg = ws_recv(sock)
    assert "custom_view" in msg["state"]["viewpoints"]
    print("viewpoint save/restore ok")

    # oracle reference check over the wire
    ws_send(sock, {"type": "reference_check"})
    msg = ws_recv(sock)
    assert msg["type"] == "reference"
    assert msg["data"]["matches_evaluator"]
    print("oracle check over ws ok, write order:",
          msg["data"]["write_order"])

    sock.close()
    print("WS E2E ALL OK")


if __name__ == "__main__":
    run()
