# SCION: Wi-Fi Sensing Plan (v2: one ESP32 on a moving rover)

**What changed from v1:** the design moves from several fixed ESP32 nodes to **one ESP32 carried by a rover**. Position comes from the rover's motion (many known poses over time) instead of from several receivers at once. Cross-node frame matching is gone; **pose tagging, target identification and path planning** are new.

---

## 1. Goal and scope

**Goal:** Detect ordinary smartphones from their Wi-Fi probe requests and estimate where they are, using a single ESP32 on a rover plus an edge computer (laptop first, Arduino UNO Q later). No cloud, no internet, no cooperation from the phone.

**In scope**
- Passive sniffing of probe requests with one ESP32, each frame stamped with the rover pose at capture time
- Selecting the target phone's frames out of the stream (despite MAC randomisation)
- Estimating the phone position from RSSI collected along the rover's path
- Closed-loop "drive toward the source" homing (later phase)
- Measuring real accuracy, range, packet rate and the effect of pose error

**Out of scope for now:** SOS band / BLE tag, radar, acoustic, CSI sensing, NTN / D2M links, dashboard polish.

**Principle:** make no accuracy claim until it is measured in our own test setup (Section 8).

### Why one moving node, and what it costs

| Advantage | Cost |
|---|---|
| One board covers a large area | Each fix takes time (the rover must move and dwell) |
| Fits the real workflow: responders sweep an area, then converge on a signal | Only stationary targets can be localised; a phone that moves during the sweep breaks the fit |
| RSSI trend gives direction ("hotter / colder") for homing | Rover pose error goes straight into the position error |
| Cheap, low power | A single straight pass cannot tell left from right (mirror ambiguity) |
| | The phone's random MAC can change between points, so frames must be linked another way |

---

## 2. What we are sensing and why it is hard

Phones send **probe requests** when they scan for networks. This is the only Wi-Fi signal an unconnected phone emits.

| Property | Consequence for the design |
|---|---|
| Sent in bursts at irregular times | Packet rate is low and uncontrolled; measure it first (E0) |
| Phones step through channels | A node on one channel hears only the frames sent on that channel |
| MAC address is randomised | Cannot track by MAC across bursts; link frames by other means (Section 6.2) |
| Transmit power differs per phone; pocket/hand absorbs signal | Absolute RSSI gives poor distance; fit transmit power as an unknown |
| Screen-off phones scan less | Slower fixes, lower-bound results |
| Multipath indoors | RSSI is noisy; use medians, bins and robust fitting; aim for zone-level first |
| One receiver, moving | Need a non-collinear path and decent pose estimates |

---

## 3. System overview

```
                 pose (x, y, heading)
 rover pose  ───────────────────────────────┐
 (manual / encoders+IMU / GPS)              ▼
                                   ┌──────────────────┐   CSV rows: frame + pose
 phone ──probe requests──► ESP32 ──┤ stamp pose at    ├────────────────────────►  Collector
                                   │ capture time     │   (laptop → UNO Q on rover)
                                   └──────────────────┘     ├─ pick target (ie_hash)
                                                            ├─ bin and fit position
                                                            └─ homing commands (later)
```

**ESP32:** sniff, filter probe requests, stamp the latest pose and pose age, print one CSV line per frame. No localisation on the node.

**Collector:** selects the target's frames, bins RSSI by position, fits the phone position, and (later) tells the rover where to go next.

---

## 4. Hardware and setup

| Item | Notes |
|---|---|
| ESP32 dev board | Fixed height and orientation on the rover for every run |
| Rover or cart | A hand-pushed cart is fine for the first tests; keep speed slow and steady |
| Pose source | See table below |
| Laptop (later UNO Q on the rover) | Runs the logger and localiser |
| Test phones | At least one Android and one iPhone |
| Tape, tape measure | Floor grid for ground truth |

### Pose source options

