"""Map the 300 analysis stations (legacy Divvy trip IDs) to live GBFS station IDs (DESIGN.md C1).

Plain-English summary
---------------------
The trip files and the live feed use different station IDs. Example: the trip files call
Streeter Dr & Grand Ave "13022", while the live feed uses a long numeric string. This script
builds a lookup table from the 300 trip-file IDs to the live-feed IDs in two steps:

1. Name match. If exactly one live-feed station has the same name (after trimming spaces),
   that station is used. If several do, the nearest one is used.
2. Location match. If no live-feed station has the same name, the nearest live-feed station
   within 150 metres of the trip-file station's average start location is used.
   Otherwise the station is marked unmatched.

Every row where step 1 did not give a single exact-name match is flagged
`needs_hand_check = 1`. The script does NOT claim these were checked by a person. The
flagged rows are the list for a manual review.

Average start locations come from the TRAINING years (2021 to 2024) only, computed as the
mean of the start latitude and longitude of rides that start at each station. Station
locations are not outcomes, so this is not a test-period leak, but the training years
are used to keep one rule for all steps.

Inputs
    results/station_set_300.csv             (from src/station_set.py)
    data/raw/gbfs/station_information_2026-10-29.json   (pinned snapshot, GBFS_SNAPSHOT)
    data/raw/divvy/*-divvy-tripdata.zip     (training months only)

Outputs (committed, small)
    results/station_map_300.csv             one row per analysis station
    results/station_map_summary.csv         counts by match method

Usage:  python3 src/station_map.py
"""

import csv
import glob
import json
import math
import os
import re
import sys
import zipfile
from collections import defaultdict
from difflib import SequenceMatcher

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "data", "raw")
RESULTS = os.path.join(HERE, "..", "results")
TRAIN_START, TRAIN_END = "202101", "202412"
MAX_MATCH_METRES = 150.0
GBFS_SNAPSHOT = "2026-10-29"  # the live station list used for all capacities (see README section 10)
CHUNK = 400_000


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def norm(name):
    return re.sub(r"\s+", " ", name.strip().lower())


def training_month_files():
    out = []
    for path in sorted(glob.glob(os.path.join(RAW, "divvy", "*-divvy-tripdata.zip"))):
        m = re.match(r"(\d{6})-divvy-tripdata\.zip$", os.path.basename(path))
        if m and TRAIN_START <= m.group(1) <= TRAIN_END:
            out.append(path)
    return out


def mean_start_locations(ids):
    """Mean start latitude and longitude per station ID over the training months."""
    sum_lat, sum_lng, n = defaultdict(float), defaultdict(float), defaultdict(int)
    for path in training_month_files():
        with zipfile.ZipFile(path) as z:
            name = [x for x in z.namelist() if x.endswith(".csv") and not x.startswith("__MACOSX")][0]
            with z.open(name) as fh:
                for chunk in pd.read_csv(fh, dtype=str, keep_default_na=False, chunksize=CHUNK,
                                         usecols=["start_station_id", "start_lat", "start_lng"]):
                    sub = chunk[chunk["start_station_id"].str.strip().isin(ids)]
                    lat = pd.to_numeric(sub["start_lat"], errors="coerce")
                    lng = pd.to_numeric(sub["start_lng"], errors="coerce")
                    ok = lat.notna() & lng.notna()
                    part = pd.DataFrame({
                        "sid": sub["start_station_id"].str.strip()[ok].to_numpy(),
                        "lat": lat[ok].to_numpy(),
                        "lng": lng[ok].to_numpy(),
                    }).groupby("sid").agg(lat_sum=("lat", "sum"), lng_sum=("lng", "sum"), n=("lat", "size"))
                    for sid, row in part.iterrows():
                        sum_lat[sid] += row["lat_sum"]
                        sum_lng[sid] += row["lng_sum"]
                        n[sid] += int(row["n"])
    return {s: (sum_lat[s] / n[s], sum_lng[s] / n[s], n[s]) for s in n}


def main():
    stations = list(csv.DictReader(open(os.path.join(RESULTS, "station_set_300.csv"), newline="")))
    ids = [r["start_station_id"] for r in stations]
    locs = mean_start_locations(set(ids))
    print(f"Mean start locations for {len(locs)} of {len(ids)} station IDs.", flush=True)

    # The snapshot is pinned by name so that a later run cannot silently switch the capacities.
    info_path = os.path.join(RAW, "gbfs", f"station_information_{GBFS_SNAPSHOT}.json")
    if not os.path.exists(info_path):
        print(f"Missing {info_path}. Run src/station_set.py for {GBFS_SNAPSHOT} first.", file=sys.stderr)
        return 1
    with open(info_path, "rb") as f:
        live = json.loads(f.read().decode("utf-8"))["data"]["stations"]
    by_name = defaultdict(list)
    for s in live:
        by_name[norm(s["name"])].append(s)
    live_name_dupes = sum(1 for v in by_name.values() if len(v) > 1)

    rows = []
    for r in stations:
        sid = r["start_station_id"]
        legacy_name = r["most_common_name"]
        lat, lng, n_loc = locs.get(sid, (float("nan"), float("nan"), 0))
        same_name = by_name.get(norm(legacy_name), [])
        best, method, dist, sim = None, "", float("nan"), 0.0
        if len(same_name) == 1:
            best, method = same_name[0], "name_exact"
        elif len(same_name) > 1:
            best = min(same_name, key=lambda s: haversine_m(lat, lng, s["lat"], s["lon"]))
            method = "name_exact_several_nearest"
        else:
            cand = min(live, key=lambda s: haversine_m(lat, lng, s["lat"], s["lon"]))
            d = haversine_m(lat, lng, cand["lat"], cand["lon"])
            if d <= MAX_MATCH_METRES:
                best, method = cand, "nearest_within_150m"
            else:
                method = "unmatched"
        if best is not None:
            dist = haversine_m(lat, lng, best["lat"], best["lon"])
            sim = SequenceMatcher(None, norm(legacy_name), norm(best["name"])).ratio()
        rows.append({
            "rank": r["rank"],
            "legacy_station_id": sid,
            "legacy_name": legacy_name,
            "starts_2021_2024": r["starts_2021_2024"],
            "mean_start_lat": round(lat, 6) if n_loc else "",
            "mean_start_lng": round(lng, 6) if n_loc else "",
            "gbfs_station_id": best["station_id"] if best else "",
            "gbfs_name": best["name"] if best else "",
            "gbfs_short_name": best.get("short_name", "") if best else "",
            "gbfs_capacity": best.get("capacity", "") if best else "",
            "distance_m": round(dist, 1) if best else "",
            "name_similarity": round(sim, 3) if best else "",
            "match_method": method,
            "needs_hand_check": int(method != "name_exact"),
        })

    with open(os.path.join(RESULTS, "station_map_300.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    counts = defaultdict(int)
    for row in rows:
        counts[row["match_method"]] += 1
    summary = [("gbfs_station_information_file", os.path.basename(info_path)),
               ("gbfs_stations", len(live)),
               ("gbfs_names_shared_by_several_stations", live_name_dupes),
               ("analysis_stations", len(rows))]
    summary += [(f"method_{k}", v) for k, v in sorted(counts.items())]
    summary.append(("needs_hand_check", sum(r["needs_hand_check"] for r in rows)))
    with open(os.path.join(RESULTS, "station_map_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "value"])
        w.writerows(summary)
    for k, v in summary:
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
