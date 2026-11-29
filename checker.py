#!/usr/bin/env python3
"""
Ridgeline weather network data checker.

Usage:
    python checker.py <pack_folder>

Reads <pack_folder>/stations.csv (optional), <pack_folder>/data/*.csv and
<pack_folder>/gps/*.nmea (both optional directory names — see
discover_station_files / discover_gps_files), and writes flags.csv into the
CURRENT WORKING DIRECTORY (not into the pack folder), one row per problem
found, with columns: station_id, channel, start_utc, end_utc, issue, action,
note.

Nothing here is keyed off a specific station id or date — every rule reads
its working set of stations from whatever files are present in the pack
folder, so the same code runs on any pack in the same format.
"""
import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Config / assumptions. Every threshold here is a judgement call; see
# DECISIONS.md and history/phase1_rules.md for the evidence each is based on.
# ---------------------------------------------------------------------------

DEFAULT_INTERVAL_MIN = 10

# Physically-impossible bounds, generous enough not to clip real weather.
# pressure_hpa is handled separately (depends on station elevation).
PHYSICAL_RANGES = {
    "temp_c": (-39.9, 44.9),
    "rh_pct": (0.0, 100.0),
    "wind_kmh": (0.0, 200.0),
    "wind_dir_deg": (0.0, 360.0),
    "rain_mm": (0.0, 50.0),       # per 10-min tick
    "ghi_wm2": (0.0, 1400.0),
}

# Fallback pressure band when a station's elevation is unknown.
PRESSURE_RANGE_FALLBACK = (550.0, 900.0)
# Band around the elevation-implied station pressure (barometric formula).
PRESSURE_MARGIN_HPA = 40.0

# Minimum length of a constant-value run to call it "stuck", per channel.
# rain_mm is deliberately absent: 0 mm for days is normal, not a fault.
STUCK_MIN_HOURS = {
    "temp_c": 2.0,
    "pressure_hpa": 2.0,
    "rh_pct": 2.0,
    "wind_kmh": 2.0,
    "wind_dir_deg": 2.0,
    "ghi_wm2_nonzero": 2.0,
    # ghi_wm2 == 0 for a long stretch is a normal night; only flag it if the
    # stretch is longer than any plausible night at these latitudes.
    "ghi_wm2_zero": 18.0,
}

# GPS vs logger clock: normal NMEA write latency is ~0-2s. Anything beyond
# this is a real clock problem, not jitter.
CLOCK_OFFSET_JUMP_S = 300

# Abrupt-offset detection (e.g. an uncalibrated sensor board swap): flags a
# single 10-min tick whose jump is both far outside this channel's normal
# tick-to-tick noise (robust z-score) AND bigger than this absolute floor —
# the floor alone stops a near-constant series (tiny noise) from making
# everything look like an outlier. Only checked on channels where a sensor
# swap plausibly shows up as a constant additive offset.
ABRUPT_OFFSET_CHANNELS = {
    "pressure_hpa": 3.0,
    "temp_c": 4.0,
    "rh_pct": 8.0,
}
ABRUPT_OFFSET_Z = 10.0          # multiple of robust (MAD-based) std of diffs
ABRUPT_OFFSET_WINDOW_DAYS = 3   # pre/post windows used to test persistence

# Variance-regime-change detection (e.g. a replacement sensor with a very
# different noise/scale character, like S07's anemometer): flags a channel
# whose day-to-day std ratio (trailing 3 days vs leading 3 days) stays
# beyond these bounds for several consecutive day-boundaries in a row — a
# single noisy/calm day is normal weather, a sustained run of them isn't.
VARIANCE_SHIFT_CHANNELS = ["wind_kmh"]
VARIANCE_SHIFT_RATIO_LOW = 0.4
VARIANCE_SHIFT_RATIO_HIGH = 2.5
VARIANCE_SHIFT_MIN_RUN_DAYS = 3

