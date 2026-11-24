"""Estimate a phone's position from one moving sniffer's (pose, RSSI) samples.

Usage:
  python localise_moving.py run.csv [--mac MAC[,MAC2]] [--ie HASH] [--n 2.5]
        [--truth x,y] [--max-pose-age 500] [--bin 0.25] [--topk 5]
        [--burst-gap 1.0] [--burst-db 15] [--no-dedup] [--list] [--show-dropped]

  With no --mac/--ie it prints a table of the devices in the file so you can pick one.
  --mac   the phone's source MAC. Give several (comma separated) if its random MAC
          changed during the run.
  --burst-db  drop frames more than this many dB below the strongest frame of the
          same burst (default 15; 0 turns the filter off).
  --no-dedup  keep repeated sequence numbers (retransmissions).
  --list      only print the devices (MACs) in the file, then exit.
  --show-dropped  print which frames the de-dup / burst filter removed and why.

Steps
  1. pick the target's frames; remove retransmissions and weak "leaked" frames per burst
  2. keep rows with a fresh pose
  3. bin samples by position, take the median RSSI per bin
  4. baselines: strongest bin, weighted centroid of the top-k bins
  5. path-loss least squares:  rssi = P0 - 10*n*log10(d)  solved for (x, y, P0)
     --n must come from your path-loss test (E1); the default is a placeholder.
Needs: pip install numpy pandas scipy
"""
import argparse, sys
import numpy as np
import pandas as pd
from scipy.optimize import least_squares
from frames import norm_macs, is_random_mac, new_burst, select_burst_frames

ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--mac")
ap.add_argument("--ie", help="ie_hash of the target (weak identifier; prefer --mac)")
ap.add_argument("--n", type=float, default=2.5, help="path-loss exponent (placeholder default)")
ap.add_argument("--truth", help="true position 'x,y' in metres, for error")
ap.add_argument("--max-pose-age", type=float, default=500, help="ms")
ap.add_argument("--bin", type=float, default=0.25, help="position bin size, metres")
ap.add_argument("--topk", type=int, default=5)
ap.add_argument("--burst-gap", type=float, default=1.0, help="seconds of silence that end a burst")
ap.add_argument("--burst-db", type=float, default=15, help="0 disables the burst filter")
ap.add_argument("--no-dedup", action="store_true")
ap.add_argument("--list", action="store_true")
ap.add_argument("--show-dropped", action="store_true")
a = ap.parse_args()

df = pd.read_csv(a.csv, dtype={"ie_hash": str, "src_mac": str})
df["src_mac"] = df["src_mac"].str.lower()

# ---- device overview when no selector is given ----
if a.list or (not a.mac and not a.ie):
    t = df.groupby("src_mac").agg(frames=("rssi", "size"), median_rssi=("rssi", "median"),
                                  strongest=("rssi", "max")).sort_values("frames", ascending=False)
    t["random_mac"] = [is_random_mac(m) for m in t.index]
    print("Devices in this file:" if a.list else
          "No --mac or --ie given, so ALL frames are used. Devices in this file:")
    print(t.head(12).to_string(), "\n")
    if a.list:
        sys.exit(0)

# ---- 1. select the target ----
macs = norm_macs(a.mac)
if macs:
    df = df[df.src_mac.isin(macs)]
    if df.empty:
        sys.exit("No rows with that MAC. Run without --mac to list the MACs in the file.")
if a.ie:
    df = df[df.ie_hash.str.lower() == a.ie.lower()]
    if df.empty:
        sys.exit("No rows with that ie_hash.")
df = df.reset_index(drop=True)
n_device = len(df)

# bursts per MAC (wrap-safe on the ESP32 microsecond timestamp)
ts = pd.to_numeric(df.local_ts_us, errors="coerce").fillna(0).astype("int64").to_numpy()
last_ts, cur, bursts = {}, {}, []
for i, (mac, t) in enumerate(zip(df.src_mac, ts)):
    b = cur.get(mac)
    if b is None or new_burst(last_ts[mac], int(t), a.burst_gap):
        b = len(bursts); bursts.append([]); cur[mac] = b
    bursts[b].append(i); last_ts[mac] = int(t)

