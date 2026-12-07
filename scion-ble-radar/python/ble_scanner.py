#!/usr/bin/env python3
"""SCION BLE scanner service using the laptop's Bluetooth adapter."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

from bleak import BleakScanner

PROJECT_DIR = Path(__file__).resolve().parents[1]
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


def load_control() -> dict[str, Any]:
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


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), default=str), encoding="utf-8")
    tmp.replace(path)


def stable_angle(address: str) -> float:
    """Stable ILLUSTRATIVE bearing in degrees (not a measured direction)."""
    digest = hashlib.blake2b(address.encode("utf-8", "replace"), digest_size=8).digest()
    return (int.from_bytes(digest, "big") % 36000) / 100.0


def estimate_distance(rssi: float | None, tx_power: float, path_loss: float) -> float | None:
    if rssi is None or path_loss <= 0:
        return None
    rssi = clamp(rssi, -100.0, -30.0)
    exponent = clamp((tx_power - rssi) / (10.0 * path_loss), -3.0, 2.0)
    return min(10.0**exponent, 999.0)


class DeviceRecord:
    """Thread/loop-owned device state. Never shared across threads."""

    def __init__(self, address: str, name: str | None, now: float, rssi: float | None, adv: dict[str, Any]) -> None:
        self.address = address
        self.name = name or "Unknown Device"
        self.first_seen = now
        self.last_seen = now
        self.observations = 1
        self.samples: list[float] = []
        self.angle = stable_angle(address)
        self.adv_tx_power: int | None = None
        self.service_count = 0
        self.manufacturer_count = 0
        self.add(rssi, adv, now, 5)

    def add(self, rssi: float | None, adv: dict[str, Any], now: float, window: int) -> None:
        self.last_seen = now
        self.observations += 1
        if rssi is not None:
            try:
                value = float(rssi)
                if math.isfinite(value):
                    self.samples.append(clamp(value, -100.0, -30.0))
                    self.samples = self.samples[-max(1, window) :]
            except (TypeError, ValueError):
                pass
        tx = adv.get("tx_power")
        if tx is not None:
            try:
                self.adv_tx_power = int(tx)
            except (TypeError, ValueError):
                pass
        self.service_count = len(adv.get("service_uuids") or [])
        self.manufacturer_count = len(adv.get("manufacturer_data") or {})

    @property
    def rssi(self) -> float | None:
        return sum(self.samples) / len(self.samples) if self.samples else None


class ScannerService:
    def __init__(self) -> None:
        self.devices: dict[str, DeviceRecord] = {}
        self.total_addresses: set[str] = set()
        self.total_observations = 0
        self.state = "STARTING"
        self.error = ""
        self.running_since: float | None = None
        self.uptime_total = 0.0
        self.adapter = "checking"
        self.rssi_window = 5

    def uptime(self) -> float:
        total = self.uptime_total
        if self.running_since is not None:
            total += max(0.0, time.time() - self.running_since)
        return total

    def clear(self) -> None:
        self.devices.clear()
        self.total_addresses.clear()
        self.total_observations = 0

    def on_advertisement(self, device: Any, advertisement: Any) -> None:
        try:
            now = time.time()
            address = str(getattr(device, "address", None) or "UNKNOWN")
            name = getattr(advertisement, "local_name", None) or getattr(device, "name", None)
            if isinstance(name, str) and not name.strip():
                name = None
            adv = {
                "local_name": name,
                "tx_power": getattr(advertisement, "tx_power", None),
                "service_uuids": list(getattr(advertisement, "service_uuids", None) or []),
                "manufacturer_data": dict(getattr(advertisement, "manufacturer_data", None) or {}),
            }
            record = self.devices.get(address)
            if record is None:
                record = DeviceRecord(address, name, now, getattr(advertisement, "rssi", None), adv)
                self.devices[address] = record
            else:
                if name and (record.name == "Unknown Device"):
                    record.name = name
                record.add(
                    getattr(advertisement, "rssi", None),
                    adv,
                    now,
                    self.rssi_window,
                )
            self.total_addresses.add(address)
            self.total_observations += 1
        except Exception:
            # A malformed advertisement must never kill the scan loop.
            return

    def prune(self, now: float, history_window: float) -> None:
        cutoff = now - history_window
        for address, record in list(self.devices.items()):
            if record.last_seen < cutoff:
                del self.devices[address]

    def snapshot(self, cfg: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        self.prune(now, cfg["history_window_s"])
        devices: list[dict[str, Any]] = []
        for record in self.devices.values():
            rssi = record.rssi
            distance = estimate_distance(rssi, cfg["tx_power"], cfg["path_loss"])
            if rssi is None:
                band = "UNKNOWN"
            elif rssi >= cfg["near_threshold"]:
                band = "NEAR"
            elif rssi >= cfg["medium_threshold"]:
                band = "MEDIUM"
            else:
                band = "FAR"
            devices.append(
                {
                    "address": record.address,
                    "name": record.name,
                    "rssi": round(rssi, 1) if rssi is not None else None,
                    "distance": round(distance, 2) if distance is not None else None,
                    "first_seen": round(record.first_seen, 3),
                    "last_seen": round(record.last_seen, 3),
                    "observations": record.observations,
                    "status": band,
                    "active": (now - record.last_seen) <= cfg["active_window_s"],
                    "new": (now - record.first_seen) <= 5.0,
                    "angle": round(record.angle, 2),
                    "adv": {
                        "tx_power": record.adv_tx_power,
                        "service_count": record.service_count,
                        "manufacturer_count": record.manufacturer_count,
                    },
                }
            )
        devices.sort(key=lambda d: (d["rssi"] is None, -(d["rssi"] or -999), d["address"]))
        active = [d for d in devices if d["active"] and d["rssi"] is not None]
        rssis = [d["rssi"] for d in active]
        return {
            "ts": round(now, 3),
            "devices": devices,
            "stats": {
                "active_addresses": len(active),
                "history_addresses": len(devices),
                "total_addresses_session": len(self.total_addresses),
                "total_observations": self.total_observations,
                "named_devices": sum(1 for d in devices if d["name"] != "Unknown Device"),
                "unknown_devices": sum(1 for d in devices if d["name"] == "Unknown Device"),
                "strongest_rssi": round(max(rssis), 1) if rssis else None,
                "average_rssi": round(sum(rssis) / len(rssis), 1) if rssis else None,
            },
            "scanner": {
                "state": self.state,
                "error": self.error,
                "uptime_s": round(self.uptime(), 1),
            },
            "adapter": self.adapter,
            "config": cfg,
        }


async def run() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    service = ScannerService()

    ble_scanner: BleakScanner | None = None
    last_clear = float(load_control()["clear"])
    atomic_write_json(SNAPSHOT_FILE, service.snapshot(load_control()))

    try:
        while True:
            cfg = load_control()
            service.rssi_window = int(cfg["rssi_window"])
            if cfg["clear"] > last_clear:
                service.clear()
                last_clear = cfg["clear"]

            if cfg["running"] and ble_scanner is None:
                try:
                    ble_scanner = BleakScanner(
                        detection_callback=service.on_advertisement,
                        scanning_mode="active",
                    )
                    await ble_scanner.start()
                    service.running_since = time.time()
                    service.state = "RUNNING"
                    service.error = ""
                    service.adapter = "ready"
                except Exception as exc:
                    ble_scanner = None
                    service.state = "ERROR"
                    service.error = str(exc) or exc.__class__.__name__
                    await asyncio.sleep(1.0)
            elif not cfg["running"] and ble_scanner is not None:
                try:
                    await ble_scanner.stop()
                except Exception as exc:
                    service.error = str(exc) or exc.__class__.__name__
                ble_scanner = None
                if service.running_since is not None:
                    service.uptime_total += max(0.0, time.time() - service.running_since)
                    service.running_since = None
                service.state = "STOPPED"
            elif not cfg["running"] and service.state not in ("STOPPED", "ERROR"):
                service.state = "STOPPED"

            atomic_write_json(SNAPSHOT_FILE, service.snapshot(cfg))
            await asyncio.sleep(0.5)
    finally:
        if ble_scanner is not None:
            await ble_scanner.stop()


if __name__ == "__main__":
    asyncio.run(run())
