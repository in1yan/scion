"""Fit the path-loss model  RSSI = P0 - 10*n*log10(distance)  to E1 runs.

Usage:
  python fit_pathloss.py run1.csv [run2.csv ...] --mac MAC[,MAC2]
         [--burst-gap 1.0] [--burst-db 25] [--no-dedup] [--min-dist 0]
         [--boot 1000] [--plot pathloss_fit.png]

Distances come from the label column written by guided_e1.py (e1_2m = 2 m). For any
other file write  path.csv:2.5  to say every frame in it was taken at 2.5 m.

The same rules as the localiser are applied first (target MAC, retransmissions removed,
weak frames inside a burst dropped). Confidence intervals come from resampling whole
BURSTS, because frames inside one burst are strongly correlated.
Needs: pip install numpy pandas   (matplotlib optional, for the plot)
"""
import argparse, re, sys
import numpy as np
import pandas as pd
from frames import norm_macs, group_bursts, select_burst_frames

ap = argparse.ArgumentParser()
ap.add_argument("files", nargs="+")
ap.add_argument("--mac", required=True)
ap.add_argument("--burst-gap", type=float, default=1.0)
ap.add_argument("--burst-db", type=float, default=25)
ap.add_argument("--no-dedup", action="store_true")
ap.add_argument("--min-dist", type=float, default=0, help="ignore distances below this (near-field)")
ap.add_argument("--boot", type=int, default=1000)
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--plot", default="pathloss_fit.png")
a = ap.parse_args()
macs = norm_macs(a.mac)
db = 0 if a.burst_db <= 0 else a.burst_db

rows, n_raw, n_dedup, bid = [], 0, 0, 0
for fi, arg in enumerate(a.files):
    path, fixed = arg, None
    if ":" in arg and re.search(r":[0-9.]+$", arg):
        path, fixed = arg.rsplit(":", 1)
        fixed = float(fixed)
    df = pd.read_csv(path, dtype={"src_mac": str, "label": str})
    df["src_mac"] = df["src_mac"].str.lower()
    df = df[df.src_mac.isin(macs)].reset_index(drop=True)
    if df.empty:
        print(f"{path}: no frames from {a.mac}"); continue
    if fixed is None:
        dist = pd.to_numeric(df["label"].str.extract(r"e1_([0-9.]+)m")[0], errors="coerce")
    else:
        dist = pd.Series(fixed, index=df.index)
    if dist.isna().any():
        print(f"{path}: {int(dist.isna().sum())} frames have no distance label and are ignored")
    ts = pd.to_numeric(df.local_ts_us, errors="coerce").fillna(0).astype("int64").tolist()
    n_raw += len(df)
    for idxs in group_bursts(list(df.src_mac), ts, a.burst_gap):
        fr = [{"i": i, "seq": int(df.seq.iat[i]), "rssi": int(df.rssi.iat[i])} for i in idxs
              if not np.isnan(dist.iat[i])]
        n_dedup += len(select_burst_frames(fr, 0, not a.no_dedup))
        for f in select_burst_frames(fr, db, not a.no_dedup):
            rows.append((float(dist.iat[f["i"]]), f["rssi"], bid, fi))
        bid += 1

u = pd.DataFrame(rows, columns=["d", "rssi", "burst", "file"])
u = u[u.d >= max(a.min_dist, 1e-9)]
if u.empty:
    sys.exit("No usable frames. Check --mac and the labels.")
print(f"frames from target: {n_raw}   after de-dup: {n_dedup}   usable after burst filter: {len(u)}   "
      f"bursts used: {u.burst.nunique()}")

# ---- per-distance table ----
print("\n distance   frames  bursts   median   mean    sd    p10   p90" +
      ("   median by file" if len(a.files) > 1 else ""))
for d, g in u.groupby("d"):
    line = (f" {d:6g} m  {len(g):6d}  {g.burst.nunique():6d}  {g.rssi.median():6.1f}  {g.rssi.mean():6.1f}"
            f"  {g.rssi.std(ddof=1) if len(g) > 1 else float('nan'):4.1f}  {g.rssi.quantile(.1):5.0f} {g.rssi.quantile(.9):5.0f}")
    if len(a.files) > 1:
        line += "   " + " / ".join(f"{x:.0f}" for x in g.groupby("file").rssi.median())
    print(line)

