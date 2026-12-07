#!/usr/bin/env python3
"""radar_ui.py: live Wi-Fi radar screen for nearby access points.

Scans the air with the same wpa_supplicant / nmcli backends as scan_nearby.py
and serves a canvas-based radar at http://<this-host-ip>:8090/.

Each AP is drawn as a blip at its estimated distance (radial position). A
single Wi-Fi radio can measure range but not direction, so the *angle* is a
stable hash of the BSSID: it keeps each AP in a consistent place so you can
watch it move in/out, but it is NOT a real bearing. The UI says so too.

Usage:
    python3 -m rssi.radar_ui                  # from the repository root
    python3 radar_ui.py --port 8090           # from inside rssi/
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # works both as `python3 -m rssi.radar_ui` and `python3 radar_ui.py`
    from .scan_nearby import (
        WpaCtrl,
        current_rssi,
        detect_gateway,
        detect_wifi_iface,
        estimate_distance,
        scan_nmcli,
        scan_wpa,
    )
except ImportError:  # pragma: no cover - exercised only when run as a script
    from scan_nearby import (  # type: ignore[no-redef]
        WpaCtrl,
        current_rssi,
        detect_gateway,
        detect_wifi_iface,
        estimate_distance,
        scan_nmcli,
        scan_wpa,
    )

HERE = Path(__file__).resolve().parent
RADAR_HTML = HERE / "radar.html"
DEFAULT_PORT = 8090

_state_lock = threading.Lock()
_state: dict = {
    "ts": 0.0,
    "source": "starting",
    "iface": "",
    "ref_rssi": -40.0,
    "exponent": 2.8,
    "max_range": 30.0,
    "aps": [],
    "error": None,
}
_history: dict[str, deque[tuple[float, float]]] = {}


def _stable_angle(bssid: str) -> float:
    """Repeatable pseudo-bearing from the BSSID (illustrative, not measured)."""
    digest = hashlib.sha256(bssid.encode()).digest()
    return (int.from_bytes(digest[:4], "big") / 2**32) * 2 * math.pi


def _scan_worker(iface: str, scan_s: float, ref_rssi: float, exponent: float,
                 max_range: float, history_n: int) -> None:
    ctrl: WpaCtrl | None = None
    source = "nmcli"
    try:
        ctrl = WpaCtrl(iface)
        source = f"wpa_supplicant({iface})"
    except OSError:
        ctrl = None
        if not shutil.which("nmcli"):
            with _state_lock:
                _state["error"] = "no wpa_supplicant socket and no nmcli available"
            return

    try:
        while True:
            try:
                aps, current = scan_wpa(ctrl) if ctrl else scan_nmcli()
                if ctrl and current in aps:
                    rssi = current_rssi(ctrl)
                    if rssi is not None:
                        aps[current].rssi = rssi
            except Exception as exc:  # keep the radar alive across scan hiccups
                with _state_lock:
                    _state["error"] = str(exc)
                time.sleep(scan_s)
                continue

            now = time.time()
            rows: list[dict] = []
            for bssid, ap in aps.items():
                distance = estimate_distance(ap.rssi, ref_rssi, exponent)
                hist = _history.setdefault(bssid, deque(maxlen=history_n))
                hist.append((now, distance))
                change = distance - hist[0][1]
                if change < -0.4:
                    trend = "approaching"
                elif change > 0.4:
                    trend = "receding"
                else:
                    trend = "stable"
                rows.append({
                    "bssid": bssid,
                    "ssid": ap.ssid,
                    "channel": ap.channel,
                    "rssi": ap.rssi,
                    "distance": round(distance, 2),
                    "quality": max(0, min(100, round((ap.rssi + 90) / 60 * 100))),
                    "security": ap.security,
                    "connected": bssid == current,
                    "angle": round(_stable_angle(bssid), 5),
                    "trend": trend,
                    "in_range": distance <= max_range,
                })
            rows.sort(key=lambda row: row["distance"])

            with _state_lock:
                _state.update(
                    ts=now,
                    source=source,
                    iface=iface,
                    ref_rssi=ref_rssi,
                    exponent=exponent,
                    max_range=max_range,
                    aps=rows,
                    error=None,
                )
                _state["history"] = {
                    bssid: [[round(t, 1), round(d, 2)] for t, d in hist]
                    for bssid, hist in _history.items()
                }
            time.sleep(scan_s)
    finally:
        if ctrl:
            ctrl.close()


class _RadarHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        return

    def _send(self, body: bytes, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(RADAR_HTML.read_bytes(), "text/html; charset=utf-8")
        if path == "/data":
            with _state_lock:
                snapshot = json.dumps(_state).encode("utf-8")
            return self._send(snapshot, "application/json")
        self.send_response(404)
        self.end_headers()


def main() -> None:
    ap = argparse.ArgumentParser(description="Live Wi-Fi radar screen (UNO Q / Linux)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"HTTP port (default: {DEFAULT_PORT})")
    ap.add_argument("--iface", default=None, help="Wi-Fi interface (default: autodetect)")
    ap.add_argument("--scan-s", type=float, default=2.0,
                    help="Seconds between scans (default: 2)")
    ap.add_argument("--reference-rssi", type=float, default=-40.0,
                    help="Assumed RSSI at 1 m in dBm (default: -40)")
    ap.add_argument("--path-loss-exponent", type=float, default=2.8,
                    help="Path-loss exponent (default: 2.8)")
    ap.add_argument("--max-range", type=float, default=30.0,
                    help="Outer radar ring in metres (default: 30)")
    ap.add_argument("--history", type=int, default=40,
                    help="Distance samples kept per AP for trails (default: 40)")
    ap.add_argument("--ping", action="store_true",
                    help="Warn at startup if no default gateway is present")
    args = ap.parse_args()

    iface = args.iface or detect_wifi_iface() or "wlan0"
    if args.ping and not detect_gateway():
        print("warning: no default gateway found", flush=True)

    threading.Thread(
        target=_scan_worker,
        args=(iface, max(0.2, args.scan_s), args.reference_rssi,
              args.path_loss_exponent, args.max_range, args.history),
        daemon=True,
    ).start()

    server = ThreadingHTTPServer(("0.0.0.0", args.port), _RadarHandler)
    print(f"\n  Wi-Fi radar:  http://localhost:{args.port}/  (or http://<this-host-ip>:{args.port}/)", flush=True)
    print(f"  Interface:    {iface}   Scan every {args.scan_s:g}s   Ctrl+C to quit.\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Radar stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
