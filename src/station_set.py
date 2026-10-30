"""Fix the 300-station analysis set from TRAINING years only (DESIGN.md section 5.1).

Plain-English summary
---------------------
1. Counts ride starts per start station ID for 2021-01-01 to 2024-12-31 only.
   The 2025 and 2026 trip files are not read by this script.
2. Checks ID drift: how many names each station ID carries, and how many IDs each name
   carries. Divvy has renamed and renumbered stations over the years, so this matters.
3. Drops test, repair, checking, and warehouse records (names containing those words).
4. Keeps the 300 IDs with the most ride starts. This is the analysis set for every later
   phase and check.
5. Checks how the 300 IDs line up with the live GBFS station list (exact name match and
   short_name match). The join method is recorded in data/README_data.md. The mapping itself is built
   in C1, not here.

Outputs (committed, small):
  results/station_set_300.csv         the 300 IDs with counts and flags
  results/station_id_drift.csv        per-ID name counts and per-name ID counts (training years)
  results/station_gbfs_match.csv      summary of the GBFS join checks

Also writes data/raw/gbfs/station_information_<date>.json (gitignored) so the GBFS
join can be rerun from a stated retrieval date.

Usage:  python3 src/station_set.py
"""

import csv
import glob
import json
import os
import re
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "data", "raw")
RESULTS = os.path.join(HERE, "..", "results")
TRAIN_START, TRAIN_END = "202101", "202412"  # YYYYMM, inclusive
TOP_N = 300
EXCLUDE_NAME = re.compile(r"TEST|REPAIR|CHECKING|WAREHOUSE", re.IGNORECASE)
INFO_URL = "https://gbfs.divvybikes.com/gbfs/en/station_information.json"
CHUNK = 400_000


def month_files():
    out = []
    for path in sorted(glob.glob(os.path.join(RAW, "divvy", "*-divvy-tripdata.zip"))):
        m = re.match(r"(\d{6})-divvy-tripdata\.zip$", os.path.basename(path))
        if m and TRAIN_START <= m.group(1) <= TRAIN_END:
            out.append((m.group(1), path))
    return out