db = 0 if a.burst_db <= 0 else a.burst_db
keep_dedup, keep_final, dropped = 0, [], []
for idxs in bursts:
    frames = [{"i": i, "seq": int(df.seq.iat[i]), "rssi": int(df.rssi.iat[i])} for i in idxs]
    dd = select_burst_frames(frames, 0, dedup=not a.no_dedup)
    fin = select_burst_frames(frames, db, dedup=not a.no_dedup)
    keep_dedup += len(dd)
    keep_final += [f["i"] for f in fin]
    if a.show_dropped:
        top = max((f["rssi"] for f in dd), default=None)
        dd_ids, fin_ids = {f["i"] for f in dd}, {f["i"] for f in fin}
        for f in frames:
            if f["i"] not in dd_ids:
                dropped.append((f["i"], "duplicate seq", None))
            elif f["i"] not in fin_ids:
                dropped.append((f["i"], "weak vs burst", top))
print(f"frames from target: {n_device}   bursts: {len(bursts)}   "
      f"after de-dup: {keep_dedup}   after burst filter: {len(keep_final)}")
if a.show_dropped:
    print(f"dropped frames: {len(dropped)} (showing up to 30)")
    print("  mac                  seq   rssi  reason          burst's strongest")
    for i, why, top in dropped[:30]:
        print(f"  {df.src_mac.iat[i]}  {df.seq.iat[i]:5d}  {df.rssi.iat[i]:5d}  {why:14s}  {'' if top is None else top}")
df = df.iloc[sorted(keep_final)]

# ---- 2. fresh pose ----
df = df.dropna(subset=["x_m", "y_m"])
df = df[(df.pose_age_ms >= 0) & (df.pose_age_ms <= a.max_pose_age)]
if df.empty:
    sys.exit("No rows left with a fresh pose. (Expected if this run had no pose, e.g. log_serial.py "
             "without --manual. The filter counts above are still valid.)")

# ---- 3. bin by position ----
b = a.bin
df = df.assign(bx=(df.x_m / b).round().astype(int), by=(df.y_m / b).round().astype(int))
g = df.groupby(["bx", "by"]).agg(x=("x_m", "mean"), y=("y_m", "mean"),
                                 rssi=("rssi", "median"), n=("rssi", "size")).reset_index()
print(f"samples used={len(df)}  position bins={len(g)}")

pts = g[["x", "y"]].to_numpy()
sv = np.linalg.svd(pts - pts.mean(0), compute_uv=False)
if len(sv) == 2 and sv[0] > 0 and sv[1] / sv[0] < 0.1:
    print("WARNING: poses are nearly a straight line; the phone can be on either side. "
          "Drive a non-collinear path (turn, or sweep in two directions).")

def report(name, xy):
    s = f"{name:28s} x={xy[0]:.2f}  y={xy[1]:.2f}"
    if a.truth:
        t = np.array([float(v) for v in a.truth.split(",")])
        s += f"   error={np.hypot(*(np.asarray(xy) - t)):.2f} m"
    print(s)

# ---- 4. baselines ----
best = g.loc[g.rssi.idxmax()]
report("strongest bin", (best.x, best.y))
top = g.nlargest(a.topk, "rssi")
w = 10 ** (top.rssi.to_numpy() / 10)
cen = (top[["x", "y"]].to_numpy() * w[:, None]).sum(0) / w.sum()
report(f"weighted centroid (top {a.topk})", cen)

# ---- 5. least squares for x, y, P0 ----
def resid(p):
    x, y, p0 = p
    d = np.maximum(np.hypot(g.x - x, g.y - y), 0.1)
    return p0 - 10 * a.n * np.log10(d) - g.rssi

starts = [cen, pts.mean(0), (best.x, best.y)]
sols = [least_squares(resid, [s[0], s[1], g.rssi.max()], loss="soft_l1", f_scale=3.0) for s in starts]
r = min(sols, key=lambda r: r.cost)
report("path-loss least squares", r.x[:2])
rms = float(np.sqrt(np.mean(resid(r.x) ** 2)))
print(f"fitted P0={r.x[2]:.1f} dBm at 1 m, residual RMS={rms:.1f} dB, n fixed at {a.n}")