DATE_FMT = "%Y-%m-%d %H:%M"


# ---------------------------------------------------------------------------
# Discovery / parsing
# ---------------------------------------------------------------------------

def discover_station_files(pack_dir):
    """station_id -> csv path. Looks in <pack>/data/*.csv first, falls back
    to any *.csv directly in <pack> (excluding stations.csv) so the checker
    still works on a pack laid out slightly differently."""
    candidates = sorted(glob.glob(os.path.join(pack_dir, "data", "*.csv")))
    if not candidates:
        candidates = sorted(
            p for p in glob.glob(os.path.join(pack_dir, "*.csv"))
            if os.path.basename(p).lower() != "stations.csv"
        )
    return {os.path.splitext(os.path.basename(p))[0]: p for p in candidates}


def discover_gps_files(pack_dir):
    """station_id -> nmea path, same fallback idea as discover_station_files."""
    candidates = sorted(glob.glob(os.path.join(pack_dir, "gps", "*.nmea")))
    if not candidates:
        candidates = sorted(glob.glob(os.path.join(pack_dir, "*.nmea")))
    return {os.path.splitext(os.path.basename(p))[0]: p for p in candidates}


def load_stations_meta(pack_dir):
    """station_id -> {lat, lon, elevation_m, interval_min}. Returns {} if
    stations.csv isn't present or doesn't have the expected columns."""
    path = os.path.join(pack_dir, "stations.csv")
    if not os.path.exists(path):
        return {}
    try:
        meta = pd.read_csv(path)
    except Exception:
        return {}
    if "station_id" not in meta.columns:
        return {}
    out = {}
    for _, row in meta.iterrows():
        out[row["station_id"]] = {
            "lat": row.get("lat"),
            "lon": row.get("lon"),
            "elevation_m": row.get("elevation_m"),
            "interval_min": row.get("logger_interval_min", DEFAULT_INTERVAL_MIN),
        }
    return out


def load_station_csv(path):
    df = pd.read_csv(path, parse_dates=["timestamp_utc"])
    return df.sort_values("timestamp_utc").reset_index(drop=True)


def parse_nmea(path):
    """Parses $GPRMC sentences into (logger_dt, gps_dt, offset_s) rows.
    offset_s = logger_dt - gps_dt in seconds. Skips anything it can't parse
    instead of failing the whole run."""
    rows = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or "," not in line:
                continue
            logger_ts, _, rest = line.partition(",")
            fields = rest.split(",")
            if not fields or fields[0] != "$GPRMC":
                continue
            if len(fields) < 10:
                continue
            time_s, date_s = fields[1], fields[9]
            if not time_s or not date_s:
                continue
            try:
                hh, mm, ss = int(time_s[0:2]), int(time_s[2:4]), int(float(time_s[4:]))
                dd, mo, yy = int(date_s[0:2]), int(date_s[2:4]), 2000 + int(date_s[4:6])
                gps_dt = pd.Timestamp(yy, mo, dd, hh, mm, ss)
                logger_dt = pd.Timestamp(logger_ts)
            except (ValueError, IndexError):
                continue
            rows.append((logger_dt, gps_dt, (logger_dt - gps_dt).total_seconds()))
    return pd.DataFrame(rows, columns=["logger_dt", "gps_dt", "offset_s"])


def expected_pressure_range(elevation_m):
    if elevation_m is None or (isinstance(elevation_m, float) and np.isnan(elevation_m)):
        return PRESSURE_RANGE_FALLBACK
    p0 = 1013.25 * (1 - 2.25577e-5 * elevation_m) ** 5.25588
    return (p0 - PRESSURE_MARGIN_HPA, p0 + PRESSURE_MARGIN_HPA)


