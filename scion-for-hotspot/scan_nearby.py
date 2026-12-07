#!/usr/bin/env python3
"""scan_nearby.py: live Wi-Fi scanner with RSSI and approximate distance.

Prints a table every --interval seconds with each access point in range:
SSID, BSSID, channel, signal (dBm), link quality and estimated distance.

Distance comes from the log-distance path-loss model:

    d = 10 ** ((rssi_at_1m - rssi) / (10 * n))

`rssi_at_1m` is the signal the AP would produce at one metre and `n` is the
path-loss exponent. Both depend on the AP's transmit power and on the room
(walls, furniture, people, antenna), so the distance is indicative only --
it is not a rangefinder. Tune the two values with --reference-rssi and
--path-loss-exponent once you know what the real distances look like.

On the UNO Q this reads the wpa_supplicant control socket directly, so no
`iw` or `wpa_cli` is needed (neither is installed on this board). If that
socket is unavailable it falls back to `nmcli`, converting its signal
percentage to dBm with the usual dBm = percent / 2 - 100 approximation.

Usage (from the repository root, or `python3 scan_nearby.py` from inside rssi/):
    python3 -m rssi.scan_nearby                     # refresh every second
    python3 -m rssi.scan_nearby --once              # single scan and exit
    python3 -m rssi.scan_nearby --interval 0.5 --scan-s 2
    python3 -m rssi.scan_nearby --reference-rssi -38 --path-loss-exponent 3.2
    python3 -m rssi.scan_nearby --ping              # add ICMP RTT to the gateway
    python3 -m rssi.scan_nearby --clear             # repaint instead of scrolling
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass


def detect_wifi_iface() -> str | None:
    """First Wi-Fi interface (wlan0, wlp*, wlx*) on Linux."""
    try:
        for entry in sorted(os.listdir("/sys/class/net")):
            if re.match(r"^(wlan|wlx|wlp)", entry):
                return entry
    except OSError:
        pass
    return None


def detect_gateway() -> str | None:
    """Default gateway, used as the target of the optional ping."""
    try:
        out = subprocess.check_output(
            ["ip", "route"], timeout=3, stderr=subprocess.DEVNULL
        ).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"default via (\S+)", out)
    return m.group(1) if m else None


@dataclass
class Ap:
    ssid: str
    bssid: str
    channel: int
    rssi: float
    security: str = "?"
    connected: bool = False
    rtt_ms: float | None = None


def freq_to_channel(freq: int) -> int:
    """Convert a frequency in MHz to a Wi-Fi channel number."""
    if 2412 <= freq <= 2472:
        return (freq - 2407) // 5
    if freq == 2484:
        return 14
    if 5000 <= freq <= 5900:
        return (freq - 5000) // 5
    if 5955 <= freq <= 7115:
        return (freq - 5950) // 5
    return 0


def security_label(flags: str) -> str:
    """Short security label from wpa_supplicant's flag string."""
    if "WPA3" in flags or "SAE" in flags:
        return "WPA3"
    if "WPA2" in flags:
        return "WPA2"
    if "WPA" in flags:
        return "WPA"
    if "WEP" in flags:
        return "WEP"
    return "open"


def link_quality(rssi: float) -> int:
    """Map -90..-30 dBm to a 0..100 % quality bar."""
    return max(0, min(100, round((rssi + 90) / 60 * 100)))


def estimate_distance(rssi: float, reference_rssi: float, exponent: float) -> float:
    """Approximate distance in metres from RSSI and a path-loss model."""
    distance = 10 ** ((reference_rssi - rssi) / (10.0 * exponent))
    return max(0.1, min(999.9, distance))