dists = np.sort(u.d.unique())
if len(dists) < 3:
    sys.exit("\nNeed at least 3 different distances to fit n and P0.")
if dists.max() / dists.min() < 4:
    print("\nWARNING: distances span less than a factor of 4, so n is poorly determined.")
thin = [f"{d:g} m" for d, g in u.groupby("d") if g.burst.nunique() < 3]
if thin:
    print("WARNING: fewer than 3 bursts at " + ", ".join(thin) + "; those medians are weak.")

# ---- fits ----
u["x"] = np.log10(u.d)
def fit(x, y):
    s, c = np.polyfit(x, y, 1)
    return -s / 10, c
n_all, p0_all = fit(u.x.to_numpy(), u.rssi.to_numpy())
res = u.rssi.to_numpy() - (p0_all - 10 * n_all * u.x.to_numpy())
sigma = float(np.std(res, ddof=2))
med = u.groupby("d").rssi.median()
n_med, p0_med = fit(np.log10(med.index.to_numpy()), med.to_numpy())

# cluster bootstrap over bursts
rng = np.random.default_rng(a.seed)
bx = [g.x.to_numpy() for _, g in u.groupby("burst")]
by = [g.rssi.to_numpy() for _, g in u.groupby("burst")]
ns, ps = [], []
for _ in range(a.boot):
    pick = rng.integers(0, len(bx), len(bx))
    x = np.concatenate([bx[i] for i in pick]); y = np.concatenate([by[i] for i in pick])
    if np.ptp(x) < 1e-9:
        continue
    n_b, p_b = fit(x, y); ns.append(n_b); ps.append(p_b)
lo_n, hi_n = np.percentile(ns, [5, 95]); lo_p, hi_p = np.percentile(ps, [5, 95])

print("\nFit on all usable frames")
print(f"  n  = {n_all:.2f}   (90% interval {lo_n:.2f} to {hi_n:.2f}, bootstrap over bursts)")
print(f"  P0 = {p0_all:.1f} dBm at 1 m   (90% interval {lo_p:.1f} to {hi_p:.1f})")
print(f"  scatter around the fit (sigma) = {sigma:.1f} dB")
print(f"Fit on per-distance medians: n = {n_med:.2f}, P0 = {p0_med:.1f} dBm")

print("\nMean residual by distance (a clear trend means a straight log-distance line fits poorly):")
for d, g in u.assign(r=res).groupby("d"):
    print(f"  {d:6g} m  {g.r.mean():+5.1f} dB")

fac = 10 ** (sigma / (10 * n_all))
print(f"\nWhat the scatter means: one sigma of {sigma:.1f} dB changes the distance you would infer "
      f"from a single reading by a factor of about {fac:.2f} (x or /). Use medians over many frames.")
if n_all < 1.5 or n_all > 4.5:
    print("NOTE: n outside about 1.5 to 4.5 is unusual; check distances, orientation and reflections.")
print(f"\nUse in the localiser:  --n {n_all:.2f}")

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 4))
    jit = rng.normal(0, 0.012, len(u))
    ax.scatter(u.x + jit, u.rssi, s=8, alpha=.35, label="frames")
    ax.plot(np.log10(med.index), med.values, "ko", label="median")
    xx = np.linspace(u.x.min(), u.x.max(), 50)
    ax.plot(xx, p0_all - 10 * n_all * xx, "r-", label=f"fit n={n_all:.2f}, P0={p0_all:.0f}")
    ax.set_xticks(np.log10(dists)); ax.set_xticklabels([f"{d:g}" for d in dists])
    ax.set_xlabel("distance (m, log scale)"); ax.set_ylabel("RSSI (dBm)"); ax.legend()
    fig.tight_layout(); fig.savefig(a.plot, dpi=130)
    print(f"Plot saved to {a.plot}")
except ImportError:
    print("(matplotlib not installed, so no plot was made)")
