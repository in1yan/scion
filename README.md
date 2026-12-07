# SCION Wireless Detection Projects

This repository contains two Arduino UNO Q demonstrations that inspect nearby
wireless activity:

- **[BLE Radar](scion-ble-radar/README.md)** discovers Bluetooth Low Energy
  advertisements and shows them in a browser dashboard.
- **[Wi-Fi Hotspot Tools](scion-for-hotspot/README.md)** analyzes the connected
  Wi-Fi link and nearby access points, with optional presence detection.

These projects use separate wireless technologies and should not be used
interchangeably.

## BLE vs. Wi-Fi hotspot mode

| | BLE radar | Wi-Fi hotspot tools |
| --- | --- | --- |
| Protocol | Bluetooth Low Energy advertising | 802.11 Wi-Fi |
| Typical target | Phones, tags, trackers, sensors | Access points and the current Wi-Fi link |
| Receiver | Built-in Bluetooth adapter | Wi-Fi interface |
| Main output | Nearby BLE devices and RSSI | AP RSSI, link quality, approximate range, presence |
| Direction | Not measured | Not measured |
| Requires pairing | No, for passive advertising; this project does not connect | No pairing |
| Root/privileged mode | Not normally required with the configured App Brick | Some monitor-mode features require root |

### BLE

BLE devices periodically transmit advertising packets containing a device
address, optional name, RSSI, and other advertisement fields. The BLE radar
uses BlueZ/Bleak to receive these packets and publishes a snapshot to a shared
JSON file. A FastAPI/Python app exposes that snapshot to the browser.

BLE addresses may be randomized and change over time. RSSI varies with antenna
orientation, walls, transmit power, and interference. Therefore:

- dots and addresses are device observations, not verified people;
- a stable dot position is only an illustrative angle, not a real bearing;
- distance is an estimate, not a measured range;
- the application does not pair with, identify, track across accounts, or
  connect to discovered devices.

### Wi-Fi hotspot

The hotspot tools inspect the board's existing Wi-Fi link or scan nearby access
points. RSSI (signal strength in dBm) can change when a person or object moves
through the radio path. The repository includes:

- live RSSI presence detection and a dashboard;
- a text scanner and browser radar for nearby access points;
- labelled data capture and an optional Random Forest classifier;
- monitor-mode frame capture;
- an orchestrator that can fuse Wi-Fi metrics with MCU/bridge sensors.

This is environmental sensing, not identity or person counting. RSSI is noisy,
and activity from radios or network traffic can cause false positives.

## Hardware and software

- Arduino UNO Q for the integrated demos.
- Wi-Fi and/or Bluetooth support provided by the board.
- Linux tools such as `iw`, `nmcli`, `ping`, or `wpa_supplicant`, depending on
  the selected script.
- Python 3.10 or newer is recommended.
- Optional: scikit-learn/joblib for ML training.

Always calibrate the room while it is empty before interpreting presence
results. Recalibrate after moving the board or changing the environment.

## Privacy and safety

Keep demonstrations local and obtain consent before capturing nearby radio
signals. Do not use MAC addresses or device observations for identification,
covert tracking, access control, or surveillance. For a display or demo,
aggregate or anonymize results and stop collection when it is not needed.

## Project documentation

- [BLE Radar README](scion-ble-radar/README.md)
- [Wi-Fi/Hotspot README](scion-for-hotspot/README.md)