def contiguous_blocks(timestamps, interval_min, merge_gap_min=None):
    """Groups a sorted iterable of timestamps into (start, end, count)
    blocks. Consecutive entries up to merge_gap_min apart (default: one
    interval, i.e. truly back-to-back) are folded into the same block —
    useful for a channel that briefly dips back into range and out again
    during what is really one ongoing incident."""
    ts = sorted(timestamps)
    if not ts:
        return []
    gap = pd.Timedelta(minutes=merge_gap_min if merge_gap_min is not None else interval_min)
    blocks = []
    start = prev = ts[0]
    count = 1
    for t in ts[1:]:
        if t - prev <= gap:
            prev = t
            count += 1
        else:
            blocks.append((start, prev, count))
            start = prev = t
            count = 1
    blocks.append((start, prev, count))
    return blocks


def fmt(ts):
    return pd.Timestamp(ts).strftime(DATE_FMT)


# ---------------------------------------------------------------------------
# Flag-producing checks. Each returns a list of dicts with keys: channel,
# start, end, issue, action, note. station_id is filled in by the caller.
# ---------------------------------------------------------------------------

def check_gaps(df, interval_min):
    full_idx = pd.date_range(df.timestamp_utc.min(), df.timestamp_utc.max(),
                              freq=f"{interval_min}min")
    missing = full_idx.difference(df.timestamp_utc)
    flags = []
    for start, end, count in contiguous_blocks(missing, interval_min):
        hours = count * interval_min / 60.0
        flags.append(dict(
            channel="all", start=start, end=end, issue="data gap",
            action="exclude",
            note=f"{count} missing {interval_min}-min readings "
                 f"({hours:.1f}h) with no rows logged at all.",
        ))
    return flags


def check_duplicate_timestamps(df, interval_min, channel_cols, clock_fix_windows):
    dup_mask = df.duplicated(subset="timestamp_utc", keep=False)
    if not dup_mask.any():
        return []
    identical_ts, differing_ts = [], []
    for ts, g in df[dup_mask].groupby("timestamp_utc"):
        if g[channel_cols].nunique().le(1).all():
            identical_ts.append(ts)
        else:
            differing_ts.append(ts)

    flags = []
    for start, end, count in contiguous_blocks(identical_ts, interval_min):
        flags.append(dict(
            channel="all", start=start, end=end, issue="duplicated rows",
            action="exclude",
            note=f"{count} timestamps each appear twice with identical "
                 f"values (looks like a re-upload); keep the first "
                 f"occurrence, drop the repeat.",
        ))
    for start, end, count in contiguous_blocks(differing_ts, interval_min):
        covered = any(w_start <= start <= w_end or w_start <= end <= w_end
                      for w_start, w_end in clock_fix_windows)
        if covered:
            action = "correct"
            note = (f"{count} timestamps appear twice with different sensor "
                    f"values each time; this coincides with the clock-offset "
                    f"window flagged under channel=metadata — once that "
                    f"correction is applied the collision resolves.")
        else:
            action = "keep"
            note = (f"{count} timestamps appear twice with different sensor "
                     f"values each time (not a simple re-upload) and no "
                     f"matching clock-offset was found in the GPS log; cause "
                     f"unclear from this data alone.")
        flags.append(dict(channel="all", start=start, end=end,
                           issue="duplicate timestamps, differing values",
                           action=action, note=note))
    return flags


def _out_of_range_mask(df, channel, elevation_m):
    """Boolean Series, True where channel is outside its physical bounds
    (elevation-adjusted band for pressure_hpa)."""
    if channel == "pressure_hpa":
        lo, hi = expected_pressure_range(elevation_m)
    elif channel in PHYSICAL_RANGES:
        lo, hi = PHYSICAL_RANGES[channel]
    else:
        return pd.Series(False, index=df.index)
    s = df[channel]
    return (s < lo) | (s > hi)


