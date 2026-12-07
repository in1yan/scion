# SCION BLE Radar

A standalone Python Bluetooth Low Energy (BLE) radar dashboard. It scans for
nearby BLE advertisements using your laptop's Bluetooth adapter and serves the
dashboard locally at `http://localhost:7000`. Arduino hardware and Arduino App
Lab are not required.

This project is a **device-proximity visualization**, not a people-counting or
direction-finding system.

## Requirements

- Python 3.10 or newer.
- A Bluetooth adapter with BLE support, enabled on the laptop.
- Windows, macOS, or Linux. The operating system may ask you to allow Bluetooth
  or location access for scanning.

## Run on Windows

Open PowerShell in the project folder and run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m python.main
```

If PowerShell blocks virtual-environment activation, run the app with the venv
interpreter directly instead:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m python.main
```

Then open `http://localhost:7000`. Stop the server with **Ctrl+C**.

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m python.main
```

On Linux, BLE scanning requires BlueZ and permission to access the Bluetooth
adapter. No Arduino containers or D-Bus mount configuration is used by this
standalone application.

## Architecture

| Component | Purpose |
| --- | --- |
| `python/main.py` | Hosts the local API and serves the dashboard |
| `python/ble_scanner.py` | Scans BLE advertisements with Bleak |
| `assets/` | HTML, CSS, and JavaScript dashboard |
| `requirements.txt` | Python runtime dependencies |

The scanner and dashboard run together in one Python process. Runtime state is
stored in `data/ble_snapshot.json` and `data/ble_control.json`; the dashboard
polls the API every 500 ms. Set `SCION_DATA_DIR` to use a different data folder.

Scanning does not pair with or connect to devices. It listens for BLE
advertisements in active scanning mode, which may request additional
advertisement data when supported.

## Dashboard controls

- **Start / Stop Scanning**: enable or disable BLE discovery.
- **Clear History**: reset the current session's device history.
- **Pause Radar**: freeze only the visual sweep animation.
- **TX Power**: set the expected RSSI at 1 metre.
- **Path-Loss N**: tune the indoor path-loss model.
- **Range**: set the outer radar ring in metres.
- **Calibrate TX**: derive TX power from a known distance and measured RSSI.

The RSSI window and active/history durations can also be configured from the
dashboard API.

## API summary

- `GET /api/devices` - latest devices and scanner snapshot.
- `GET /api/status` - scanner state, adapter state, statistics, and configuration.
- `POST /api/scan/start` - start scanning.
- `POST /api/scan/stop` - stop scanning.
- `POST /api/history/clear` - clear historical observations.
- `POST /api/config` - update the RSSI and history settings.
- `POST /api/calibrate` - calculate TX power from known-distance measurements.

## Measurement limitations

- One receiver measures RSSI, not direction or true position.
- Dot bearings are deterministic, illustrative hashes of the BLE address.
- Distance uses the log-distance path-loss equation. Furniture, people,
  reflections, antenna orientation, and transmit power affect the result.
- BLE devices can rotate addresses. The address count is **not** a person
  count and is not a stable identity.
- The dashboard shows observations, not verified occupancy or intent.

## Troubleshooting

- If the scanner reports an error or the adapter is off, enable Bluetooth and
  allow the app's Bluetooth/location permissions. On Linux, also check BlueZ
  permissions.
- If no devices appear, confirm that nearby BLE devices are advertising.
- If every distance appears the same or too large, calibrate TX power at a
  known distance and adjust the path-loss exponent.
- If old devices remain visible, reduce the history window or use
  **Clear History**.
