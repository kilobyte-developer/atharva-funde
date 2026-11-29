# 002 — Phase 1: profiling, GPS cross-check, maintenance log cross-reference

**Phase:** 1
**Date:** 2026-11-29

## Prompt
Phase 1 goal: know the data cold and have flag rules written down before any
checker code exists. Profile each `Sxx.csv` (gaps, dup/irregular timestamps,
stuck values, out-of-range spikes, NaNs), parse `gps/Sxx.nmea` and compare GPS
time vs logger timestamp per station, cross-reference every maintenance log
entry against the data around that date/station, and do the by-hand
solar-noon calc for S04. Output is notes only — no repo deliverables yet.

## Result
Ran ad-hoc pandas profiling scripts from the scratchpad (not committed) over
all 8 stations plus all 8 GPS logs. Full findings and the resulting flag
rules are written up in [`phase1_rules.md`](phase1_rules.md) in this folder.
The by-hand solar-noon arithmetic for S04 is included there too.

Headline findings, one per station:

- **S01** — clean. GHI=0 overnight blocks are legitimate night, not stuck
  sensor (checked against local sunrise/sunset — station is far west in its
  UTC offset so sunrise is ~12:40 UTC). Snow-in entry (03-31) has no
  measurable effect on the record (GHI ramp that day matches neighboring
  clear days almost exactly) — nothing to flag.
- **S02** — pressure board swap (log: 2025-03-21, ~11:00). Real step
  discontinuity found at **17:20 UTC same day**: 836.0→842.5 hPa in one
  10-min tick, no corresponding weather signal. Daily mean pressure before
  vs after the swap: 828.5 → 840.8 hPa. This is an uncalibrated sensor swap
  — a constant offset bias from 03-21 17:20 onward, not noise.
- **S03** — not in the maintenance log, found independently: single-tick
  spikes to exactly **-40.0** and **85.0 °C** (classic digital-sensor
  min/max clamp values), each reverting next tick. Also a genuine stuck
  sensor: temp pinned at exactly 6.5°C for **2025-03-17 10:10 → 2025-03-21
  14:00** (~80h), too long and too round a number to be real.
- **S04** — fence repaint near the shield (log: 2025-03-15). Checked for
  albedo-driven bias (noon temp, daytime-mean GHI, before/after): no
  detectable step at the resolution of daily means. Logged as low-confidence
  — keep as-is, flag only as a caveat, not an excl/correct case.
- **S05** — humidity sensor saturation (log: 2025-03-10, "humidity says 100
  all week"). Actual window is wider than the log's casual date:
  **2025-03-06 13:50 → 2025-03-11**, plus brief recurrences on 03-30,
  03-31, 04-04. Values drift 100→105%, i.e. not a flat stuck-value, a
  saturated/condensing sensor riding past its ceiling.
- **S06** — battery/reboot (log: 2025-03-24, "clock showed the right time on
  the screen so I left it" — the tell). GPS cross-check nails it: offset
  jumps from ~0s to exactly **-21600s (-6h)** at logger-timestamp
  2025-03-24 11:00:01, and stays there for the rest of the file (file ends
  at logger-time 17:50 instead of 23:50 — same 6h shift). The 72 duplicate
  timestamp rows are the real pre-reboot readings (cold, GHI=0) sitting
  alongside post-reboot readings mislabeled 6h early (warm, GHI>0) —
  confirmed by inspecting the row pairs directly. Volunteer read the
  logger's on-screen *local* time (UTC-6) and assumed it was UTC.
- **S07** — anemometer swap (log: 2025-03-26, different brand). Wind speed
  mean/std 7 days before vs after: 12.3±8.8 km/h → 2.5±2.3 km/h. Far too
  large and too sudden to be weather — new sensor reads on a different
  scale, not cross-calibrated against the old one.
- **S08** — SIM gap (log: 2025-03-17) and "showed the same day twice" (log:
  2025-04-05). GPS offsets are clean (no clock jump like S06), confirming
  these are network/telemetry issues, not clock issues. Found exact extents:
  gap **2025-03-16 14:00 → 2025-03-18 01:30** (214 missing intervals,
  ~35.7h); duplicated day **2025-04-05 00:00 → 2025-04-05 end** (288 rows,
  i.e. the whole day appended twice) with a sharp discontinuity at the
  duplicate boundary (temp 26.3→2.9°C, GHI 566→119).

Also learned: a single global physical range for `pressure_hpa` is wrong —
stations span 1437–2913 m elevation, so expected station pressure runs
~700–855 hPa by the barometric formula, not one fixed band. Several "out of
range" hits from the first-pass profiler were just this — false positives,
not real spikes — once checked against each station's elevation.

GPS vs logger clock check (all 8 stations, offsets at `$GPRMC` fixes): every
station except S06 stays within 0–2 s of GPS time for the whole 6 weeks
(NMEA write latency, not drift). S06 is the only real clock fault.