def check_out_of_range(df, elevation_m):
    flags = []
    channels = set(PHYSICAL_RANGES) | {"pressure_hpa"}
    for channel in channels:
        if channel not in df.columns:
            continue
        bad_mask = _out_of_range_mask(df, channel, elevation_m)
        bad = df.loc[bad_mask, channel]
        if bad.empty:
            continue
        if channel == "pressure_hpa":
            lo, hi = expected_pressure_range(elevation_m)
            range_note = f"the elevation-adjusted pressure band [{lo:.0f}, {hi:.0f}] hPa"
        else:
            lo, hi = PHYSICAL_RANGES[channel]
            range_note = f"the physical range [{lo}, {hi}]"
        # Merge breaches that are close together (<=3h apart) into one
        # incident, even if a reading or two in between briefly fell back
        # in range — e.g. a saturating/condensing sensor flickering around
        # its ceiling is one ongoing fault, not dozens of separate ones.
        for start, end, count in contiguous_blocks(
                df.loc[bad.index, "timestamp_utc"], 10, merge_gap_min=180):
            block_bad = bad[(df.loc[bad.index, "timestamp_utc"] >= start) &
                             (df.loc[bad.index, "timestamp_utc"] <= end)]
            flags.append(dict(
                channel=channel, start=start, end=end,
                issue="out-of-range value", action="exclude",
                note=f"{count} reading(s) of {channel} outside "
                     f"{range_note} between {fmt(start)} and {fmt(end)} "
                     f"(min={block_bad.min():.1f}, max={block_bad.max():.1f}); "
                     f"looks like a sensor error code, not weather.",
            ))
    return flags


def _run_length_encode(series):
    """Yields (value, start_idx, end_idx, length) for consecutive-equal runs."""
    vals = series.to_numpy()
    n = len(vals)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[j + 1] == vals[i]:
            j += 1
        yield vals[i], i, j, j - i + 1
        i = j + 1


def check_stuck_runs(df, interval_min):
    flags = []
    ticks_per_hour = 60.0 / interval_min
    for channel in ("temp_c", "pressure_hpa", "rh_pct", "wind_kmh", "wind_dir_deg"):
        if channel not in df.columns:
            continue
        min_hours = STUCK_MIN_HOURS[channel]
        min_len = int(round(min_hours * ticks_per_hour))
        for value, i0, i1, length in _run_length_encode(df[channel]):
            if length < min_len or pd.isna(value):
                continue
            start, end = df.timestamp_utc.iloc[i0], df.timestamp_utc.iloc[i1]
            flags.append(dict(
                channel=channel, start=start, end=end,
                issue="stuck sensor (constant value)", action="exclude",
                note=f"{channel} held exactly {value} for {length} "
                     f"consecutive readings ({length / ticks_per_hour:.1f}h) "
                     f"— too constant to be a real, continuously-varying "
                     f"channel at 10-minute resolution.",
            ))

    if "ghi_wm2" in df.columns:
        for value, i0, i1, length in _run_length_encode(df["ghi_wm2"]):
            if pd.isna(value):
                continue
            key = "ghi_wm2_zero" if value == 0 else "ghi_wm2_nonzero"
            min_len = int(round(STUCK_MIN_HOURS[key] * ticks_per_hour))
            if length < min_len:
                continue
            start, end = df.timestamp_utc.iloc[i0], df.timestamp_utc.iloc[i1]
            hours = length / ticks_per_hour
            if value == 0:
                flags.append(dict(
                    channel="ghi_wm2", start=start, end=end,
                    issue="ghi stuck at 0 longer than any plausible night",
                    action="keep",
                    note=f"ghi_wm2 read exactly 0 for {hours:.1f}h straight, "
                         f"longer than a night at this latitude — possibly a "
                         f"buried/blocked sensor; kept rather than excluded "
                         f"because it could not be confirmed against another "
                         f"source (see DECISIONS.md).",
                ))
            else:
                flags.append(dict(
                    channel="ghi_wm2", start=start, end=end,
                    issue="stuck sensor (constant non-zero value)",
                    action="exclude",
                    note=f"ghi_wm2 held exactly {value} for {hours:.1f}h "
                         f"straight during what should be a varying daytime "
                         f"signal.",
                ))
    return flags


