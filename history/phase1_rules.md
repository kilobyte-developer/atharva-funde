# Phase 1 notes: flag rules and by-hand solar-noon calc

Working notes for the Ridgeline data pack QC checker. Not a deliverable —
this is the "write it down before coding" step. Each rule below names the
evidence that triggered it and the decision: **exclude** (drop/null the
value), **correct** (apply a known, derivable fix), or **keep** (looks wrong
at first glance but isn't).

## General channel ranges (keep vs out-of-range)

First pass used one fixed range per channel for all stations. That's wrong
for `pressure_hpa`: stations span 1437 m (S08) to 2913 m (S01) elevation, so
expected station pressure varies by ~150 hPa across the network just from
the barometric formula, `P = 1013.25 * (1 - 2.25577e-5 * h)^5.25588`:

| station | elev (m) | expected station P (hPa) |
|---|---|---|
| S01 | 2913 | ~709 |
| S02 | 1623 | ~833 |
| S03 | 1523 | ~843 |
| S04 | 1763 | ~819 |
| S05 | 1644 | ~831 |
| S06 | 1891 | ~806 |
| S07 | 1525 | ~843 |
| S08 | 1437 | ~852 |

Rule: range-check pressure **per station**, centered on its elevation-implied
value ± a weather-variability margin (say ±40 hPa), not one global band.
A single global band (e.g. [600, 850]) throws hundreds of false positives at
the low-elevation stations — checked and confirmed this is just elevation,
not a sensor fault, at S02/S03/S07/S08.

Other channels, global and physically fine as single bands: `temp_c`
[-40,45] (but see S03 below — -40 exactly is a flag, not a real reading),
`rh_pct` [0,100] (S05 saturates past 100 — flag), `wind_kmh` [0,200],
`wind_dir_deg` [0,360), `rain_mm` [0, ~50 per 10-min tick], `ghi_wm2`
[0, ~1400].

## Per-station rules

### S01 — Saddle Ridge Hut (2913 m)
- No gaps, no dup timestamps, no NaNs, no GPS clock drift (offset stays
  0–2 s all 6 weeks).
- GHI=0 for long overnight blocks (up to ~67 ticks / 11.2h): **keep** — this
  is real night, not a stuck sensor. Checked: longitude -105.56° puts local
  sunrise around 12:40 UTC in this period; GHI=0 before that is expected.
- Log: 2025-03-31 "snowed in, could not get up, data still coming in."
  Checked the GHI ramp that morning against 03-29/03-30/04-01/04-02 — all
  four days ramp up at the same UTC time with the same shape. **Keep, no
  flag** — volunteer's note confirms nothing broke, and the data agrees.
- Wind step spikes (e.g. 33.8→60.4 km/h in one tick): within range, no
  maintenance note, plausible gust behavior at a ridge-top station at this
  elevation. **Keep.**

### S02 — North Mesa School (1623 m)
- Log: 2025-03-21, "pressure board swap around 11am, not calibrated."
- Found the real discontinuity at **2025-03-21 17:20 UTC**: 836.0 → 842.5
  hPa in a single 10-minute tick (step size ~13x the local tick-to-tick
  noise), with no matching jump in any other channel and no synoptic signal
  big enough to explain it. Daily mean pressure 03-14→03-21 was 828.5 hPa;
  03-21→03-28 was 840.8 hPa.
- Decision: **correct**, not exclude. From 2025-03-21 17:20 onward, subtract
  the step offset (~+6.5 hPa relative to the immediate pre-swap baseline, or
  back out the exact additive constant that makes the two baselines agree)
  to put old/new board on a common scale. Flag the row range as
  "uncalibrated sensor change" in metadata regardless of whether the offset
  is corrected, since "didn't have the kit" means the true calibration
  constant is only an estimate.
- The ~6h lag between the logged swap time (11am) and the observed step
  (17:20) is expected — volunteer's note time is approximate ("around 11
  am"), not a data problem.

### S03 — Valley Library (1523 m)
- Not in the maintenance log — found by profiling alone.
- Single-tick spikes to exactly **-40.0 °C** (2025-03-05 14:20, 2025-04-02
  22:10) and exactly **85.0 °C** (2025-03-12 03:40), each followed
  immediately by a reading back in the normal range for that time of day.
  -40 and 85 are the classic clamp/error-code bounds for cheap digital
  temp/humidity sensors (e.g. DHT22 range is -40..80). Decision:
  **exclude** these single ticks (null/drop, don't interpolate blindly since
  it's one point — linear interpolation from neighbors is reasonable but
  mark it as filled).
- Stuck run: temp_c pinned at **exactly 6.5°C from 2025-03-17 10:10 to
  2025-03-21 14:00** (~80 hours, 481 ticks), while rh_pct/pressure continue
  varying normally in the same window — sensor frozen, not a cold snap.
  Decision: **exclude** the whole window for `temp_c` only.
- Rule of thumb from this station: flag any run of **identical consecutive
  values lasting ≥ 2h** on a channel that should vary continuously
  (temp/pressure/wind — not rain, not GHI at night) as a stuck-sensor
  candidate; this 80h run is the clearest example in the pack.

### S04 — Foothills Community Garden (1763 m)
- Log: 2025-03-15, "garden committee repainted the fence and the post the
  shield is on." Checked for an albedo-driven warm bias (more reflected
  shortwave reaching the shield once it's freshly white): compared mean
  `temp_c` and mean daytime `ghi_wm2` for the 7 days before vs after
  2025-03-15. Difference was within day-to-day noise (temp mean
  4.9°C→5.6°C, ghi mean 465→467 W/m²) — not a clean step, could just be
  weather. Decision: **keep**, log as a caveat only (possible small warm
  bias from repaint, can't isolate it from weather variability in a single
  station's time series).
- Also the by-hand solar-noon check for S04 (below) found no clock issue.
- Log: 2025-04-02, "rain gauge funnel cleaned out, had leaves and a bird
  nest." No way to tell from the 10-min rain totals alone whether rain was
  under-reported beforehand (a blocked funnel would suppress real rain, not
  spike it) — can't correct without a reference. Decision: **keep**, note
  as an unresolved low-confidence caveat; rain_mm before 04-02 may be a
  silent undercount with no way to quantify it from this data alone.

### S05 — Eastside Rec Centre (1644 m)
- Log: 2025-03-10, "humidity says 100 all week when sunny."
- Actual extent, found by profiling: `rh_pct >= 99` for
  **2025-03-06 13:50 → 2025-03-11 ~04:00** (continuous, several hundred
  ticks), then brief recurrences 03-30, 03-31, 04-04 (tens of ticks each).
  Values aren't flat — they drift 100→105% over the week, which is a
  saturating/condensing capacitive sensor riding past its ceiling, not a
  simple stuck-value fault.
- Decision: **exclude** rh_pct wherever it's ≥ 100% (not "cap at 100" —
  values above 100 mean the reading is untrustworthy in that regime, not
  just clipped) for the date ranges above. Keep the other channels for the
  same window — nothing else in S05 is affected.

### S06 — South Hills Fire Station (1891 m)
- Log: 2025-03-24, "battery flat, swapped, logger rebooted, clock showed
  the right time on the screen so I left it." That's the tell: *local*
  screen time looks right, but the logger is supposed to log UTC.
- GPS cross-check confirms exactly this: offset (logger_ts - gps_ts) is
  0–2s for the whole file until **logger-timestamp 2025-03-24 11:00:01**,
  where it jumps to **-21600s (-6h)** and stays there for the rest of the
  file. -6h is Mountain Standard Time. File also ends at logger-time
  2025-04-11 17:50 instead of 23:50 — same 6h shift, confirming it's a
  constant offset, not a one-off glitch.
- The 72 duplicate-timestamp rows (2025-03-24 10:10–11:40, each timestamp
  appearing twice) are not real dupes: one copy is the genuine pre-reboot
  reading (cold, temp ~0-2°C, ghi=0 — nighttime) and the other is a
  post-reboot reading mislabeled 6h early (warm, temp ~15-18°C, ghi
  500-700 — midday). Confirmed by reading the row pairs directly.
- Decision: **correct**. For every row from 2025-03-24 11:00:01 (logger
  time) onward, add 6 hours to get true UTC. After that correction the
  "duplicate" timestamps resolve themselves (the corrected post-reboot rows
  land at 2025-03-24 16:10–17:40, no longer colliding with the pre-reboot
  rows), and the file's real UTC span extends to 2025-04-11 23:50 like
  every other station.

### S07 — Riverbend Farm (1525 m)
- Log: 2025-03-26, "old anemometer cracked, fitted new one, different
  brand, same port, spinning fine."
- Checked wind_kmh mean/std for 7 days before vs after: **12.3±8.8 km/h
  (before) → 2.5±2.3 km/h (after)**. That's roughly a 5x drop in both mean
  and spread in a single day with no corresponding change at neighboring
  stations (S04/S06 wind stayed in the same range across 03-26). "Different
  brand, same port" is exactly the setup for a scale/calibration mismatch
  the volunteer wouldn't notice ("spinning fine" only confirms it moves, not
  that it reads right).
