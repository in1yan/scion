"""Report observed device activity from a sniffer CSV.

Usage:
  python count_devices.py run.csv
  python count_devices.py run.csv --window 60 --min-frames 2
  python count_devices.py run.csv --zone 0,0,5,5

The result is an observed-MAC estimate, not a guaranteed device count:
phones can rotate probe MACs and different phones can share IE hashes.
"""
import argparse
import csv
import math
from collections import Counter, defaultdict


ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--window", type=float, default=60.0,
                help="time window in seconds (default: 60)")
ap.add_argument("--min-frames", type=int, default=2,
                help="minimum frames for an active MAC (default: 2)")
ap.add_argument("--max-pose-age", type=float, default=500,
                help="discard stale pose rows in milliseconds (default: 500)")
ap.add_argument("--zone", help="x_min,y_min,x_max,y_max; omit to use all rows")
a = ap.parse_args()

zone = None
if a.zone:
    values = [float(v) for v in a.zone.split(",")]
    if len(values) != 4 or values[0] > values[2] or values[1] > values[3]:
        ap.error("--zone must be x_min,y_min,x_max,y_max")
    zone = values


def number(row, name):
    try:
        value = float(row[name])
    except (KeyError, TypeError, ValueError):
        return math.nan
    return value


rows = []
with open(a.csv, newline="") as fh:
    for row in csv.DictReader(fh):
        mac = row.get("src_mac", "").strip().lower()
        if not mac:
            continue
        age = number(row, "pose_age_ms")
        if not math.isnan(age) and (age < 0 or age > a.max_pose_age):
            continue
        if zone:
            x, y = number(row, "x_m"), number(row, "y_m")
            if math.isnan(x) or math.isnan(y) or not (
                zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]
            ):
                continue
        t = number(row, "t_collector")
        if math.isnan(t):
            t = number(row, "local_ts_us") / 1_000_000
        if math.isnan(t):
            continue
        rows.append((t, mac, row.get("ie_hash", "").lower()))

if not rows:
    raise SystemExit("No usable rows. Check pose data, --zone, and --max-pose-age.")

start = min(row[0] for row in rows)
windows = defaultdict(Counter)
all_hashes = Counter()
for t, mac, ie_hash in rows:
    windows[int((t - start) // a.window)][mac] += 1
    if ie_hash:
        all_hashes[ie_hash] += 1

print(f"usable frames={len(rows)}")
print(f"distinct MACs over run={len({mac for _, mac, _ in rows})}")
print(f"distinct ie_hash values={len(all_hashes)}")
print("window_start_s  observed_macs  active_macs")

peak_observed = peak_active = 0
for index in sorted(windows):
    counts = windows[index]
    observed = len(counts)
    active = sum(count >= a.min_frames for count in counts.values())
    peak_observed = max(peak_observed, observed)
    peak_active = max(peak_active, active)
    print(f"{index * a.window:15.1f}  {observed:14d}  {active:12d}")

print(f"peak observed MACs/window={peak_observed}")
print(f"peak active MACs/window={peak_active}")
print("WARNING: MAC randomisation can make these counts too high or too low; "
      "validate with a known number of test phones.")
