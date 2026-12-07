"""Frame-selection rules shared by guided_survey.py (live) and localise_moving.py (offline).

Why these rules exist (from real captures):
  * A phone's probe requests come in bursts: many frames within a fraction of a second,
    then silence. Frames are grouped into bursts per source MAC by a time gap.
  * Inside one burst, frames from the same phone at the same spot can differ by 30 to
    40 dB: some appear to be frames sent on another channel that leaked into the
    sniffed channel (a hypothesis, not yet confirmed). Those are not usable signal
    strength readings, so frames far below the burst's strongest frame are dropped.
  * Retransmissions repeat the same sequence number (retry flag set); keep one.
"""

MOD = 2 ** 32          # the ESP32 microsecond timestamp wraps at 32 bits


def norm_macs(text):
    """'AA:BB:..,cc:dd:..' -> {'aa:bb:..', 'cc:dd:..'} or None."""
    if not text:
        return None
    return {m.strip().lower() for m in text.split(",") if m.strip()}


def is_random_mac(mac):
    """Locally administered bit set -> randomised address."""
    try:
        return bool(int(mac.split(":")[0], 16) & 2)
    except ValueError:
        return False


def new_burst(prev_ts_us, ts_us, gap_s):
    """True if two timestamps (microseconds, wrap-safe) are further apart than gap_s."""
    d = (ts_us - prev_ts_us + MOD // 2) % MOD - MOD // 2
    return abs(d) > gap_s * 1e6


def group_bursts(keys, ts_us_list, gap_s):
    """keys: per-frame source MAC, ts_us_list: per-frame microsecond timestamp, both in
    file order. Returns a list of bursts; each burst is a list of frame indices."""
    cur, last, bursts = {}, {}, []
    for i, (k, t) in enumerate(zip(keys, ts_us_list)):
        b = cur.get(k)
        if b is None or new_burst(last[k], int(t), gap_s):
            b = len(bursts)
            bursts.append([])
            cur[k] = b
        bursts[b].append(i)
        last[k] = int(t)
    return bursts


def select_burst_frames(frames, burst_db, dedup=True):
    """frames: list of dicts with 'seq' and 'rssi' (one burst, one MAC).
    Returns the frames to keep: first copy of each sequence number, then only
    frames within burst_db dB of the strongest one (burst_db <= 0 disables)."""
    out, seen = [], set()
    for f in frames:
        if dedup:
            if f["seq"] in seen:
                continue
            seen.add(f["seq"])
        out.append(f)
    if burst_db and burst_db > 0 and out:
        top = max(f["rssi"] for f in out)
        out = [f for f in out if f["rssi"] >= top - burst_db]
    return out


class BurstTracker:
    """Live version for the survey: collects frames per MAC, and when a burst has
    ended applies select_burst_frames and adds the survivors to .count / .rssis."""

    def __init__(self, gap_s=1.0, burst_db=15, dedup=True, min_rssi=-200):
        self.gap, self.db, self.dedup, self.min_rssi = gap_s, burst_db, dedup, min_rssi
        self.open = {}
        self.count = 0
        self.n_bursts = 0
        self.rssis = []

    def add(self, mac, ts_us, seq, rssi, wall):
        b = self.open.get(mac)
        if b is not None and new_burst(b["last_ts"], ts_us, self.gap):
            self._close(mac)
            b = None
        if b is None:
            b = self.open[mac] = {"frames": [], "last_ts": ts_us, "last_wall": wall}
        b["frames"].append({"seq": seq, "rssi": rssi})
        b["last_ts"], b["last_wall"] = ts_us, wall

    def tick(self, wall):
        """Close bursts that have been quiet for longer than the gap."""
        for mac in [m for m, b in self.open.items() if wall - b["last_wall"] > self.gap + 0.2]:
            self._close(mac)

    def close_all(self):
        for mac in list(self.open):
            self._close(mac)

    @property
    def pending(self):
        return sum(len(b["frames"]) for b in self.open.values())

    def _close(self, mac):
        b = self.open.pop(mac)
        kept = select_burst_frames(b["frames"], self.db, self.dedup)
        kept = [f for f in kept if f["rssi"] >= self.min_rssi]
        if kept:
            self.n_bursts += 1
        self.count += len(kept)
        self.rssis += [f["rssi"] for f in kept]