| Source | Good for | Weakness |
|---|---|---|
| **Manual grid entry** (type x,y at each stop) | Lab ground truth, first experiments (E3) | Slow, not a rover feature |
| **Wheel encoders + IMU heading** | Indoor rover, no infrastructure | Dead-reckoning drift; slips on rubble |
| **GPS** | Open outdoor areas (the rover can start outside the collapse) | Poor indoors or near structures |
| **Lidar / visual odometry / SLAM** | Better accuracy later | More hardware and software |

**Pose accuracy bounds position accuracy.** The Ibrahim and Ibrahim paper shows that the error in the located point equals the error of the measurement points. Plan to log the pose source's own error (for example drift over a known loop) and report it alongside the localisation error.

---

## 5. Node firmware specification (v2)

File: `firmware/esp32_sniffer/esp32_sniffer.ino`

### 5.1 Behaviour
1. Wi-Fi sniffing-only mode (not connected to an access point), fixed channel (default 6).
2. Management-frame filter; keep **probe requests** only.
3. For each kept frame, copy the **latest pose** and compute its age, at capture time, then print one line from the main loop.
4. Accept pose updates as text lines: `POSE,x_m,y_m,heading_deg` (heading optional). Source: USB serial from the logger, or UART2 from a rover controller (`POSE_ON_UART2`).
5. Print `#STATUS` every 5 seconds: uptime, management frames, probe requests kept, dropped.

### 5.2 Output record (CSV)
```
node,local_ts_us,channel,rssi,src_mac,seq,retry,ie_hash,x_m,y_m,heading_deg,pose_age_ms
R1,1839201,6,-67,a2:3f:..,1844,0,9c41d2e0,2.000,1.000,90.0,120
```
| Field | Use |
|---|---|
| `rssi` | Main measurement |
| `src_mac`, `seq`, `retry` | Group frames of one burst; spot retransmissions |
| `ie_hash` | Fingerprint of the probe's information elements; used to pick the target phone |
| `x_m, y_m, heading_deg` | Rover pose at capture (nan if no pose yet) |
| `pose_age_ms` | How stale that pose was; -1 if none. Discard rows with large age (default cut: 500 ms) |

### 5.3 Firmware checks
- [ ] `probe` count rises when a phone scans; `mgmt` rises regardless
- [ ] `dropped` stays at 0
- [ ] Pose lines are accepted (pose columns change after typing a POSE line)
- [ ] No lock-ups over a long run
- [ ] Pose age stays small at the rover's pose update rate

---

## 6. Collector

Files: `collector/log_serial.py` (logging and pose feeding), `collector/localise_moving.py` (estimation).

### 6.1 Logging and time alignment
- `log_serial.py PORT run.csv --label "..."` logs the stream and prints packet rate, distinct MACs and the most common `ie_hash` values every 10 seconds.
- Pose can be fed by `--manual` (type `x,y[,heading]`), by `--pose-port` (rover controller on another serial port), or straight into the ESP32's UART2.
- Frames carry the pose that was current at capture, so no timestamp joining is needed; just reject rows whose `pose_age_ms` is too large.

### 6.2 Selecting the target phone
Random MACs change between bursts, so MAC alone cannot link frames across rover positions.
1. **Calibration run:** with only the target phone scanning nearby (others away), record a few minutes stationary.
2. Read the dominant `ie_hash` values; pick the target's.
3. Filter later runs with `--ie HASH`.
4. **Open questions to measure in E2:** is `ie_hash` stable across bursts and scan types? Do two phones of the same model share a hash? Does the hash change with the phone state? If not stable, switch to clustering by timing and RSSI trend (Phase 8).

### 6.3 Binning
Group samples by position (default 0.25 m bins) and take the **median RSSI per bin**. One noisy frame then cannot dominate, and slow dwell versus fast passes become comparable.

### 6.4 Stored fields per run
Phone model, screen state, carry state, true phone position, rover path type, speed, pose source, channel, room, date (kept in the run label and `docs/experiments.md`).

---

## 7. Localisation algorithms

Run all of them on the **same recorded data** and compare.

