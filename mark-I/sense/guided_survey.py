"""Guided survey (E3): tells you which mark to visit, feeds the pose to the ESP32,
counts your phone's USABLE frames at each mark and moves on when you have enough.

Usage:
  python guided_survey.py PORT out.csv --mac AA:BB:CC:DD:EE:FF --truth 2.7,1.3
         [--grid W H STEP] [--points "0,0 1,0 1,1"] [--min-frames 8]
         [--timeout 120] [--burst-gap 1.0] [--burst-db 15] [--no-dedup]
         [--min-rssi -100] [--n 2.5] [--label TEXT]

  --mac      source MAC of the phone (comma separated if it may change). Find it with
             log_serial.py first. Do NOT toggle Wi-Fi or airplane mode during the
             survey, since a random MAC can change when you do.
  --ie       optional extra filter on ie_hash (weak identifier).
  --truth    where the phone is hidden (x,y in metres). Marks within 0.3 m of it
             are skipped, and the localiser prints the error at the end.
  --grid     rectangle of marks, default 3 3 1 (3 m x 3 m, 1 m apart, snake order).
             --points overrides it with your own list.
  "Usable" frames: retransmissions removed, and frames far weaker than the strongest
  frame of the same burst dropped (--burst-db, default 15; 0 disables). A frame is
  counted only after its burst has ended, so counts jump in steps.

At each mark: place the ESP32 on it, press Enter, wait. The pose is resent every
0.2 s so every frame carries a fresh pose. Ctrl-C during a wait opens a menu.
Needs: pip install pyserial   (and numpy pandas scipy for the localiser)
"""
import argparse, csv, os, statistics, subprocess, sys, time
import serial
from frames import BurstTracker, norm_macs

COLS = ["node", "local_ts_us", "channel", "rssi", "src_mac", "seq", "retry",
        "ie_hash", "x_m", "y_m", "heading_deg", "pose_age_ms"]

ap = argparse.ArgumentParser()
ap.add_argument("port")
ap.add_argument("out")
ap.add_argument("--mac")
ap.add_argument("--ie")
ap.add_argument("--truth")
ap.add_argument("--grid", nargs=3, type=float, metavar=("W", "H", "STEP"), default=[3, 3, 1])
ap.add_argument("--points")
ap.add_argument("--min-frames", type=int, default=8)
ap.add_argument("--timeout", type=float, default=120)
ap.add_argument("--burst-gap", type=float, default=1.0)
ap.add_argument("--burst-db", type=float, default=15)
ap.add_argument("--no-dedup", action="store_true")
ap.add_argument("--min-rssi", type=int, default=-100)
ap.add_argument("--avoid-radius", type=float, default=0.3)
ap.add_argument("--n", type=float, default=2.5)
ap.add_argument("--label", default="e3")
args = ap.parse_args()

truth = tuple(float(v) for v in args.truth.split(",")) if args.truth else None
macs = norm_macs(args.mac)


def make_points():
    if args.points:
        pts = [tuple(float(v) for v in p.split(",")) for p in args.points.split()]
    else:
        w, h, step = args.grid
        nx, ny = int(round(w / step)) + 1, int(round(h / step)) + 1
        pts = []
        for j in range(ny):
            xs = range(nx) if j % 2 == 0 else range(nx - 1, -1, -1)   # snake order
            pts += [(i * step, j * step) for i in xs]
    if truth:
        pts = [p for p in pts if ((p[0] - truth[0]) ** 2 + (p[1] - truth[1]) ** 2) ** 0.5 >= args.avoid_radius]
    return pts


class Link:
    def __init__(self, port):
        self.s = serial.Serial(port, 115200, timeout=0.05)
        self.buf = b""
        time.sleep(2.5)                 # opening the port resets most ESP32 boards
        self.s.reset_input_buffer()

    def poll(self):
        data = self.s.read(max(1, self.s.in_waiting))
        self.buf += data
        lines = []
        while b"\n" in self.buf:
            raw, self.buf = self.buf.split(b"\n", 1)
            lines.append(raw.decode(errors="ignore").strip())
        return lines

    def flush(self):
        self.s.reset_input_buffer()
        self.buf = b""

    def send_pose(self, x, y):
        self.s.write(f"POSE,{x:.3f},{y:.3f}\n".encode())


