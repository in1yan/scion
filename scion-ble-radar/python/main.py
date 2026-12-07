# SPDX-FileCopyrightText: Copyright (C) Arduino s.r.l. and/or its affiliated companies
#
# SPDX-License-Identifier: MPL-2.0

"""SCION BLE Radar - standalone laptop dashboard at http://localhost:7000.

The local FastAPI server hosts the dashboard and runs the BLE scanner as a
background task. No Arduino App Lab, external display, or X server is needed.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator

import uvicorn
from fastapi import Body, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .ble_scanner import run as run_scanner

PROJECT_DIR = Path(__file__).resolve().parents[1]
ASSETS_DIR = PROJECT_DIR / "assets"
DATA_DIR = Path(os.environ.get("SCION_DATA_DIR", str(PROJECT_DIR / "data")))
CONTROL_FILE = DATA_DIR / "ble_control.json"
SNAPSHOT_FILE = DATA_DIR / "ble_snapshot.json"

DEFAULT_CONTROL: dict[str, Any] = {
    "running": True,
    "clear": 0,
    "tx_power": -59.0,
    "path_loss": 2.5,
    "radar_range_m": 30.0,
    "near_threshold": -50.0,
    "medium_threshold": -70.0,
    "active_window_s": 10.0,
    "history_window_s": 60.0,
    "rssi_window": 5,
}


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def number(value: Any, low: float, high: float, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(result):
        return default
    return clamp(result, low, high)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def read_control() -> dict[str, Any]:
    data: dict[str, Any] = {}
    try:
        loaded = json.loads(CONTROL_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, json.JSONDecodeError):
        pass

    cfg = dict(DEFAULT_CONTROL)
    cfg.update({key: data[key] for key in DEFAULT_CONTROL if key in data})
    cfg["running"] = bool(cfg["running"])
    cfg["clear"] = number(cfg["clear"], 0, 1e18, 0)
    cfg["tx_power"] = number(cfg["tx_power"], -120, -20, -59)
    cfg["path_loss"] = number(cfg["path_loss"], 1, 5, 2.5)
    cfg["radar_range_m"] = number(cfg["radar_range_m"], 5, 200, 30)
    cfg["near_threshold"] = number(cfg["near_threshold"], -80, -30, -50)
    cfg["medium_threshold"] = number(cfg["medium_threshold"], -100, cfg["near_threshold"], -70)
    cfg["active_window_s"] = number(cfg["active_window_s"], 1, 120, 10)
    cfg["history_window_s"] = number(
        cfg["history_window_s"], cfg["active_window_s"], 600, 60
    )
    cfg["rssi_window"] = int(number(cfg["rssi_window"], 1, 30, 5))
    return cfg


def update_control(values: dict[str, Any]) -> dict[str, Any]:
    cfg = read_control()
    cfg.update(values)
    atomic_write_json(CONTROL_FILE, cfg)
    return cfg


def read_snapshot() -> dict[str, Any]:
    cfg = read_control()
    try:
        payload = json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("not an object")
    except (OSError, json.JSONDecodeError, ValueError):
        payload = {}

    payload.setdefault("devices", [])
    payload.setdefault("stats", {})
    payload.setdefault(
        "scanner", {"state": "STARTING", "error": "", "uptime_s": 0}
    )
    payload.setdefault("adapter", "checking")
    payload.setdefault("ts", time.time())
    payload["config"] = cfg
    return payload


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not CONTROL_FILE.exists():
        atomic_write_json(CONTROL_FILE, dict(DEFAULT_CONTROL))
    scanner_task = asyncio.create_task(run_scanner())
    try:
        yield
    finally:
        scanner_task.cancel()
        try:
            await scanner_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="SCION BLE Radar", lifespan=lifespan)
app.mount("/css", StaticFiles(directory=ASSETS_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=ASSETS_DIR / "js"), name="js")


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(ASSETS_DIR / "index.html")


@app.get("/api/devices")
def api_devices() -> dict[str, Any]:
    return read_snapshot()


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    payload = read_snapshot()
    return {
        "ok": True,
        "scanner": payload["scanner"],
        "adapter": payload["adapter"],
        "stats": payload["stats"],
        "config": payload["config"],
        "ts": payload["ts"],
    }


@app.post("/api/scan/start")
def api_scan_start() -> dict[str, Any]:
    update_control({"running": True})
    return {"ok": True, "scanner": read_snapshot()["scanner"]}


@app.post("/api/scan/stop")
def api_scan_stop() -> dict[str, Any]:
    update_control({"running": False})
    return {"ok": True, "scanner": read_snapshot()["scanner"]}


@app.post("/api/history/clear")
def api_history_clear() -> dict[str, Any]:
    update_control({"clear": time.time()})
    return {"ok": True, "stats": read_snapshot()["stats"]}


@app.post("/api/config")
def api_config(body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    body = body or {}
    allowed = (
        "tx_power", "path_loss", "radar_range_m", "near_threshold",
        "medium_threshold", "active_window_s", "history_window_s", "rssi_window",
    )
    values = {key: body[key] for key in allowed if key in body}
    if not values:
        return {"error": "no configurable fields supplied"}
    cfg = update_control(values)
    return {"ok": True, "config": cfg}


@app.post("/api/calibrate")
def api_calibrate(body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    body = body or {}
    tx: float | None = None
    try:
        distance = float(body.get("known_distance_m"))
        rssi = float(body.get("measured_rssi"))
        cfg = read_control()
        path_loss = float(cfg["path_loss"])
        if distance > 0 and math.isfinite(distance) and math.isfinite(rssi) and path_loss > 0:
            tx = rssi + 10.0 * path_loss * math.log10(distance)
    except (TypeError, ValueError):
        tx = None
    if tx is None:
        return {"error": "known_distance_m must be > 0 and RSSI must be numeric"}
    cfg = update_control({"tx_power": tx})
    return {"ok": True, "config": cfg}


if __name__ == "__main__":
    print("SCION BLE Radar dashboard: http://localhost:7000")
    uvicorn.run(app, host="127.0.0.1", port=7000)