| # | Algorithm | Idea | Needs |
|---|---|---|---|
| 1 | **Strongest bin** | Location of the highest median RSSI | Nothing else |
| 2 | **Weighted centroid (top-k bins)** | Average the strongest bins weighted by linear power | Nothing else |
| 3 | **Path-loss least squares** | Fit `RSSI = P0 - 10 n log10(d)` for `(x, y, P0)` over all bins with a robust loss; start from several initial guesses | Exponent `n` from E1 |
| 4 | **Closed-loop homing** | Drive toward rising RSSI, zigzag to find the gradient, slow and dwell as it plateaus | Rover control |
| 5 | **Fingerprint map** (optional) | Compare against a prior RSSI survey of the room | A survey |

### Path planning
- **Avoid a straight line.** Poses on one line give a mirror solution on both sides. The script warns when the path is nearly collinear.
- Candidate paths: lawnmower sweep, spiral, an L-shaped two-leg path, or a coarse sweep followed by a refinement pass around the first estimate.
- **Dwell versus continuous motion:** probe requests are sparse, so a moving rover gets few frames per position. Choose from E0 whether to **stop and dwell** at waypoints or drive slowly. Do not guess a speed; test it.

### Sanity test already done
`localise_moving.py` was checked on **synthetic** data (an idealised log-distance model with Gaussian noise), where it recovered a phone position within a few centimetres on a lawnmower path, flagged the straight-line case as ambiguous, and was degraded when two phones were mixed without `--ie`. Real data will be worse; those results only show the code does what it should.

---

## 8. Experiments

Run in order and do not move on until each gives a usable answer.

| ID | Experiment | Setup | Record | Decides |
|---|---|---|---|---|
| E0 | **Packet rate** | Node stationary, one phone: screen on, screen off, forced scan, ambient only | Frames per minute per condition | Whether dwell or slow driving is needed |
| E1 | **Path-loss and range** | Node stationary, phone at 1, 2, 3, 5, 10, 15, 20+ m; repeat behind a wall and under cover | RSSI mean and spread vs distance; where packets stop | Exponent `n`, usable radius, noise |
| E2 | **Target identification** | Stationary phone, many bursts; then two phones together | `ie_hash` stability, MAC change rate, separability of two phones | Whether `--ie` selection works |
| E3 | **Manual multi-point baseline** | Carry the node by hand to grid points, dwell, type the position | Estimates from algorithms 1 to 3 | First accuracy numbers with perfect-ish pose |
| E4 | **Rover sweeps** | Lawnmower, L-path, spiral; different speeds and dwell times | Error vs path length, time and frames per bin | Best path and speed |
| E5 | **Pose-error sensitivity** | Re-run E3 and E4 offline with added pose noise; then use real dead-reckoning pose | Error vs pose error | How good the rover's pose must be |
| E6 | **Phone variety and carrying** | Android and iPhone, screen on/off, hand/pocket/bag | Error per condition | Transmit-power variation effects |
| E7 | **Obstruction** | Wall or objects between path and phone | Error and frame rate | Realism for collapsed structures |
| E8 | **Closed-loop homing** | Rover drives itself toward the source from several starting points | Final distance, success rate, time | Whether autonomous search is viable |
| E9 | **Device counting (stretch)** | Known number of phones with rotating MACs | Estimated vs actual count | Feasibility of density estimate |

### Metrics
- Median and 90th-percentile position error (metres)
- Zone accuracy (room divided into cells)
- Time to fix and path length to fix
- Frames per position bin and fraction of the path with usable pose
- Error vs pose error (E5)

### Ground truth
Taped grid; true phone position and true rover poses recorded for every lab run.

**Forced scans** (toggle Wi-Fi off and on, or open the Wi-Fi settings screen) give enough frames in controlled tests, but a real survivor phone scans far less. Label forced runs and repeat key tests unforced.

---

## 9. Phases and checklist

