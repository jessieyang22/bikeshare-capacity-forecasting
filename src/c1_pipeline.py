"""C1: data pipeline and station reconciliation for the Divvy demand study (DESIGN.md section 6, C1).

Plain-English summary
---------------------
1. Reads every monthly Divvy trip zip from 2021-01 to 2025-10 (the 2025-10 file is read
   only for the ID-change check; it is not used in any model).
2. Divvy changed its station ID scheme in June 2025. Before June 2025 a station has a
   numeric ID such as 13022. From June 2025 the same station has an ID such as CHI00285,
   and the numeric IDs disappear. Using the ID alone would make the 2025 test period look
   empty. So this script builds a crosswalk from each of the 300 legacy stations to the
   new-era IDs, using the station name first and the coordinates (within 150 m) second.
3. Counts ride starts and ride ends per station per clock hour (America/Chicago wall-clock
   time, as printed in the trip files). Rides shorter than 60 seconds and rides that end
   before they start are dropped and counted. Rides with a blank station ID are dropped and
   counted.
4. Writes a small hourly table (only hours with at least one ride) to data/interim/ (not
   committed), and small summary tables to results/ (committed).

Outputs
  data/interim/hourly_counts_300.csv.gz   hour, station (legacy ID), starts, ends   (gitignored)
  results/c1_monthly_counts.csv           per-month row counts and drop counts
  results/c1_crosswalk_300.csv            legacy ID -> new-era station, method, rides matched
  results/c1_id_change_check.csv          share of rides in the 300 set, per month, by ID scheme

Usage:  python3 src/c1_pipeline.py
"""

import csv
import glob
import math
import os
import re
import zipfile
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
RAW = os.path.join(ROOT, "data", "raw", "divvy")
INTERIM = os.path.join(ROOT, "data", "interim")
RESULTS = os.path.join(ROOT, "results")
STATIONS = os.path.join(RESULTS, "station_set_300.csv")
GBFS_MAP = os.path.join(RESULTS, "station_map_300.csv")
CHECK_MONTH_RANGE = ("202101", "202510")
NEW_ERA_START = "202506"  # first month with CHI-format IDs (checked, see README)
MIN_SECONDS = 60
COORD_MAX_M = 150.0
USECOLS = [
    "started_at", "ended_at", "start_station_name", "start_station_id",
    "end_station_name", "end_station_id", "start_lat", "start_lng", "end_lat", "end_lng",
]


def month_files(lo, hi):
    out = []
    for path in sorted(glob.glob(os.path.join(RAW, "*-divvy-tripdata.zip"))):
        m = re.match(r"(\d{6})-divvy-tripdata\.zip$", os.path.basename(path))
        if m and lo <= m.group(1) <= hi:
            out.append((m.group(1), path))
    return out


def read_month(path):
    z = zipfile.ZipFile(path)
    name = [n for n in z.namelist() if n.endswith(".csv") and not n.startswith("__")][0]
    df = pd.read_csv(z.open(name), usecols=USECOLS, dtype=str)
    return df


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_legacy_300():
    st = pd.read_csv(STATIONS, dtype={"start_station_id": str})
    mp = pd.read_csv(GBFS_MAP, dtype={"legacy_station_id": str})
    # mean legacy coordinates from 2021-2024 starts (computed in station_map.py)
    mp = mp.rename(columns={"legacy_station_id": "legacy_id", "legacy_name": "legacy_name"})
    st = st.rename(columns={"start_station_id": "legacy_id", "most_common_name": "legacy_name"})
    st = st.merge(mp[["legacy_id", "mean_start_lat", "mean_start_lng"]], on="legacy_id", how="left")
    return st[["legacy_id", "legacy_name", "starts_2021_2024", "mean_start_lat", "mean_start_lng"]]


def build_crosswalk(legacy):
    """Map each legacy station to the new-era station name (and new IDs) used from 2025-06."""
    new_rows = []
    for m, path in month_files(NEW_ERA_START, "202510"):
        df = read_month(path)
        for side in ("start", "end"):
            sub = df[[f"{side}_station_name", f"{side}_station_id", f"{side}_lat", f"{side}_lng"]].dropna(
                subset=[f"{side}_station_name", f"{side}_station_id"]
            )
            sub.columns = ["name", "new_id", "lat", "lng"]
            sub = sub.assign(lat=sub.lat.astype(float), lng=sub.lng.astype(float))
            new_rows.append(sub)
    allnew = pd.concat(new_rows, ignore_index=True)
    allnew = allnew.dropna(subset=["lat", "lng"])
    # per new-era name: most common ID and mean coordinates
    by_name = (
        allnew.groupby("name")
        .agg(new_id=("new_id", lambda s: s.value_counts().index[0]), lat=("lat", "mean"), lng=("lng", "mean"), n=("name", "size"))
        .reset_index()
    )
    name_index = {r["name"]: r for _, r in by_name.iterrows()}
    assigned_names = set()
    rows = []
    unmatched = []
    for _, s in legacy.iterrows():
        hit = name_index.get(s.legacy_name)
        if hit is not None and hit["name"] not in assigned_names:
            assigned_names.add(hit["name"])
            rows.append(dict(legacy_id=s.legacy_id, legacy_name=s.legacy_name, new_name=hit["name"],
                             new_id=hit["new_id"], method="name_exact", distance_m=0.0, new_era_rides=int(hit["n"])))
        else:
            unmatched.append(s)
    # coordinate fallback for unmatched legacy stations (nearest new-era station within 150 m)
    for s in unmatched:
        best = None
        if pd.notna(s.mean_start_lat):
            for _, r in by_name.iterrows():
                if r["name"] in assigned_names:
                    continue
                d = haversine_m(s.mean_start_lat, s.mean_start_lng, r["lat"], r["lng"])
                if d <= COORD_MAX_M and (best is None or d < best[0]):
                    best = (d, r)
        if best is not None:
            d, r = best
            assigned_names.add(r["name"])
            rows.append(dict(legacy_id=s.legacy_id, legacy_name=s.legacy_name, new_name=r["name"],
                             new_id=r["new_id"], method="nearest_within_150m", distance_m=round(d, 1),
                             new_era_rides=int(r["n"])))
        else:
            rows.append(dict(legacy_id=s.legacy_id, legacy_name=s.legacy_name, new_name="", new_id="",
                             method="unmatched", distance_m=np.nan, new_era_rides=0))
    cw = pd.DataFrame(rows)
    return cw