class WpaCtrl:
    """Minimal wpa_supplicant control-socket client (the same trick as rssi_demo)."""

    def __init__(self, iface: str):
        self.path = f"/run/wpa_supplicant/{iface}"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.settimeout(0.2)
            self.sock.bind(f"\0ifiwifi-scan-{os.getpid()}-{time.monotonic_ns()}")
            self.sock.connect(self.path)
            self.command("PING", expect=r"(?m)^PONG$", timeout=0.3)
        except OSError:
            self.sock.close()
            raise

    def close(self) -> None:
        self.sock.close()

    def command(self, cmd: str, *, expect: str | None = None, timeout: float = 0.5) -> str:
        """Send a command and collect the reply until `expect` matches or timeout."""
        pattern = re.compile(expect if expect else r"(?m)^(OK|FAIL|FAIL-BUSY)$")
        self.sock.sendall(cmd.encode())
        chunks: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                chunk = self.sock.recv(8192).decode(errors="replace")
            except socket.timeout:
                continue
            if not chunk:
                break
            chunks.append(chunk)
            if pattern.search("".join(chunks)):
                break
        return "".join(chunks)


def parse_wpa_results(text: str) -> dict[str, Ap]:
    """Parse `SCAN_RESULTS`: bssid / freq / level / flags / ssid."""
    aps: dict[str, Ap] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 5 or not re.fullmatch(r"[0-9a-fA-F:]{17}", parts[0]):
            continue  # skip the "bssid / frequency / ..." header
        _, freq, level, flags, ssid = parts[:5]
        try:
            aps[parts[0].lower()] = Ap(
                ssid=ssid or "<hidden>",
                bssid=parts[0].lower(),
                channel=freq_to_channel(int(freq)),
                rssi=float(level),
                security=security_label(flags),
            )
        except ValueError:
            continue
    return aps


def connected_bssid(ctrl: WpaCtrl) -> str | None:
    text = ctrl.command("STATUS", expect=r"(?m)^(bssid=|OK$|FAIL$)")
    m = re.search(r"(?m)^bssid=([0-9a-fA-F:]+)$", text)
    return m.group(1).lower() if m else None


def current_rssi(ctrl: WpaCtrl) -> float | None:
    text = ctrl.command("SIGNAL_POLL", expect=r"(?m)^RSSI=", timeout=0.4)
    m = re.search(r"(?m)^RSSI=(-?\d+)$", text)
    return float(m.group(1)) if m else None


def scan_wpa(ctrl: WpaCtrl) -> tuple[dict[str, Ap], str | None]:
    ctrl.command("SCAN")
    time.sleep(1.0)  # let the scan complete before reading the BSS table
    # Wait for an actual BSS row: a bare "OK" can be left over from SCAN.
    text = ctrl.command("SCAN_RESULTS", expect=r"(?m)^bssid\t", timeout=1.2)
    return parse_wpa_results(text), connected_bssid(ctrl)


def scan_nmcli() -> tuple[dict[str, Ap], str | None]:
    """Fallback for systems without a wpa_supplicant control socket."""
    fields = "IN-USE,SSID,BSSID,SIGNAL,CHAN,SECURITY"
    out = subprocess.check_output(
        ["nmcli", "--colors", "no", "-t", "-f", fields, "dev", "wifi", "list"],
        timeout=10,
        stderr=subprocess.DEVNULL,
    ).decode(errors="replace")
    aps: dict[str, Ap] = {}
    current: str | None = None
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) < 6:
            continue
        try:
            bssid = parts[-4]
            rssi = float(parts[-3]) / 2 - 100  # nmcli percent -> dBm
            channel = int(parts[-2])
        except ValueError:
            continue
        connected = parts[0].strip() == "*"
        if connected:
            current = bssid
        aps[bssid] = Ap(
            ssid=":".join(parts[1:-4]) or "<hidden>",
            bssid=bssid,
            channel=channel,
            rssi=rssi,
            security=parts[-1].replace("WPA1 WPA2", "WPA2"),
            connected=connected,
        )
    return aps, current


def ping_rtt(host: str) -> float | None:
    """ICMP round-trip time in ms, or None if the host did not answer."""
    try:
        out = subprocess.check_output(
            ["ping", "-c", "1", "-W", "1", host],
            timeout=2,
            stderr=subprocess.DEVNULL,
        ).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"time[=<]([\d.]+)\s*ms", out)
    return float(m.group(1)) if m else None