- Decision: **flag as a hard calibration break, do not correct**. There's
  no reference to derive a conversion factor from (no overlap period with
  both sensors running), so treat 2025-03-26 onward as a different
  instrument series — comparable within itself, not comparable to the
  pre-03-26 period. Don't try to scale it to match the old sensor's mean;
  that would be fabricating a calibration that was never measured.

### S08 — Plains Grange Hall (1437 m)
- Log: 2025-03-17, "data stopped since yesterday morning, topped up SIM,
  came back in the evening." Log: 2025-04-05, "website showed the same day
  twice? ignored, probably the website."
- GPS offsets for S08 are clean (0-2s throughout) — rules out a clock
  problem, confirms both issues are telemetry/file-handling, matching the
  volunteer's own explanation.
- Exact gap found: **2025-03-16 14:00 → 2025-03-18 01:30** (214 missing
  10-min intervals, ~35.7h missing). Decision: **exclude** (leave as gap,
  don't interpolate — too long, spans a full day/night cycle).
- Exact duplication found: **2025-04-05 00:00 through end of that day**,
  288 rows each appearing twice (the entire day appended a second time).
  Sharp discontinuity at the seam: temp 26.3→2.9°C, pressure 860.1→862.1,
  ghi 566→119 in one tick. Decision: **exclude the second copy** of
  2025-04-05 (keep the first occurrence of each timestamp — standard
  "duplicate upload" pattern, not a clock issue, nothing to correct).

## By-hand solar-noon calculation for S04 (pen and paper)

Station: S04, lat 39.754°N, lon -105.146°W (west is negative).

**Step 1 — longitude → mean solar time offset from UTC.**
Each 15° of longitude is 1 hour. West longitude means local time lags UTC.

    offset = 105.146° / 15 = 7.00973... hours
           = 7 h + 0.00973*60 min = 7 h 0.584 min ≈ 7h 00m 35s

So local **mean** solar noon (12:00 local mean time) falls at:

    UTC = 12:00:00 + 7:00:35 = 19:00:35 UTC

**Step 2 — equation of time (EoT) correction**, apparent (true sun) vs mean
(clock) solar time. Apparent = Mean + EoT. Approximate EoT values for the
data window (standard tables, nearest-minute):

| date | EoT (min) |
|---|---|
| 2025-03-01 | -12.5 |
| 2025-03-21 (equinox) | -7.5 |
| 2025-04-01 | -3.6 |
| 2025-04-11 | -0.7 |

Apparent solar noon is when apparent time = 12:00, i.e. mean time =
12:00 - EoT, so:

    UTC_apparent_noon = 19:00:35 - EoT

| date | UTC apparent solar noon |
|---|---|
| 2025-03-01 | 19:00:35 + 12:30 = **19:13:05** |
| 2025-03-21 | 19:00:35 + 07:30 = **19:08:05** |
| 2025-04-01 | 19:00:35 + 03:36 = **19:04:11** |
| 2025-04-11 | 19:00:35 + 00:42 = **19:01:17** |

So over the 6-week pack, S04's true solar noon should drift from about
**19:13 UTC** (start of March) down to about **19:01 UTC** (mid-April) — a
~12-minute drift, entirely from the equation of time (longitude offset is
fixed).

**Cross-check against the data (separate from the GPS check, same
conclusion):** per-day GHI maximum is too noisy to use directly (cloud
cover moves the instantaneous peak anywhere from 17:20 to 21:30 UTC day to
day). Averaging GHI by time-of-day across all 6 weeks instead gives a
smooth peak in the **18:30–19:00 UTC** range — consistent with the
calculated 19:01–19:13 window given how flat the irradiance curve is near
solar noon (a few minutes of smoothing bias is expected). This agrees with
the GPS-based clock check (S04 offset stays within 0–2s of GPS time all
6 weeks) — two independent methods, same answer: **S04's clock has no
timezone or offset problem.**
