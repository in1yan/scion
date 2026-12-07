# SCION Wi-Fi Hotspot and Presence Tools

This project contains command-line and browser tools that use Wi-Fi RSSI and
optional 802.11 monitoring to detect environmental change or visualize nearby
access points.

Wi-Fi RSSI is not a people sensor: it changes with the position of devices,
walls, furniture, transmit power, and network traffic. Always calibrate and
expect false positives.

## Tools

| File | Purpose |
| --- | --- |
| `rssi_demo.py` | Live RSSI presence dashboard with empty-room calibration |
| `scan_nearby.py` | Text table for nearby access points, RSSI, quality, and estimated distance |
| `radar_ui.py` | Browser canvas radar for nearby access points |
| `enhanced_presence.py` | Multi-metric gradient and ML-assisted presence detector |
| `rssi_capture.py` | Guided labelled Wi-Fi RSSI capture to CSV |
| `rssi_ml.py` | Random Forest classifier for offline RSSI training |
| `monitor_presence.py` | Root-level monitor-mode capture of 802.11 activity |
| `decision_engine.py` | Fusion engine for Wi-Fi, monitor, and optional MCU bridge inputs |
| `bridge_client.py` | MessagePack RPC client for the Arduino UNO Q router |

## Requirements

- Python 3.10 or newer.
- A Linux Wi-Fi interface for UNO Q monitoring, or macOS for `rssi_demo.py`.
- Linux tools as needed: `iw`, `nmcli`, `ip`, `ping`, and
  `wpa_supplicant`.
- Optional scikit-learn and joblib for ML mode.

Install optional ML dependencies on Debian/Linux:

```bash
sudo apt install python3-sklearn python3-joblib
```

## Live RSSI dashboard

Run from this project folder:

```bash
# Arduino UNO Q or Linux
python3 rssi_demo.py --source linux

# macOS using CoreWLAN
python3 rssi_demo.py --source macos

# Synthetic RSSI, for UI testing
python3 rssi_demo.py --source sim
```

Open `http://<board-or-host-ip>:8080/`.

Useful options:

```text
--th 0       Automatic threshold (default)
--cal-s 15   Empty-room calibration duration
--warmup-s 5 Warm-up duration
--rate 20    Sampling target
--no-traffic Disable optional gateway traffic generation
```

For a clean calibration, keep people out of the radio path and leave the room
unchanged during calibration. Run it again after moving the board or access
point.

## Nearby AP scanner

```bash
python3 scan_nearby.py
python3 scan_nearby.py --once
python3 scan_nearby.py --ping --sort signal
python3 scan_nearby.py --reference-rssi -40 --path-loss-exponent 2.8
```

The distance is calculated from RSSI using a path-loss model. The default
reference and exponent are assumptions, not a measured rangefinder.

## Wi-Fi browser radar

```bash
python3 radar_ui.py --port 8090
```

Open `http://<board-or-host-ip>:8090/`.

The radar angle is a stable hash of the access-point BSSID. It is not a
physical bearing. Only distance can be approximated from RSSI.

## Enhanced presence and ML

Quick room calibration and analysis:

```bash
python3 enhanced_presence.py --mode quick --seconds 30
```

Additional modes:

```bash
python3 enhanced_presence.py --mode baseline --seconds 30
python3 enhanced_presence.py --mode movement --seconds 30
python3 enhanced_presence.py --mode analyze
python3 enhanced_presence.py --mode monitor --use-ml
```

The baseline/movement JSON files are written next to this project. Train and
load the optional classifier with:

```bash
python3 rssi_ml.py --train <baseline.json> <movement.json> --save rssi_model.joblib
python3 rssi_ml.py --load rssi_model.joblib
```

## Labelled capture

```bash
python3 rssi_capture.py
```

Follow the prompts for still and moving phases. The script writes
`/tmp/rssi_capture.csv` with `t,rssi,label` columns. Use the output to inspect
room noise and tune detector thresholds.

## Monitor mode

Monitor-mode capture requires a compatible adapter and elevated privileges:

```bash
sudo python3 monitor_presence.py --setup
sudo python3 monitor_presence.py --capture 5
sudo python3 monitor_presence.py --daemon
sudo python3 monitor_presence.py --teardown
```

The default monitor interface is `mon0`. This mode counts raw 802.11 frames and
advertising activity; MAC counts are observations, not a people count.

## MCU bridge and decision engine

The orchestrator combines RSSI/gradient metrics, optional monitor-mode activity,
and STM32 sensor readings exposed through `arduino-router`.

```bash
python3 bridge_client.py --ping
python3 bridge_client.py --get-sensors
python3 bridge_client.py --set-relay 1

python3 decision_engine.py --dry-run
python3 decision_engine.py
```

Actuation may require hardware wiring and a working `arduino-router` socket.
Use `--dry-run` before changing relay or LED behavior.

## Privacy and limitations

- Do not treat RSSI spikes or MAC addresses as verified human presence.
- Wi-Fi MACs may be randomized and monitor-mode observations are
  transient.
- Monitor mode can reveal nearby radio activity; run it only with consent and
  disable it when not needed.
- Calibrate again in each room and after changing board placement.

See the repository-level overview: [../README.md](../README.md).
