"""Guided E1 (signal vs distance). The ESP32 stays still; you move the PHONE.

Usage:
  python guided_e1.py PORT out.csv --mac AA:BB:CC:DD:EE:FF
         [--distances 0.5 1 2 3 5] [--min-frames 30] [--min-bursts 5]
         [--timeout 300] [--burst-gap 1.0] [--burst-db 25] [--no-dedup] [--shuffle]

For each distance it asks you to place the phone, counts the phone's usable frames
(retransmissions removed, weak "leaked" frames dropped, counted after each burst ends)
and moves on when it has enough frames AND enough separate bursts (frames inside one
burst are correlated, so bursts matter more than frame count). At the end it runs
fit_pathloss.py. Do not toggle Wi-Fi or airplane mode: a random MAC can change.
Needs: pip install pyserial   (and numpy pandas for the fit)
"""
import argparse, csv, os, random, statistics, subprocess, sys, time
import serial
from frames import BurstTracker, norm_macs

COLS = ["node", "local_ts_us", "channel", "rssi", "src_mac", "seq", "retry",
        "ie_hash", "x_m", "y_m", "heading_deg", "pose_age_ms"]

ap = argparse.ArgumentParser()
ap.add_argument("port")
ap.add_argument("out")
ap.add_argument("--mac", required=True)
ap.add_argument("--distances", nargs="+", type=float, default=[0.5, 1, 2, 3, 5])
ap.add_argument("--min-frames", type=int, default=30)
ap.add_argument("--min-bursts", type=int, default=5)
ap.add_argument("--timeout", type=float, default=300)
ap.add_argument("--burst-gap", type=float, default=1.0)
ap.add_argument("--burst-db", type=float, default=25)
ap.add_argument("--no-dedup", action="store_true")
ap.add_argument("--shuffle", action="store_true", help="random distance order")
args = ap.parse_args()
macs = norm_macs(args.mac)


class Link:
    def __init__(self, port):
        self.s = serial.Serial(port, 115200, timeout=0.05)
        self.buf = b""
        time.sleep(2.5)                 # opening the port resets most ESP32 boards
        self.s.reset_input_buffer()

    def poll(self):
        self.buf += self.s.read(max(1, self.s.in_waiting))
        lines = []
        while b"\n" in self.buf:
            raw, self.buf = self.buf.split(b"\n", 1)
            lines.append(raw.decode(errors="ignore").strip())
        return lines

    def flush(self):
        self.s.reset_input_buffer()
        self.buf = b""


def parse(line):
    if not line or line.startswith("#"):
        return None
    p = line.split(",")
    return p if len(p) == len(COLS) else None


def ask(tr):
    return input(f"\n  {tr.count} usable frames in {tr.n_bursts} bursts so far.  "
                 "Enter = keep waiting, f = finish this distance, q = quit : ").strip().lower()


def dwell(link, writer, fh, d, label):
    link.flush()
    tr = BurstTracker(args.burst_gap, args.burst_db, not args.no_dedup)
    t0 = time.time()
    deadline = t0 + args.timeout
    last_print, total, status = 0, 0, "ok"
    while True:
        try:
            now = time.time()
            for line in link.poll():
                p = parse(line)
                if not p:
                    continue
                writer.writerow([f"{time.time():.3f}"] + p + [label]); fh.flush()
                total += 1
                if p[4].lower() in macs:
                    try:
                        tr.add(p[4].lower(), int(p[1]), int(p[5]), int(p[3]), time.time())
                    except ValueError:
                        pass
            tr.tick(time.time())
            if now - last_print > 0.25:
                last_print = now
                med = f"{statistics.median(tr.rssis):.0f}" if tr.rssis else "-"
                sys.stdout.write(f"\r  {d:g} m: usable frames {tr.count}/{args.min_frames} "
                                 f"(+{tr.pending} in current burst)  bursts {tr.n_bursts}/{args.min_bursts}  "
                                 f"median {med} dBm  all frames {total}  {now - t0:.0f}s   ")
                sys.stdout.flush()
            if tr.count >= args.min_frames and tr.n_bursts >= args.min_bursts:
                break
            if now > deadline:
                a = ask(tr)
                if a == "q":
                    status = "quit"; break
                if a == "f":
                    break
                deadline = time.time() + 120
                link.flush()
        except KeyboardInterrupt:
            a = ask(tr)
            if a == "q":
                status = "quit"; break
            if a == "f":
                break
            link.flush()
    tr.close_all()
    print()
    return status, tr


def main():
    dists = list(args.distances)
    if args.shuffle:
        random.shuffle(dists)
    print("Distances (m): " + "  ".join(f"{d:g}" for d in dists))
    print("Keep the phone at the SAME height and orientation each time, screen on, Wi-Fi settings "
          "screen open (that makes it scan). Measure from the ESP32 to the phone.")
    link = Link(args.port)
    results = []
    with open(args.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_collector"] + COLS + ["label"])
        for i, d in enumerate(dists, 1):
            print(f"\nDistance {i}/{len(dists)}: put the phone at {d:g} m from the ESP32")
            try:
                input("  Press Enter when it is in place (Ctrl-C to stop): ")
            except KeyboardInterrupt:
                print(); break
            status, tr = dwell(link, w, fh, d, f"e1_{d:g}m")
            results.append((d, tr.count, tr.n_bursts, statistics.median(tr.rssis) if tr.rssis else None))
            if status == "quit":
                break
    print("\nSummary")
    print("  distance   usable frames   bursts   median RSSI")
    for d, c, b, m in sorted(results):
        print(f"  {d:6g} m   {c:10d}   {b:6d}   {'-' if m is None else f'{m:.0f} dBm'}")
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [sys.executable, os.path.join(here, "fit_pathloss.py"), args.out, "--mac", args.mac,
           "--burst-gap", str(args.burst_gap), "--burst-db", str(args.burst_db)]
    if args.no_dedup:
        cmd += ["--no-dedup"]
    print("\nFit command:\n  " + " ".join(cmd))
    if len(results) >= 3:
        print("\nRunning it now:\n")
        subprocess.run(cmd)


main()
