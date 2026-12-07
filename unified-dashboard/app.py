#!/usr/bin/env python3
"""SCION Unified TUI Dashboard backend.

Aggregates BLE Radar (127.0.0.1:7000) and Wi-Fi AP Radar (127.0.0.1:8090)
into a single JSON API and serves the btop-inspired TUI web interface.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("UNIFIED_PORT", "8000"))
BLE_URL = os.environ.get("BLE_URL", "http://127.0.0.1:7000").rstrip("/")
WIFI_URL = os.environ.get("WIFI_URL", "http://127.0.0.1:8090").rstrip("/")
HTML_PATH = Path(__file__).resolve().parent / "index.html"

_POOL = ThreadPoolExecutor(max_workers=4)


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
            ble_data, ble_err = ble_fut.result()
            wifi_data, wifi_err = wifi_fut.result()
            payload = {
                "ts": time.time(),
                "ble": {"ok": ble_data is not None, "error": ble_err, "data": ble_data},
                "wifi": {"ok": wifi_data is not None, "error": wifi_err, "data": wifi_data},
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
