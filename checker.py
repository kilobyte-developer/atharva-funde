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
