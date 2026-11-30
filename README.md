# Atharva Funde

 atharvafunde26@gmail.com

 Video Link: https://drive.google.com/file/d/1W_gcO4ChLCHfcnJkk8pZjaJAzPSpbUzM/view?usp=sharing

 Run: python checker.py path/to/ridgeline_data_pack

# Ridgeline Weather Network — data checker

A volunteer-run network of 8 weather stations sent in six weeks of 10-minute
data plus raw GPS sentences and a maintenance notebook. This repo profiles
that data, cross-checks it against the GPS logs and the maintenance notes,
and turns the result into `flags.csv` (one row per real problem found) and
`report.html` (the two decisions the network coordinator actually needs to
make).

## Run it

```
python checker.py path/to/data_pack
```

- `path/to/data_pack` is the folder containing `stations.csv`, `data/*.csv`
  and `gps/*.nmea` (or a flatter layout with the CSV/NMEA files directly in
  the folder — the checker looks for both).
- Writes `flags.csv` into whatever directory you ran the command from, not
  into the data pack folder.
- Needs Python 3.9+ and `pandas`/`numpy` (`pip install pandas numpy`).
- Nothing in the code is keyed to a specific station id or date — it reads
  whatever stations are present in the pack and runs the same checks on
  each one. Verified by running it against two reshuffled fake packs (one
  flat layout, one nested, both with renamed station ids and no/altered
  `stations.csv`) from an unrelated working directory; same findings came
  back under the new ids both times.

## What each check does

| Check | What it flags |
|---|---|
| `check_gaps` | Stretches of missing 10-min readings — no row at all, not even a bad one. |
| `check_duplicate_timestamps` | A timestamp appearing twice. If the two copies are identical, it's a re-upload (drop the repeat). If they differ, it's cross-checked against the clock-offset window below — usually the same root cause. |
| `check_out_of_range` | Physically impossible values (e.g. humidity > 100%, temperature outside roughly [-40, 45]°C). Pressure uses a station-specific band from its elevation (barometric formula), not one fixed range for every station. |
| `check_stuck_runs` | A channel holding exactly the same value for too long to be real at 10-minute resolution (2h for most channels; 18h for `ghi_wm2 == 0`, since that's a plausible night length, not a fault). |
| `check_clock_offset` | Compares each station's logger timestamp against its own GPS log (`$GPRMC` sentences). Flags a sustained offset (not just a second or two of NMEA write latency) as a clock problem, with the correction to apply. |
| `check_abrupt_offsets` | A single-tick jump in pressure/temp/humidity far outside that channel's own noise that then *persists* instead of reverting — the signature of an uncalibrated sensor swap. Classified as `correct` (apply the offset) or `keep` (spread changed too, not just the level — no safe conversion factor) based on whether the before/after variability still matches. |
| `check_variance_regime_changes` | A channel (currently just `wind_kmh`) whose day-to-day spread collapses or jumps and *stays* that way for several days running — a replacement sensor with a different scale, not weather. Always `keep`, never auto-corrected, since there's no overlap period to derive a conversion factor from. |

Full reasoning and evidence for every threshold is in
`history/phase1_rules.md` (written before any of this code existed) and
`history/003_phase2-checker.md` (what changed once the first-pass version
turned out to be too noisy, and why).

## What I didn't get to / known gaps

- The checker only *reports* problems (`flags.csv`); it doesn't write out a
  cleaned/corrected copy of the data pack. That's a deliberate scope call —
  the coordinator decides what "good enough" means, the checker just gives
  them the evidence.
- S04's rain gauge had a bird's nest in the funnel until 2025-04-02 — a
  blocked funnel would *under*-report rain, which looks the same as a real
  dry spell in 10-minute totals. I couldn't find a way to isolate or
  quantify this from the data alone, so it's a caveat in `report.html`, not
  a row in `flags.csv` (the checker doesn't fabricate a flag it can't point
  at evidence for).
- Same story for S04's fence repaint near the radiation shield: checked for
  a reflected-heat bias in temp/GHI, found nothing bigger than ordinary
  day-to-day noise, so nothing was excluded — but a small bias that's
  smaller than the noise floor wouldn't be caught by this method either.
- The variance-regime-change check is currently only wired up for
  `wind_kmh`, since that's the only channel with evidence of this failure
  mode in this pack. It would need similar tuning (and more example data)
  before trusting it on other channels.
- No automated tests beyond running the checker against the real pack and
  two hand-built fake packs with reshuffled station ids/layouts (see
  `history/003_phase2-checker.md`) — there isn't a second real-world pack
  to validate against yet.

## Repo layout

- `checker.py` — the checker described above.
- `flags.csv` — its output for the real data pack.
- `report.html` — the coordinator-facing report (open in a browser, or
  print to A4).
- `DECISIONS.md` — the five reflection questions from the brief.
- `history/` — a dated log of each development step (prompt → result),
  including the dead ends, kept separate from `ai_logs/` (raw chat
  exports).
