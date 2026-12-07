"""Log the moving ESP32 sniffer to CSV and feed it pose.

Usage:
  python log_serial.py PORT out.csv [--label TEXT] [--manual] [--pose-port PORT2]

  --manual      type "x,y" or "x,y,heading" + Enter whenever the node moves
                (metres, degrees); sent to the ESP32 as a POSE line.
  --pose-port   read pose lines from a rover controller on another serial port
                ("POSE,x,y,h" or just "x,y,h") and forward them to the ESP32.
                (If the rover controller is wired straight to the ESP32's UART2,
                 you do not need this; enable POSE_ON_UART2 in the sketch.)
Needs: pip install pyserial
"""
import argparse, collections, csv, sys, threading, time
import serial

ap = argparse.ArgumentParser()
ap.add_argument("port")
ap.add_argument("out")
ap.add_argument("--label", default="")
ap.add_argument("--manual", action="store_true")
ap.add_argument("--pose-port")
args = ap.parse_args()

esp = serial.Serial(args.port, 115200, timeout=1)
lock = threading.Lock()
last_manual_pose = None   # resent every 0.2 s so pose_age_ms stays small

def send_pose(text, remember=False):
    global last_manual_pose
    text = text.strip()
    if not text:
        return
    if not text.startswith("POSE,"):
        text = "POSE," + text
    if remember:
        last_manual_pose = text
    with lock:
        esp.write((text + "\n").encode())

def heartbeat_loop():
    # The sketch stamps each frame with the age of the last pose it received.
    # The localiser drops frames with a pose older than 500 ms, so a pose typed
    # once would go stale. Resend the last typed pose continuously.
    while True:
        time.sleep(0.2)
        if last_manual_pose:
            send_pose(last_manual_pose)

def manual_loop():
    print("Manual pose mode: type x,y[,heading] and press Enter.")
    for line in sys.stdin:
        send_pose(line, remember=True)

def pose_port_loop(port):
    s = serial.Serial(port, 115200, timeout=1)
    while True:
        line = s.readline().decode(errors="ignore")
        send_pose(line)

if args.manual:
    threading.Thread(target=manual_loop, daemon=True).start()
    threading.Thread(target=heartbeat_loop, daemon=True).start()
if args.pose_port:
    threading.Thread(target=pose_port_loop, args=(args.pose_port,), daemon=True).start()

COLS = ["node", "local_ts_us", "channel", "rssi", "src_mac", "seq", "retry",
        "ie_hash", "x_m", "y_m", "heading_deg", "pose_age_ms"]
macs = collections.Counter()
n = 0
t0 = last = time.time()
with open(args.out, "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["t_collector"] + COLS + ["label"])
    try:
        while True:
            line = esp.readline().decode(errors="ignore").strip()
            if not line:
                continue
            if line.startswith("#"):
                print(line)
                continue
            parts = line.split(",")
            if len(parts) != len(COLS):
                continue
            w.writerow([f"{time.time():.3f}"] + parts + [args.label])
            fh.flush()
            n += 1
            macs[parts[4]] += 1
            if time.time() - last > 10:
                last = time.time()
                mins = (last - t0) / 60
                top = ", ".join(f"{m}:{c}" for m, c in macs.most_common(3))
                print(f"[{mins:.1f} min] frames={n} ({n/mins:.1f}/min) "
                      f"distinct MACs={len(macs)} busiest: {top}")
    except KeyboardInterrupt:
        print(f"\nDone. frames={n}, distinct MACs={len(macs)}, file={args.out}")
