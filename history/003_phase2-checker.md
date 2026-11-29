# 003 — Phase 2: checker.py, flags.csv, genericity stress test

**Phase:** 2
**Date:** 2026-11-29

## Prompt
Phase 2 goal: a working, generic, one-command checker. Implement
`checker.py` applying the Phase 1 rules, emit `flags.csv` with the exact
required columns, eyeball every flagged row against the raw data/log, kill
false positives, catch misses, and stress-test genericity by renaming/
duplicating a station's CSV into a fake second-pack layout. Commit
incrementally.

Also read the assignment brief PDF for the first time in this phase to get
the exact `flags.csv` column spec (station_id, channel, start_utc, end_utc,
issue, action, note) and the "any layout, one command, writes into the cwd,
no hardcoded station ids" requirement.

## Result
Built `checker.py` in three commits:
1. Scaffolding — config/thresholds (each with its reasoning noted inline),
   generic pack discovery (handles `data/`+`gps/` subdirs or a flat layout,
   `stations.csv` optional), CSV/NMEA parsing.
2. Flag logic — gaps, duplicate timestamps, out-of-range (elevation-
   adjusted pressure via the barometric formula), stuck-value runs, GPS
   clock-offset detection, and a first-pass generic "level-shift" detector
   for calibration changes.
3. Tuning pass, after running and eyeballing the output against
   `history/phase1_rules.md`:
   - The first-pass level-shift detector (daily-median-diff across 4
     channels) produced 311 flags, 263 of them noise — it couldn't tell an
     uncalibrated sensor swap from ordinary multi-day weather drift.
     Replaced it with two narrower detectors: `check_abrupt_offsets` (a
     single-tick jump far outside the channel's own noise floor that then
     *persists* — catches S02's pressure swap) and
     `check_variance_regime_changes` (day-to-day spread collapses/jumps
     and *stays* changed for 3+ consecutive days — catches S07's
     anemometer swap; this one is always `keep`, never `correct`, since a
     scale change has no safe automatic conversion factor).
   - Found and fixed two bugs by eyeballing: downstream checks were
     running on the raw (non-deduplicated) frame, so S08's duplicated day
     was briefly double-counting into other checks' run-lengths. And the
     offset/variance detectors had no awareness of flags raised elsewhere,
     so they re-explained the same root cause a second, contradictory way
     — S05's saturated humidity sensor *recovering* looked like a "sensor
     swap" to the offset detector, and S06's clock-reset diurnal mismatch
     looked like a pressure recalibration. Fixed by masking already-
     flagged out-of-range values before diffing, and skipping any
     candidate that falls inside an already-detected clock-offset window.
   - Also merged out-of-range breaches that are ≤3h apart into one
     incident (S05's flickering saturated sensor was fragmenting into ~29
     near-duplicate rows for what is clearly one ongoing fault).
   - Net effect on the real pack: 311 → 17 flags. Every remaining flag
     matches a finding already evidenced in `history/phase1_rules.md` — no
     new mystery flags, nothing from Phase 1 dropped. Confirmed
     separately: S01 and S04 get zero flags, matching Phase 1's conclusion
     that neither had anything solid enough to flag.

Stress-tested genericity (temporary, not committed — copies deleted right
after the test): built two fake packs from copies of real station files —
one flat layout (`ZZ9.csv`/`WIND1.csv` directly in the folder, no
`data/`/`gps/` subdirs, no `stations.csv`) and one nested layout
(`data/ALPHA.csv` + `gps/ALPHA.nmea` + a `stations.csv` row renamed to
`ALPHA`/`BRAVO`). Ran `checker.py` against both from an unrelated `/tmp`
cwd. Same findings came back under the new IDs in both layouts, and
`flags.csv` landed in `/tmp` (the cwd), not inside either fake pack folder
— confirms nothing is keyed to a specific station id, date, or directory
layout, and the pressure-range fallback (no `stations.csv` → generic band)
works.

Committed: `.gitignore` (keeps the data pack and the brief PDF out of the
repo), `checker.py` in three incremental commits, and this history entry.
`flags.csv` for the real pack is committed separately as the Phase 2
deliverable.