def check_clock_offset(gps_df, interval_min):
    """Returns (flags, correction_windows). correction_windows is a list of
    (start, end) in logger time that check_duplicate_timestamps uses to
    explain duplicate timestamps caused by a clock reset."""
    if gps_df.empty:
        return [], []
    offsets = gps_df["offset_s"].to_numpy()
    jump_idx = [i for i in range(1, len(offsets))
                if abs(offsets[i] - offsets[i - 1]) >= CLOCK_OFFSET_JUMP_S]
    flags, windows = [], []
    start_i = 0
    for i in jump_idx + [len(offsets)]:
        segment = offsets[start_i:i]
        if len(segment) and (abs(np.median(segment)) >= CLOCK_OFFSET_JUMP_S):
            seg_start = gps_df["logger_dt"].iloc[start_i]
            seg_end = gps_df["logger_dt"].iloc[i - 1]
            offset_h = np.median(segment) / 3600.0
            flags.append(dict(
                channel="metadata", start=seg_start, end=seg_end,
                issue="logger clock offset from GPS time",
                action="correct",
                note=f"Logger timestamp is {offset_h:+.2f}h from GPS UTC "
                     f"for this whole window (median of {len(segment)} "
                     f"GPS fixes) — looks like the logger is reading a "
                     f"local-time clock instead of UTC after a reset. "
                     f"Apply {-offset_h:+.2f}h to these logger timestamps "
                     f"to recover true UTC.",
            ))
            windows.append((seg_start, seg_end))
        start_i = i
    return flags, windows


def _classify_offset(df, channel, tick):
    """Pre/post 7-day std ratio around a flagged tick: similar spread means
    a plain additive offset (safe to correct), a big spread change means a
    different instrument (don't guess at a conversion factor)."""
    window = int(7 * 24 * 60 / 10)
    pre = df.loc[df.timestamp_utc < tick, channel].tail(window)
    post = df.loc[df.timestamp_utc >= tick, channel].head(window)
    std_ratio = (post.std() / pre.std()) if pre.std() else np.nan
    offset = post.median() - pre.median()
    return offset, std_ratio


def _in_any_window(tick, windows, buffer_days=1):
    buf = pd.Timedelta(days=buffer_days)
    return any((w_start - buf) <= tick <= (w_end + buf) for w_start, w_end in windows)