def main():
    os.makedirs(INTERIM, exist_ok=True)
    legacy = load_legacy_300()
    cw = build_crosswalk(legacy)
    cw.to_csv(os.path.join(RESULTS, "c1_crosswalk_300.csv"), index=False)
    print("crosswalk methods:", cw.method.value_counts().to_dict())

    name_to_legacy = {r.new_name: r.legacy_id for r in cw.itertuples() if r.new_name}
    legacy_ids = set(legacy.legacy_id)
    matched_legacy = set(cw.loc[cw.method != "unmatched", "legacy_id"])

    # hour-level counts keyed by legacy ID
    pieces = []  # per-month hour x station counts, combined at the end
    monthly = []
    id_check = []
    for m, path in month_files(*CHECK_MONTH_RANGE):
        df = read_month(path)
        n_rows = len(df)
        start_ts = pd.to_datetime(df.started_at, format="ISO8601", errors="coerce")
        end_ts = pd.to_datetime(df.ended_at, format="ISO8601", errors="coerce")
        dur = (end_ts - start_ts).dt.total_seconds()
        bad_time = start_ts.isna() | end_ts.isna()
        short = (dur < MIN_SECONDS) & ~bad_time
        neg = (dur < 0) & ~bad_time
        blank_start = df.start_station_id.isna() | (df.start_station_id.str.strip() == "")
        blank_end = df.end_station_id.isna() | (df.end_station_id.str.strip() == "")
        keep = ~bad_time & ~short
        is_new = m >= NEW_ERA_START
        # station key
        if is_new:
            s_key = df.start_station_name.map(name_to_legacy)
            e_key = df.end_station_name.map(name_to_legacy)
        else:
            s_key = df.start_station_id.where(df.start_station_id.isin(legacy_ids))
            e_key = df.end_station_id.where(df.end_station_id.isin(legacy_ids))
        s_in = s_key.notna() & keep
        e_in = e_key.notna() & keep & ~neg
        n_300_starts = int(s_in.sum())
        all_starts_valid = int((~blank_start & keep).sum())
        # counts per hour and legacy station
        sh = start_ts[s_in].dt.floor("h")
        eh = end_ts[e_in].dt.floor("h")
        tmp_s = pd.DataFrame({"hour": sh.values, "legacy_id": s_key[s_in].values})
        tmp_e = pd.DataFrame({"hour": eh.values, "legacy_id": e_key[e_in].values})
        gs = tmp_s.groupby(["hour", "legacy_id"]).size().rename("starts")
        ge = tmp_e.groupby(["hour", "legacy_id"]).size().rename("ends")
        pieces.append(pd.concat([gs, ge], axis=1).reset_index())
        monthly.append(dict(
            month=m, rows=n_rows, bad_timestamps=int(bad_time.sum()), blank_start_station_id=int(blank_start.sum()),
            blank_start_id_pct=round(100 * blank_start.mean(), 3), blank_end_station_id=int(blank_end.sum()),
            rides_under_60s_dropped=int(short.sum()), rides_end_before_start_dropped=int(neg.sum()),
            rides_kept=int(keep.sum()), starts_in_300_set=n_300_starts,
            starts_in_300_set_pct_of_kept=round(100 * n_300_starts / max(1, all_starts_valid), 3),
            id_scheme=("CHI-format" if is_new else "numeric"),
        ))
        id_check.append(dict(month=m, id_scheme=("CHI-format" if is_new else "numeric"),
                             share_kept_rides_with_numeric_id=round(float(df.start_station_id.fillna("").str.fullmatch(r"\d+").mean()), 4),
                             share_kept_rides_with_CHI_id=round(float(df.start_station_id.fillna("").str.startswith("CHI").mean()), 4),
                             starts_in_300_set=n_300_starts))
        print(m, "rows", n_rows, "300-set starts", n_300_starts, flush=True)
        del df, start_ts, end_ts, sh, eh, tmp_s, tmp_e

    pd.DataFrame(monthly).to_csv(os.path.join(RESULTS, "c1_monthly_counts.csv"), index=False)
    pd.DataFrame(id_check).to_csv(os.path.join(RESULTS, "c1_id_change_check.csv"), index=False)
    out = pd.concat(pieces, ignore_index=True).fillna(0)
    out = out.groupby(["hour", "legacy_id"], as_index=False)[["starts", "ends"]].sum()
    out[["starts", "ends"]] = out[["starts", "ends"]].astype(int)
    out = out.sort_values(["legacy_id", "hour"])
    out.to_csv(os.path.join(INTERIM, "hourly_counts_300.csv.gz"), index=False, compression="gzip")
    print("hourly rows", len(out), "stations", out.legacy_id.nunique())


if __name__ == "__main__":
    main()
