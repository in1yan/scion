#!/usr/bin/env python3
"""SCION Unified TUI Dashboard backend.

Aggregates BLE Radar (127.0.0.1:7000), Wi-Fi AP Radar (127.0.0.1:8090),
and STM32U585 mmWave LD2410 RPC (/var/run/arduino-router.sock) into a single
JSON API and serves the btop-inspired TUI web interface.
"""

from __future__ import annotations

import json
import os
import select
import socket
import struct
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PORT = int(os.environ.get("UNIFIED_PORT", "8000"))
BLE_URL = os.environ.get("BLE_URL", "http://127.0.0.1:7000").rstrip("/")
WIFI_URL = os.environ.get("WIFI_URL", "http://127.0.0.1:8090").rstrip("/")
BRIDGE_SOCKET = os.environ.get("BRIDGE_SOCKET", "/var/run/arduino-router.sock")
HTML_PATH = Path(__file__).resolve().parent / "index.html"

_POOL = ThreadPoolExecutor(max_workers=6)


# ============================================================
# Minimal MessagePack RPC for arduino-router Unix socket
# ============================================================
def _mp_encode(obj: Any) -> bytes:
    if obj is None:
        return b"\xc0"
    if isinstance(obj, bool):
        return b"\xc3" if obj else b"\xc2"
    if isinstance(obj, int):
        if 0 <= obj <= 0x7F:
            return bytes([obj])
        if -32 <= obj < 0:
            return bytes([obj & 0xFF])
        if 0x80 <= obj <= 0xFF:
            return b"\xcc" + bytes([obj])
        if 0x100 <= obj <= 0xFFFF:
            return b"\xcd" + struct.pack(">H", obj)
        return b"\xce" + struct.pack(">I", obj)
    if isinstance(obj, str):
        data = obj.encode("utf-8")
        n = len(data)
        if n <= 0x1F:
            return bytes([0xA0 | n]) + data
        if n <= 0xFF:
            return b"\xd9" + bytes([n]) + data
        return b"\xda" + struct.pack(">H", n) + data
    if isinstance(obj, (list, tuple)):
        n = len(obj)
        head = bytes([0x90 | n]) if n <= 0x0F else b"\xdc" + struct.pack(">H", n)
        return head + b"".join(_mp_encode(x) for x in obj)
    raise TypeError(f"Unsupported type: {type(obj)}")


def _mp_decode(data: bytes, pos: int = 0) -> tuple[Any, int]:
    b = data[pos]
    pos += 1
    if b <= 0x7F:
        return b, pos
    if b >= 0xE0:
        return b - 256, pos
    if (b & 0xE0) == 0xA0:
        n = b & 0x1F
        return data[pos:pos + n].decode("utf-8", errors="replace"), pos + n
    if (b & 0xF0) == 0x90:
        n = b & 0x0F
        out = []
        for _ in range(n):
            v, pos = _mp_decode(data, pos)
            out.append(v)
        return out, pos
    if (b & 0xF0) == 0x80:
        n = b & 0x0F
        out_d = {}
        for _ in range(n):
            k, pos = _mp_decode(data, pos)
            v, pos = _mp_decode(data, pos)
            out_d[k] = v
        return out_d, pos
    if b == 0xC0:
        return None, pos
    if b == 0xC2:
        return False, pos
    if b == 0xC3:
        return True, pos
    if b == 0xCC:
        return data[pos], pos + 1
    if b == 0xCD:
        return struct.unpack(">H", data[pos:pos + 2])[0], pos + 2
    if b == 0xCE:
        return struct.unpack(">I", data[pos:pos + 4])[0], pos + 4
    if b == 0xCB:
        return struct.unpack(">d", data[pos:pos + 8])[0], pos + 8
    if b == 0xD9:
        n = data[pos]
        pos += 1
        return data[pos:pos + n].decode("utf-8", errors="replace"), pos + n
    if b == 0xDA:
        n = struct.unpack(">H", data[pos:pos + 2])[0]
        pos += 2
        return data[pos:pos + n].decode("utf-8", errors="replace"), pos + n
    if b == 0xDC:
        n = struct.unpack(">H", data[pos:pos + 2])[0]
        pos += 2
        out = []
        for _ in range(n):
            v, pos = _mp_decode(data, pos)
            out.append(v)
        return out, pos
    raise ValueError(f"Unsupported msgpack byte: 0x{b:02x}")


def _fetch_mmwave(timeout: float = 1.0) -> tuple[dict | None, str | None]:
    if not os.path.exists(BRIDGE_SOCKET):
        return None, "bridge socket missing"
    packed = _mp_encode([0, 1, "getRadar", []])
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(BRIDGE_SOCKET)
            s.sendall(packed)
            s.setblocking(False)
            buf = b""
            polls = 0
            while polls < 20:
                ready = select.select([s], [], [], 0.01)
                if ready[0]:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    polls = 0
                else:
                    polls += 1
        if not buf:
            return None, "empty rpc response"
        msg, _ = _mp_decode(buf)
        if isinstance(msg, list) and len(msg) >= 4:
            if msg[2] is not None:
                return None, str(msg[2])
            res = msg[3]
        else:
            res = msg
        if isinstance(res, str):
            res = json.loads(res)
        if isinstance(res, dict):
            return res, None
        return None, "unexpected rpc payload"
    except Exception as exc:
        return None, str(exc)


def _fetch_json(url: str, method: str = "GET", timeout: float = 1.5) -> tuple[dict | None, str | None]:
    req = urllib.request.Request(url, method=method)
    if method == "POST":
        req.add_header("Content-Length", "0")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.URLError as exc:
        return None, str(exc.reason)
    except Exception as exc:  # pragma: no cover - defensive
        return None, str(exc)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, HTML_PATH.read_bytes(), "text/html; charset=utf-8")

        if path == "/api/unified":
            ble_fut = _POOL.submit(_fetch_json, f"{BLE_URL}/api/devices")
            wifi_fut = _POOL.submit(_fetch_json, f"{WIFI_URL}/data")
            mm_fut = _POOL.submit(_fetch_mmwave)
            ble_data, ble_err = ble_fut.result()
            wifi_data, wifi_err = wifi_fut.result()
            mm_data, mm_err = mm_fut.result()
            payload = {
                "ts": time.time(),
                "ble": {"ok": ble_data is not None, "error": ble_err, "data": ble_data},
                "wifi": {"ok": wifi_data is not None, "error": wifi_err, "data": wifi_data},
                "mmwave": {"ok": mm_data is not None, "error": mm_err, "data": mm_data},
            }
            return self._send(200, json.dumps(payload).encode("utf-8"), "application/json")

        self._send(404, b'{"error":"not found"}', "application/json")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        routes = {
            "/api/ble/start": f"{BLE_URL}/api/scan/start",
            "/api/ble/stop": f"{BLE_URL}/api/scan/stop",
            "/api/ble/clear": f"{BLE_URL}/api/history/clear",
        }
        target = routes.get(path)
        if not target:
            return self._send(404, b'{"error":"not found"}', "application/json")
        data, err = _fetch_json(target, method="POST", timeout=2.0)
        if err:
            return self._send(502, json.dumps({"ok": False, "error": err}).encode("utf-8"), "application/json")
        return self._send(200, json.dumps(data or {"ok": True}).encode("utf-8"), "application/json")


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
    print(f"SCION Unified TUI Dashboard listening on http://127.0.0.1:{PORT}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