def check_abrupt_offsets(df, interval_min, elevation_m, clock_windows):
    """Single-tick jumps far outside a channel's normal noise that then
    persist (don't revert) — the signature of an uncalibrated sensor swap,
    as opposed to: a transient spike (reverts — excluded below), a jump
    across a data gap (excluded by requiring a true back-to-back tick), a
    swing in/out of an already-flagged out-of-range excursion (excluded by
    masking those values out before differencing), or a jump that's really
    just the signature of a clock-offset problem already flagged under
    channel=metadata (excluded by clock_windows)."""
    step = pd.Timedelta(minutes=interval_min)
    dt = df.timestamp_utc.diff()
    flags = []
    window = int(ABRUPT_OFFSET_WINDOW_DAYS * 24 * 60 / interval_min)

    for channel, floor in ABRUPT_OFFSET_CHANNELS.items():
        if channel not in df.columns:
            continue
        clean = df[channel].mask(_out_of_range_mask(df, channel, elevation_m))
        diffs = clean.diff()
        valid = dt == step
        d = diffs[valid]
        if d.empty:
            continue
        mad = (d - d.median()).abs().median()
        robust_std = 1.4826 * mad if mad > 0 else d.std()
        threshold = max(ABRUPT_OFFSET_Z * robust_std, floor) if robust_std else floor
        candidates = sorted(d[d.abs() >= threshold].index.tolist())

        last_flagged_at = None
        for idx in candidates:
            tick = df.timestamp_utc.iloc[idx]
            if last_flagged_at is not None and (tick - last_flagged_at) <= pd.Timedelta(days=2):
                continue  # same event as the previous candidate, already handled
            if _in_any_window(tick, clock_windows):
                continue  # already explained by a clock-offset flag
            pre = clean.iloc[max(0, idx - window):idx].median()
            post = clean.iloc[idx:idx + window].median()
            jump = diffs.iloc[idx]
            if pd.isna(pre) or pd.isna(post) or abs(post - pre) < abs(jump) * 0.5:
                continue  # reverted shortly after — a transient spike, not a shift
            last_flagged_at = tick

            offset, std_ratio = _classify_offset(df, channel, tick)
            if pd.notna(std_ratio) and 0.4 <= std_ratio <= 2.5:
                action = "correct"
                note = (f"{channel} jumps by {jump:+.1f} in a single "
                        f"{interval_min}-min tick at {fmt(tick)} and stays "
                        f"shifted afterward (spread before/after is similar, "
                        f"std ratio {std_ratio:.2f}) — consistent with an "
                        f"uncalibrated sensor swap. Subtract {offset:+.1f} "
                        f"from {channel} from this point onward to align "
                        f"with the pre-shift baseline.")
            else:
                ratio_txt = f"{std_ratio:.2f}" if pd.notna(std_ratio) else "n/a"
                action = "keep"
                note = (f"{channel} jumps by {jump:+.1f} in a single "
                        f"{interval_min}-min tick at {fmt(tick)} and stays "
                        f"shifted, but the spread also changes a lot (std "
                        f"ratio {ratio_txt}) — looks like a different "
                        f"instrument, not just an offset; no overlap period "
                        f"to derive a conversion factor, so not corrected.")

            flags.append(dict(
                channel=channel, start=tick, end=df.timestamp_utc.max(),
                issue="apparent sensor/calibration change", action=action,
                note=note,
            ))
    return flags


def check_variance_regime_changes(df, elevation_m, clock_windows):
    """A channel whose day-to-day spread (not just mean) changes sharply and
    stays changed for several days running — the signature of a replacement
    sensor with a different scale/noise character (e.g. a different-brand
    anemometer), which can't be fixed with a simple additive correction."""
    flags = []
    for channel in VARIANCE_SHIFT_CHANNELS:
        if channel not in df.columns:
            continue
        clean = df[channel].mask(_out_of_range_mask(df, channel, elevation_m))
        daily_std = clean.groupby(df.timestamp_utc.dt.floor("D")).std()
        n = len(daily_std)
        if n < 2 * VARIANCE_SHIFT_MIN_RUN_DAYS:
            continue
        extreme = []
        for i in range(3, n - 3):
            before = daily_std.iloc[i - 3:i].mean()
            after = daily_std.iloc[i:i + 3].mean()
            ratio = after / before if before and before > 0 else None
            extreme.append(ratio is not None and
                            (ratio <= VARIANCE_SHIFT_RATIO_LOW or
                             ratio >= VARIANCE_SHIFT_RATIO_HIGH))

        run_start, run_len, best_start, best_len = None, 0, None, 0
        for i, flag in enumerate(extreme):
            if flag:
                if run_len == 0:
                    run_start = i
                run_len += 1
                if run_len > best_len:
                    best_len, best_start = run_len, run_start
            else:
                run_len = 0
        if best_len < VARIANCE_SHIFT_MIN_RUN_DAYS:
            continue

        boundary_idx = 3 + best_start
        before = daily_std.iloc[boundary_idx - 3:boundary_idx].mean()
        after = daily_std.iloc[boundary_idx:boundary_idx + 3].mean()
        start = daily_std.index[boundary_idx]
        if _in_any_window(start, clock_windows):
            continue  # already explained by a clock-offset flag
        flags.append(dict(
            channel=channel, start=start, end=df.timestamp_utc.max(),
            issue="apparent instrument change (variance shift)", action="keep",
            note=f"Day-to-day std of {channel} drops/rises sharply at "
                 f"{fmt(start)} ({before:.1f} -> {after:.1f}) and stays "
                 f"that way for at least {best_len} consecutive days — "
                 f"looks like a different sensor with a different scale, "
                 f"not weather. No overlap period with the old sensor to "
                 f"derive a conversion factor, so not auto-corrected.",
        ))
    return flags


