"""Inventory of the Divvy monthly trip files (DESIGN.md section 6, C1 checks).

Plain-English summary
---------------------
Reads each monthly zip directly (no unzipping to disk) and records, per month:
  - the column names in the file (to catch schema changes between years),
  - the number of rides,
  - the earliest and latest start time,
  - how many timestamps are in each text format,
  - how many rides have a blank start or end station (overall and per bike type),
  - how many rides last under 60 seconds or have an end before the start,
  - counts of bike type and rider type.

Only month-level counts and missingness are written. No station-level or hour-level
summary is produced here. This keeps the test window (2025-07 to 2025-09) counted but
not explored, as required by DESIGN.md section 5.2.

Output: results/data_inventory_by_month.csv and results/data_inventory_schema.csv

Usage:  python3 src/data_inventory.py [--start 202101] [--end 202510]
"""

import argparse
import csv
import glob
import os
import re
import sys
import zipfile
from collections import Counter

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "data", "raw", "divvy")
RESULTS = os.path.join(HERE, "..", "results")

TS_PLAIN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
TS_FRAC = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+$")
CHUNK = 400_000


def iter_csv_chunks(zip_path):
    """Yield DataFrames (all columns as text) from the single CSV inside a zip."""
    with zipfile.ZipFile(zip_path) as z:
        csv_names = [n for n in z.namelist() if n.lower().endswith(".csv") and not n.startswith("__MACOSX")]
        if len(csv_names) != 1:
            raise RuntimeError(f"Expected one CSV in {zip_path}, found {csv_names}")
        with z.open(csv_names[0]) as fh:
            for chunk in pd.read_csv(fh, dtype=str, keep_default_na=False, chunksize=CHUNK):
                yield chunk


def blank(series):
    return series.str.strip() == ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="202101")
    ap.add_argument("--end", default="202510")
    args = ap.parse_args()

    files = []
    for path in sorted(glob.glob(os.path.join(RAW, "*-divvy-tripdata.zip"))):
        m = re.match(r"(\d{6})-divvy-tripdata\.zip$", os.path.basename(path))
        if m and args.start <= m.group(1) <= args.end:
            files.append((m.group(1), path))
    if not files:
        print("No files found in range. Run data/download_divvy_trips.py first.", file=sys.stderr)
        return 1

    month_rows = []
    schema_rows = []
    for month, path in files:
        cols = None
        n = 0
        min_ts = None
        max_ts = None
        ts_plain = ts_frac = ts_other = 0
        blank_start_id = blank_start_name = blank_end_id = blank_end_name = 0
        blank_start_id_by_type = Counter()
        under60 = negative = unparsed = 0
        bike_type = Counter()
        rider = Counter()
        for chunk in iter_csv_chunks(path):
            if cols is None:
                cols = list(chunk.columns)
            n += len(chunk)
            s = chunk["started_at"]
            e = chunk["ended_at"]
            plain = s.str.match(TS_PLAIN) & e.str.match(TS_PLAIN)
            frac = s.str.match(TS_FRAC) | e.str.match(TS_FRAC)
            ts_plain += int(plain.sum())
            ts_frac += int((frac & ~plain).sum())
            ts_other += int((~plain & ~frac).sum())
            # Parse both timestamps; mixed format handles plain and fractional seconds.
            st = pd.to_datetime(s, format="mixed", errors="coerce")
            en = pd.to_datetime(e, format="mixed", errors="coerce")
            unparsed += int((st.isna() | en.isna()).sum())
            if st.notna().any():
                lo, hi = st.min(), st.max()
                min_ts = lo if min_ts is None or lo < min_ts else min_ts
                max_ts = hi if max_ts is None or hi > max_ts else max_ts
            dur = (en - st).dt.total_seconds()
            under60 += int((dur < 60).sum())
            negative += int((dur < 0).sum())
            bs_id = blank(chunk["start_station_id"])
            be_id = blank(chunk["end_station_id"])
            blank_start_id += int(bs_id.sum())
            blank_end_id += int(be_id.sum())
            blank_start_name += int(blank(chunk["start_station_name"]).sum())
            blank_end_name += int(blank(chunk["end_station_name"]).sum())
            for t, c in chunk.loc[bs_id, "rideable_type"].value_counts().items():
                blank_start_id_by_type[t] += int(c)
            for t, c in chunk["rideable_type"].value_counts().items():
                bike_type[t] += int(c)
            for t, c in chunk["member_casual"].value_counts().items():
                rider[t] += int(c)

        schema_rows.append({"month": month, "n_columns": len(cols), "columns": "|".join(cols)})
        pct = lambda k: round(100.0 * k / n, 4) if n else float("nan")
        month_rows.append({
            "month": month,
            "rides": n,
            "first_start": str(min_ts) if min_ts is not None else "",
            "last_start": str(max_ts) if max_ts is not None else "",
            "ts_plain_format": ts_plain,
            "ts_fractional_format": ts_frac,
            "ts_other_format": ts_other,
            "ts_unparsed": unparsed,
            "blank_start_station_id": blank_start_id,
            "blank_start_station_id_pct": pct(blank_start_id),
            "blank_start_station_name": blank_start_name,
            "blank_end_station_id": blank_end_id,
            "blank_end_station_id_pct": pct(blank_end_id),
            "blank_end_station_name": blank_end_name,
            "blank_start_id_electric_bike": blank_start_id_by_type.get("electric_bike", 0),
            "blank_start_id_classic_bike": blank_start_id_by_type.get("classic_bike", 0),
            "blank_start_id_docked_bike": blank_start_id_by_type.get("docked_bike", 0),
            "rides_under_60s": under60,
            "rides_end_before_start": negative,
            "rideable_type_counts": ";".join(f"{k}={v}" for k, v in sorted(bike_type.items())),
            "member_casual_counts": ";".join(f"{k}={v}" for k, v in sorted(rider.items())),
            "n_columns": len(cols),
        })
        print(f"{month}: {n} rides, {min_ts} to {max_ts}, blank start id {blank_start_id}", flush=True)

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "data_inventory_by_month.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(month_rows[0].keys()))
        w.writeheader()
        w.writerows(month_rows)
    with open(os.path.join(RESULTS, "data_inventory_schema.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["month", "n_columns", "columns"])
        w.writeheader()
        w.writerows(schema_rows)
    print("Wrote results/data_inventory_by_month.csv and results/data_inventory_schema.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