def parse(line):
    if not line or line.startswith("#"):
        return None
    p = line.split(",")
    return p if len(p) == len(COLS) else None


def pose_matches(p, x, y):
    try:
        return abs(float(p[8]) - x) < 1e-3 and abs(float(p[9]) - y) < 1e-3 \
            and 0 <= int(p[11]) <= 500
    except ValueError:
        return False


def is_target(p):
    if macs and p[4].lower() not in macs:
        return False
    if args.ie and p[7].lower() != args.ie.lower():
        return False
    return True


def ask(count):
    return input(f"\n  {count} usable frames so far.  Enter = keep waiting, f = finish this mark, q = quit : ").strip().lower()


def dwell(link, writer, fh, x, y):
    link.flush()
    link.send_pose(x, y)
    t_settle = time.time() + 0.6        # let the new pose reach the board first
    last_hb = time.time()
    while time.time() < t_settle:
        link.poll()
        if time.time() - last_hb > 0.2:
            link.send_pose(x, y); last_hb = time.time()
    link.flush()

    tr = BurstTracker(args.burst_gap, args.burst_db, not args.no_dedup, args.min_rssi)
    total = 0
    t0 = time.time()
    deadline = t0 + args.timeout
    last_print = 0
    status = "ok"
    while True:
        try:
            now = time.time()
            if now - last_hb > 0.2:
                link.send_pose(x, y); last_hb = now
            for line in link.poll():
                p = parse(line)
                if not p or not pose_matches(p, x, y):
                    continue
                writer.writerow([f"{time.time():.3f}"] + p + [args.label]); fh.flush()
                total += 1
                if is_target(p):
                    try:
                        tr.add(p[4].lower(), int(p[1]), int(p[5]), int(p[3]), time.time())
                    except ValueError:
                        pass
            tr.tick(time.time())
            if now - last_print > 0.25:
                last_print = now
                sys.stdout.write(f"\r  ({x:.1f}, {y:.1f})  usable frames {tr.count}/{args.min_frames} "
                                 f"(+{tr.pending} in current burst)   all frames {total}   {now - t0:.0f}s   ")
                sys.stdout.flush()
            if tr.count >= args.min_frames:
                break
            if now > deadline:
                a = ask(tr.count)
                if a == "q":
                    status = "quit"; break
                if a == "f":
                    break
                deadline = time.time() + 60
                link.flush()
        except KeyboardInterrupt:
            a = ask(tr.count)
            if a == "q":
                status = "quit"; break
            if a == "f":
                break
            link.flush()
    tr.close_all()
    print()
    return status, tr.count, tr.rssis


def main():
    pts = make_points()
    if not pts:
        sys.exit("No marks to visit.")
    print(f"{len(pts)} marks: " + "  ".join(f"({x:g},{y:g})" for x, y in pts))
    if not macs and not args.ie:
        print("NOTE: no --mac or --ie given, so every device's frames are counted.")
    link = Link(args.port)
    results = []
    with open(args.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_collector"] + COLS + ["label"])
        for i, (x, y) in enumerate(pts, 1):
            print(f"\nMark {i}/{len(pts)}: put the ESP32 at ({x:g}, {y:g}) m")
            try:
                input("  Press Enter when it is in place (Ctrl-C to stop): ")
            except KeyboardInterrupt:
                print(); break
            status, count, rssis = dwell(link, w, fh, x, y)
            results.append((x, y, count, statistics.median(rssis) if rssis else None))
            if status == "quit":
                break

    print("\nSummary")
    print("  mark        usable frames   median RSSI")
    for x, y, c, m in results:
        print(f"  ({x:4.1f},{y:4.1f})   {c:8d}      {'-' if m is None else f'{m:.0f} dBm'}")
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [sys.executable, os.path.join(here, "localise_moving.py"), args.out, "--n", str(args.n),
           "--burst-gap", str(args.burst_gap), "--burst-db", str(args.burst_db)]
    if args.mac:
        cmd += ["--mac", args.mac]
    if args.ie:
        cmd += ["--ie", args.ie]
    if args.no_dedup:
        cmd += ["--no-dedup"]
    if truth:
        cmd += ["--truth", f"{truth[0]},{truth[1]}"]
    print("\nLocaliser command:\n  " + " ".join(cmd))
    if results and (args.mac or args.ie):
        print("\nRunning it now:\n")
        subprocess.run(cmd)


main()
