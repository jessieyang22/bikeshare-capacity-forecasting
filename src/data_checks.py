"""Checks on the trip files that data/README_data.md reports (DESIGN.md section 3 and C1 checks).

Plain-English summary
---------------------
For each monthly trip file, this script counts:
  - rides whose start time falls in a different calendar month from the file name
    (files can hold rides from the neighbouring month at the edges),
  - ride IDs that appear more than once inside the file,
  - ride IDs that also appear in the previous or next month's file (possible double
    counting if files are simply concatenated).

It also checks the daylight-saving days in 2024 (training data only). If trip times
are Chicago local clock times, no rides should start during the skipped hour on the
spring-forward day (02:00 to 02:59 on 2024-03-10), and the repeated hour on the
fall-back day (2024-11-03) should show rides only once per clock hour of the repeated
period. The script records how many rides start in each clock hour on those two days.

Only month-level and DST-day counts are written. No per-station result is produced.
Test-window months (2025-07 to 2025-09) are checked for the file-level counts only.

Outputs: results/data_checks_by_month.csv, results/data_checks_dst_2024.csv,
         results/data_checks_global_duplicates.csv

Usage:  python3 src/data_checks.py
"""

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
CHUNK = 400_000


def read_file(path):
    """Return (ride_ids as a list, started_at as a DataFrame column) for one month file."""
    ids, starts = [], []
    with zipfile.ZipFile(path) as z:
        name = [n for n in z.namelist() if n.endswith(".csv") and not n.startswith("__MACOSX")][0]
        with z.open(name) as fh:
            for chunk in pd.read_csv(fh, dtype=str, keep_default_na=False, chunksize=CHUNK,
                                     usecols=["ride_id", "started_at"]):
                ids.append(chunk["ride_id"])
                starts.append(chunk["started_at"])
    return pd.concat(ids, ignore_index=True), pd.concat(starts, ignore_index=True)


def main():
    files = []
    for path in sorted(glob.glob(os.path.join(RAW, "*-divvy-tripdata.zip"))):
        m = re.match(r"(\d{6})-divvy-tripdata\.zip$", os.path.basename(path))
        if m:
            files.append((m.group(1), path))
    # Read ride IDs for each file once; keep only the ID sets needed for neighbour checks.
    rows = []
    prev_ids = None  # ride IDs of the previous month's file (only one file is held at a time)
    for month, path in files:
        ids, starts = read_file(path)
        file_month = pd.Series(starts.str.slice(0, 7))
        in_month = file_month == f"{month[:4]}-{month[4:]}"
        dup_within = int(ids.duplicated().sum())
        cur_ids = set(ids)
        shared_prev = len(cur_ids & prev_ids) if prev_ids is not None else 0
        rows.append({
            "month": month,
            "rows": len(ids),
            "rows_started_in_other_month": int((~in_month).sum()),
            "rows_started_in_other_month_pct": round(100.0 * (~in_month).sum() / len(ids), 4),
            "duplicate_ride_ids_within_file": dup_within,
            "ride_ids_shared_with_previous_month_file": shared_prev,
        })
        prev_ids = cur_ids
        print(f"{month}: rows {len(ids)}, outside month {int((~in_month).sum())}, dup {dup_within}", flush=True)
        del ids, starts, file_month, in_month, cur_ids

    with open(os.path.join(RESULTS, "data_checks_by_month.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # DST check on 2024 training data: count rides by clock hour on the two transition days.
    dst_rows = []
    for month, day in [("202403", "2024-03-10"), ("202411", "2024-11-03")]:
        path = dict(files)[month]
        ids, starts = read_file(path)
        on_day = starts[starts.str.startswith(day)]
        hours = Counter(s[11:13] for s in on_day)
        for h in [f"{i:02d}" for i in range(24)]:
            dst_rows.append({"date": day, "clock_hour": h, "rides_started": hours.get(h, 0)})
        del ids, starts
    with open(os.path.join(RESULTS, "data_checks_dst_2024.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "clock_hour", "rides_started"])
        w.writeheader()
        w.writerows(dst_rows)
    # Global duplicate check across ALL files (not just neighbours). Ride IDs are hashed to
    # 64-bit integers to keep memory small (about 27 million rows). The chance of two
    # different IDs sharing a hash is about 1e-5 at this size, which is negligible here.
    import numpy as np
    hashes = {}
    for month, path in files:
        arr = []
        with zipfile.ZipFile(path) as z:
            name = [n for n in z.namelist() if n.endswith(".csv") and not n.startswith("__MACOSX")][0]
            with z.open(name) as fh:
                for chunk in pd.read_csv(fh, dtype=str, keep_default_na=False, chunksize=CHUNK,
                                         usecols=["ride_id"]):
                    arr.append(pd.util.hash_array(chunk["ride_id"].to_numpy(dtype=object)))
        hashes[month] = np.concatenate(arr)
    all_h = np.concatenate(list(hashes.values()))
    uniq, counts = np.unique(all_h, return_counts=True)
    dup_hashes = uniq[counts > 1]
    global_rows = []
    for month in hashes:
        hit = int(np.isin(hashes[month], dup_hashes).sum())
        global_rows.append({"month": month, "rows": len(hashes[month]),
                            "rows_whose_ride_id_appears_in_more_than_one_file": hit})
    global_rows.append({"month": "ALL", "rows": len(all_h),
                        "rows_whose_ride_id_appears_in_more_than_one_file": int(counts[counts > 1].sum()),
                        "distinct_ride_ids": len(uniq),
                        "extra_rows_after_dedupe": int(len(all_h) - len(uniq))})
    with open(os.path.join(RESULTS, "data_checks_global_duplicates.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["month", "rows", "rows_whose_ride_id_appears_in_more_than_one_file",
                                          "distinct_ride_ids", "extra_rows_after_dedupe"])
        w.writeheader()
        w.writerows(global_rows)
    print(f"Global duplicate check: {len(all_h) - len(uniq)} extra rows across all files.")

    print("Wrote results/data_checks_by_month.csv and results/data_checks_dst_2024.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