def main():
    files = month_files()
    expected = [f"{y}{m:02d}" for y in range(2021, 2025) for m in range(1, 13)]
    have = [m for m, _ in files]
    missing = [m for m in expected if m not in have]
    if missing:
        print(f"Training months missing: {missing}. Run the download script first.", file=sys.stderr)
        return 1

    starts = Counter()                 # (id) -> ride starts
    id_names = defaultdict(Counter)    # id -> name -> count
    name_ids = defaultdict(Counter)    # name -> id -> count
    id_year_starts = defaultdict(Counter)
    total_rows = 0
    blank_id_rows = 0
    for month, path in files:
        with zipfile.ZipFile(path) as z:
            csv_name = [n for n in z.namelist() if n.endswith(".csv") and not n.startswith("__MACOSX")][0]
            with z.open(csv_name) as fh:
                for chunk in pd.read_csv(fh, dtype=str, keep_default_na=False, chunksize=CHUNK,
                                         usecols=["start_station_id", "start_station_name"]):
                    total_rows += len(chunk)
                    sid = chunk["start_station_id"].str.strip()
                    sname = chunk["start_station_name"].str.strip()
                    blank = sid == ""
                    blank_id_rows += int(blank.sum())
                    pairs = Counter(zip(sid[~blank], sname[~blank]))
                    for (i, nm), c in pairs.items():
                        starts[i] += c
                        id_names[i][nm] += c
                        name_ids[nm][i] += c
                        id_year_starts[i][month[:4]] += c
    print(f"Read {total_rows} training rides; {blank_id_rows} with blank start id.")

    # Drift tables (training years only).
    with open(os.path.join(RESULTS, "station_id_drift.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "key", "n_distinct_partners", "total_starts", "top_partner", "top_partner_starts"])
        for i in starts:
            top_nm, top_c = id_names[i].most_common(1)[0]
            w.writerow(["id", i, len(id_names[i]), starts[i], top_nm, top_c])
        for nm in name_ids:
            top_id, top_c = name_ids[nm].most_common(1)[0]
            w.writerow(["name", nm, len(name_ids[nm]), sum(name_ids[nm].values()), top_id, top_c])
    ids_multi_name = sum(1 for i in starts if len(id_names[i]) > 1)
    names_multi_id = sum(1 for nm in name_ids if len(name_ids[nm]) > 1)

    # Ranking: drop excluded names, then take the top 300 IDs by total starts.
    def eligible(i):
        top_nm = id_names[i].most_common(1)[0][0]
        excluded = any(EXCLUDE_NAME.search(nm) for nm in id_names[i])
        return not excluded and top_nm != ""

    excluded_ids = [i for i in starts if not eligible(i)]
    ranked = sorted((i for i in starts if eligible(i)), key=lambda i: (-starts[i], i))
    top = ranked[:TOP_N]

    # GBFS check: current station list (saved with its retrieval date).
    today = date.today().isoformat()
    info_path = os.path.join(RAW, "gbfs", f"station_information_{today}.json")
    os.makedirs(os.path.dirname(info_path), exist_ok=True)
    if not os.path.exists(info_path):
        with urllib.request.urlopen(INFO_URL, timeout=60) as resp:
            body = resp.read()
        with open(info_path, "wb") as f:
            f.write(body)
    with open(info_path, "rb") as f:
        info = json.loads(f.read().decode("utf-8"))["data"]["stations"]
    gbfs_names = {s["name"].strip(): s for s in info}
    gbfs_short = {s.get("short_name", "").strip(): s for s in info if s.get("short_name")}
    gbfs_ids = {str(s["station_id"]) for s in info}

    rows = []
    for rank, i in enumerate(top, start=1):
        top_nm = id_names[i].most_common(1)[0][0]
        rows.append({
            "rank": rank,
            "start_station_id": i,
            "most_common_name": top_nm,
            "distinct_names_for_id": len(id_names[i]),
            "starts_2021_2024": starts[i],
            "starts_2021": id_year_starts[i].get("2021", 0),
            "starts_2022": id_year_starts[i].get("2022", 0),
            "starts_2023": id_year_starts[i].get("2023", 0),
            "starts_2024": id_year_starts[i].get("2024", 0),
            "name_exact_in_gbfs_today": int(top_nm in gbfs_names),
            "id_in_gbfs_today": int(i in gbfs_ids),
            "short_name_match_today": int(i in gbfs_short),
        })
    with open(os.path.join(RESULTS, "station_set_300.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    summary = [
        ("training_rides_2021_2024", total_rows),
        ("training_rides_blank_start_id", blank_id_rows),
        ("distinct_start_ids", len(starts)),
        ("distinct_start_names", len(name_ids)),
        ("ids_with_more_than_one_name", ids_multi_name),
        ("names_with_more_than_one_id", names_multi_id),
        ("ids_excluded_by_name_rule", len(excluded_ids)),
        ("top_n", len(top)),
        ("top_n_starts_total", sum(starts[i] for i in top)),
        ("top_n_min_starts", starts[top[-1]] if top else 0),
        ("top_n_with_name_exact_in_gbfs_today", sum(r["name_exact_in_gbfs_today"] for r in rows)),
        ("top_n_with_id_in_gbfs_today", sum(r["id_in_gbfs_today"] for r in rows)),
        ("top_n_with_short_name_match_today", sum(r["short_name_match_today"] for r in rows)),
        ("gbfs_retrieval_date", today),
        ("gbfs_station_count", len(info)),
    ]
    with open(os.path.join(RESULTS, "station_gbfs_match.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "value"])
        w.writerows(summary)
    for k, v in summary:
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
