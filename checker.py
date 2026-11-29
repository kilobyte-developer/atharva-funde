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

# Level-shift (apparent recalibration / sensor swap) detection: minimum jump
# in a channel's daily median to even consider it, and how many following
# days it must stay shifted by (to rule out a normal multi-day weather swing
# that happens to straddle a day boundary).
LEVEL_SHIFT_CHANNELS = {
    "pressure_hpa": 5.0,
    "wind_kmh": 3.0,
    "temp_c": 8.0,
    "rh_pct": 15.0,
}
LEVEL_SHIFT_PERSIST_DAYS = 2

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


def contiguous_blocks(timestamps, interval_min):
    """Groups a sorted iterable of timestamps into (start, end, count)
    blocks where consecutive entries are exactly one interval apart."""
    ts = sorted(timestamps)
    if not ts:
        return []
    step = pd.Timedelta(minutes=interval_min)
    blocks = []
    start = prev = ts[0]
    count = 1
    for t in ts[1:]:
        if t - prev <= step:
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


def check_out_of_range(df, elevation_m):
    flags = []
    for channel, (lo, hi) in PHYSICAL_RANGES.items():
        if channel not in df.columns:
            continue
        s = df[channel]
        bad = s[(s < lo) | (s > hi)]
        if bad.empty:
            continue
        for start, end, count in contiguous_blocks(df.loc[bad.index, "timestamp_utc"], 10):
            flags.append(dict(
                channel=channel, start=start, end=end,
                issue="out-of-range value", action="exclude",
                note=f"{count} reading(s) outside the physical range "
                     f"[{lo}, {hi}] for {channel} "
                     f"(min={bad.min():.1f}, max={bad.max():.1f} in this "
                     f"block); looks like a sensor error code, not weather.",
            ))

    if "pressure_hpa" in df.columns:
        lo, hi = expected_pressure_range(elevation_m)
        s = df["pressure_hpa"]
        bad = s[(s < lo) | (s > hi)]
        if not bad.empty:
            for start, end, count in contiguous_blocks(df.loc[bad.index, "timestamp_utc"], 10):
                flags.append(dict(
                    channel="pressure_hpa", start=start, end=end,
                    issue="out-of-range value", action="exclude",
                    note=f"{count} reading(s) outside the elevation-adjusted "
                         f"pressure band [{lo:.0f}, {hi:.0f}] hPa "
                         f"(min={bad.min():.1f}, max={bad.max():.1f}).",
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


def check_level_shifts(df):
    flags = []
    for channel, min_jump in LEVEL_SHIFT_CHANNELS.items():
        if channel not in df.columns:
            continue
        daily = df.set_index("timestamp_utc")[channel].resample("1D").median()
        if len(daily) < LEVEL_SHIFT_PERSIST_DAYS + 2:
            continue
        diffs = daily.diff()
        for i in range(1, len(daily)):
            d = diffs.iloc[i]
            if pd.isna(d) or abs(d) < min_jump:
                continue
            look = min(LEVEL_SHIFT_PERSIST_DAYS, len(daily) - i - 1)
            if look < 1:
                continue
            after_level = daily.iloc[i:i + 1 + look].median()
            before_level = daily.iloc[max(0, i - LEVEL_SHIFT_PERSIST_DAYS):i].median()
            if abs(after_level - before_level) < min_jump:
                continue  # reverted — a weather swing, not a sustained shift

            boundary = daily.index[i]
            window = df[(df.timestamp_utc >= boundary - pd.Timedelta(days=1)) &
                        (df.timestamp_utc <= boundary + pd.Timedelta(days=1))]
            step = window[channel].diff().abs()
            if step.notna().any() and step.max() >= min_jump * 0.5:
                exact_tick = window.timestamp_utc.iloc[step.values.argmax()]
            else:
                exact_tick = boundary

            pre = df.loc[df.timestamp_utc < exact_tick, channel].tail(
                int(7 * 24 * 60 / 10))
            post = df.loc[df.timestamp_utc >= exact_tick, channel].head(
                int(7 * 24 * 60 / 10))
            std_ratio = (post.std() / pre.std()) if pre.std() else np.nan
            offset = post.median() - pre.median()

            if pd.notna(std_ratio) and 0.4 <= std_ratio <= 2.5:
                action = "correct"
                note = (f"{channel} daily median steps by {offset:+.1f} "
                        f"around {fmt(exact_tick)} and stays there "
                        f"(spread before/after is similar, ratio "
                        f"{std_ratio:.2f}) — looks like an additive sensor "
                        f"offset from a swap/recalibration. Subtract "
                        f"{offset:+.1f} from {channel} from this point "
                        f"onward to align with the pre-shift baseline.")
            else:
                ratio_txt = f"{std_ratio:.2f}" if pd.notna(std_ratio) else "n/a"
                note = (f"{channel} daily median steps by {offset:+.1f} "
                        f"around {fmt(exact_tick)} AND the spread changes "
                        f"a lot too (std ratio {ratio_txt}) — looks like a "
                        f"different instrument, not just an offset. No "
                        f"overlap period to derive a conversion factor, so "
                        f"not auto-corrected.")
                action = "keep"

            flags.append(dict(
                channel=channel, start=exact_tick, end=df.timestamp_utc.max(),
                issue="apparent sensor/calibration change", action=action,
                note=note,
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
    all_flags += check_gaps(df, interval_min)
    all_flags += check_duplicate_timestamps(df, interval_min, channel_cols, clock_windows)
    all_flags += check_out_of_range(df, elevation_m)
    all_flags += check_stuck_runs(df, interval_min)
    all_flags += clock_flags
    all_flags += check_level_shifts(df)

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
    out.to_csv("flags.csv", index=False)
    print(f"Wrote {len(out)} flags to flags.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