**Phase 0: Reference reading**
- [ ] RSSI-based localisation with ESP32 (IIT Bombay): calibration procedure
- [ ] Ibrahim and Ibrahim (2010): triangulation geometry and error analysis
- [ ] Vanhoef et al. on MAC randomisation

**Phase 1: Single-node sniffer and packet rate**
- [x] Sketch v2 and logger written (not yet run on hardware)
- [ ] Flash, run E0, record packet rates

**Phase 2: Range, path loss, target ID**
- [ ] E1: fit the path-loss exponent
- [ ] E2: check `ie_hash` stability and two-phone separation

**Phase 3: Manual multi-point baseline**
- [ ] E3 with `--manual` pose entry and `localise_moving.py`

**Phase 4: Rover with pose**
- [ ] Choose and build the pose source (encoders + IMU first)
- [ ] E4 sweeps and E5 pose-error sensitivity

**Phase 5: Robustness**
- [ ] E6 phone variety, E7 obstruction

**Phase 6: Homing**
- [ ] Implement algorithm 4, run E8

**Phase 7: Edge hardware**
- [ ] Collector on the UNO Q on the rover; offline display; simulated link out

**Phase 8: De-randomisation and counting (stretch)**
- [ ] Clustering beyond `ie_hash` (timing, RSSI trends); E9

---

## 10. Repository layout

```
scion-wifi/
  firmware/esp32_sniffer/esp32_sniffer.ino   # node firmware (v2, pose tagging)
  collector/
    log_serial.py                            # logging, manual or rover pose feed
    localise_moving.py                       # binning, baselines, path-loss fit
  data/
    raw/                                     # per-run CSVs, never edited
    processed/
  notebooks/                                 # path-loss fit, plots
  docs/
    experiments.md                           # what was run, conditions, results
```

---

## 11. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Too few probe requests while moving | Sparse samples per position | E0 first; use stop-and-dwell; slow the rover |
| `ie_hash` not stable or not unique | Wrong frames included | E2; clustering in Phase 8; label test phones carefully |
| Pose drift on the rover | Position error | E5; shorter paths; periodic pose resets from known marks; better odometry later |
| Straight-line path | Mirror ambiguity | Planner must turn; script warns |
| Noisy RSSI indoors | Poor coordinates | Medians, bins, robust fit; zone-level target |
| Target phone moves during sweep | Bad fit | Detect inconsistent samples; short sweeps |
| Results do not transfer across phones or rooms | Overclaiming | Test several phones and rooms; report conditions |
| Sketch not yet tested on hardware | Possible compile or logic errors | Run Phase 1 checks before relying on any data |

---

## 12. Privacy and ethics

- Test with **your own and consenting people's devices**.
- Hash MAC addresses with a per-session salt in anything shared; delete raw MACs after analysis.
- In the final system keep only short-lived anonymised fingerprints; never attempt to identify a person.

---

## 13. Deliverables

1. Working sniffer firmware, logger and localiser
2. Measured packet rate, range and path-loss results (E0, E1) and target-ID results (E2)
3. Error tables and plots for algorithms 1 to 3 on manual and rover data (E3 to E7)
4. Pose-accuracy requirement for the rover (E5)
5. A sweep and homing recommendation for responders (E4, E8)
6. Updated Sections 3.1 and 6 of the SCION document with real numbers

---

## 14. References

- Vanhoef et al., *Why MAC address randomization is not enough: an analysis of Wi-Fi network discovery mechanisms*
- *An Online Method for Estimating the Wireless Device Count via Privacy-Preserving Wi-Fi Fingerprinting*, PAM 2021
- *MAC Address De-Randomization using Multi-Channel Sniffers and Two-Stage Clustering*, arXiv 2408.01578
- Ibrahim and Ibrahim, *Real-time GPS based outdoor WiFi localization system with map display*, Advances in Engineering Software, 2010
- Open-source starting points: ani8897 *RSSI-based Localization using ESP32*; iFederx *WiFi Tracker Project*; mqttiotstuff *ESP32_promiscuis_mode*