def render(
    aps: dict[str, Ap],
    current: str | None,
    *,
    source: str,
    interval: float,
    reference_rssi: float,
    exponent: float,
    sort_by: str,
) -> None:
    for bssid, ap in aps.items():
        ap.connected = bssid == current
    rows = sorted(
        aps.values(),
        key={
            "signal": lambda a: -a.rssi,
            "distance": lambda a: a.rssi,
            "ssid": lambda a: (a.ssid.lower(), -a.rssi),
        }[sort_by],
    )

    print(f"{'SSID':<24} {'BSSID':<17} {'CH':>3} {'RSSI':>6} {'QUAL':>5} {'DIST':>8} {'SEC':<6} RTT")
    print("-" * 82)
    for ap in rows:
        distance = estimate_distance(ap.rssi, reference_rssi, exponent)
        marker = "*" if ap.connected else " "
        rtt = f"{ap.rtt_ms:.1f} ms" if ap.rtt_ms is not None else "-"
        print(
            f"{marker}{ap.ssid[:23]:<23} {ap.bssid:<17} {ap.channel:>3} "
            f"{ap.rssi:>5.0f}dBm {link_quality(ap.rssi):>4}% {distance:>7.1f}m "
            f"{ap.security:<6} {rtt}"
        )
    print(
        f"\n{len(rows)} APs | {source} | refresh {interval:g}s | "
        f"distance model: {reference_rssi:g} dBm @ 1 m, n={exponent:g} | Ctrl+C to stop\n"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Scan nearby Wi-Fi with RSSI and distance estimate")
    ap.add_argument("--iface", default=None, help="Wi-Fi interface (default: autodetect)")
    ap.add_argument("--interval", type=float, default=1.0, help="Print interval in seconds (default: 1)")
    ap.add_argument("--scan-s", type=float, default=3.0, help="Rescan interval in seconds (default: 3)")
    ap.add_argument("--once", action="store_true", help="Scan once, print, exit")
    ap.add_argument(
        "--reference-rssi", type=float, default=-40.0,
        help="Assumed RSSI at 1 m in dBm (default: -40)",
    )
    ap.add_argument(
        "--path-loss-exponent", type=float, default=2.8,
        help="Path-loss exponent; 2 = free space, 3-4 = indoors (default: 2.8)",
    )
    ap.add_argument("--ping", action="store_true", help="Ping the gateway once per refresh for RTT")
    ap.add_argument("--clear", action="store_true", help="Clear the screen between refreshes")
    ap.add_argument(
        "--sort", choices=["signal", "distance", "ssid"], default="signal",
        help="Sort order (default: signal)",
    )
    args = ap.parse_args()

    iface = args.iface or detect_wifi_iface() or "wlan0"
    gateway = detect_gateway() if args.ping else None
    if args.ping and not gateway:
        print("warning: no default gateway found, RTT will be unavailable", file=sys.stderr)

    ctrl: WpaCtrl | None = None
    try:
        ctrl = WpaCtrl(iface)
        source = f"wpa_supplicant({iface})"
    except OSError:
        if not shutil.which("nmcli"):
            print("error: no wpa_supplicant socket and no nmcli available", file=sys.stderr)
            return 1
        source = "nmcli"

    aps: dict[str, Ap] = {}
    current: str | None = None
    last_scan = 0.0
    try:
        while True:
            now = time.monotonic()
            if not aps or (now - last_scan >= args.scan_s and not args.once):
                aps, current = scan_wpa(ctrl) if ctrl else scan_nmcli()
                last_scan = now

            if ctrl:
                rssi = current_rssi(ctrl)
                if rssi is not None and current and current in aps:
                    aps[current].rssi = rssi  # fresh reading for the connected AP
                else:
                    rssi = None
            else:
                rssi = None

            if args.ping and gateway:
                rtt = ping_rtt(gateway)
                for bssid, item in aps.items():
                    item.rtt_ms = rtt if bssid == current else None

            if args.clear and sys.stdout.isatty() and not args.once:
                print("\033[H\033[2J", end="")
            render(
                aps, current, source=source, interval=args.interval,
                reference_rssi=args.reference_rssi, exponent=args.path_loss_exponent,
                sort_by=args.sort,
            )
            if args.once:
                break
            time.sleep(max(0.05, args.interval))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if ctrl:
            ctrl.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