# ---------------------------------------------------------------------------
# Per-station orchestration and CLI
# ---------------------------------------------------------------------------

CHANNEL_COLS = ["temp_c", "rh_pct", "pressure_hpa", "wind_kmh",
                "wind_dir_deg", "rain_mm", "ghi_wm2"]


def run_station(station_id, csv_path, gps_path, meta):
    df = load_station_csv(csv_path)
    interval_min = int(meta.get("interval_min", DEFAULT_INTERVAL_MIN) or DEFAULT_INTERVAL_MIN)
    elevation_m = meta.get("elevation_m")
    channel_cols = [c for c in CHANNEL_COLS if c in df.columns]

    gps_df = parse_nmea(gps_path) if gps_path else pd.DataFrame(
        columns=["logger_dt", "gps_dt", "offset_s"])
    clock_flags, clock_windows = check_clock_offset(gps_df, interval_min)

    all_flags = []
    all_flags += check_duplicate_timestamps(df, interval_min, channel_cols, clock_windows)

    # Everything past this point assumes one row per timestamp — a
    # duplicated upload (same timestamp twice with identical values) would
    # otherwise distort run-length/statistics checks downstream. The
    # duplicate check above already reported it against the raw data; here
    # we just need a clean series to check everything else against.
    clean_df = df.drop_duplicates(subset="timestamp_utc", keep="first")

    all_flags += check_gaps(clean_df, interval_min)
    all_flags += check_out_of_range(clean_df, elevation_m)
    all_flags += check_stuck_runs(clean_df, interval_min)
    all_flags += clock_flags
    all_flags += check_abrupt_offsets(clean_df, interval_min, elevation_m, clock_windows)
    all_flags += check_variance_regime_changes(clean_df, elevation_m, clock_windows)

    for flag in all_flags:
        flag["station_id"] = station_id
    return all_flags


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack_folder", help="path to the data pack folder")
    args = parser.parse_args(argv)

    pack_dir = args.pack_folder
    station_files = discover_station_files(pack_dir)
    if not station_files:
        print(f"No station CSVs found under {pack_dir!r} "
              f"(looked in data/*.csv and *.csv)", file=sys.stderr)
        return 1
    gps_files = discover_gps_files(pack_dir)
    stations_meta = load_stations_meta(pack_dir)

    rows = []
    for station_id, csv_path in station_files.items():
        meta = stations_meta.get(station_id, {})
        gps_path = gps_files.get(station_id)
        try:
            flags = run_station(station_id, csv_path, gps_path, meta)
        except Exception as exc:  # one bad station shouldn't kill the run
            print(f"warning: station {station_id} failed: {exc}", file=sys.stderr)
            continue
        rows.extend(flags)

    out = pd.DataFrame(rows, columns=[
        "station_id", "channel", "start", "end", "issue", "action", "note"])
    out = out.rename(columns={"start": "start_utc", "end": "end_utc"})
    if not out.empty:
        out["start_utc"] = out["start_utc"].apply(fmt)
        out["end_utc"] = out["end_utc"].apply(fmt)
        out = out.sort_values(["station_id", "start_utc", "channel"])
    out = out[["station_id", "channel", "start_utc", "end_utc", "issue",
               "action", "note"]]
    out.to_csv("flags.csv", index=False, encoding="utf-8-sig")
    print(f"Wrote {len(out)} flags to flags.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
