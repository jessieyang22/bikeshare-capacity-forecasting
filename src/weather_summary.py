"""Check the downloaded Open-Meteo weather file and summarise it (DESIGN.md section 3).

Plain-English summary
---------------------
The weather file uses GMT times. This script converts each hour to Chicago local time,
then checks:
  - how many hours there are in each Chicago calendar day,
  - which days are 23-hour (spring forward) or 25-hour (fall back) days,
  - how many values are missing (null) for each variable,
  - the first and last hour in the file.

Output: results/weather_summary.csv (one row per item) and
        results/weather_dst_days.csv (one row per DST day).

Usage:  python3 src/weather_summary.py
"""

import csv
import glob
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "data", "raw", "weather")
RESULTS = os.path.join(HERE, "..", "results")
CHICAGO = ZoneInfo("America/Chicago")


def main():
    paths = sorted(glob.glob(os.path.join(RAW, "open_meteo_chicago_hourly_*.json")))
    if not paths:
        print("No weather file. Run data/download_weather.py first.", file=sys.stderr)
        return 1
    with open(paths[-1], "rb") as f:
        payload = json.loads(f.read().decode("utf-8"))
    times = payload["hourly"]["time"]
    variables = [k for k in payload["hourly"] if k != "time"]

    local_hours = Counter()
    missing = Counter()
    first_local = last_local = None
    for i, t in enumerate(times):
        # Open-Meteo returns "YYYY-MM-DDTHH:MM" in GMT because timezone=GMT was requested.
        utc = datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
        loc = utc.astimezone(CHICAGO)
        local_hours[loc.date().isoformat()] += 1
        if first_local is None:
            first_local = loc.isoformat()
        last_local = loc.isoformat()
        for v in variables:
            if payload["hourly"][v][i] is None:
                missing[v] += 1

    # A Chicago day with 23 or 25 hours is a DST transition day.
    dst_rows = [(d, n) for d, n in sorted(local_hours.items()) if n != 24]
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "weather_dst_days.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["chicago_date", "hours_in_local_day"])
        w.writerows(dst_rows)

    rows = [
        ("file", os.path.basename(paths[-1])),
        ("gmt_hours_in_file", len(times)),
        ("first_hour_gmt", times[0]),
        ("last_hour_gmt", times[-1]),
        ("first_hour_chicago", first_local),
        ("last_hour_chicago", last_local),
        ("chicago_days", len(local_hours)),
        ("chicago_days_with_24_hours", sum(1 for n in local_hours.values() if n == 24)),
        ("chicago_days_with_23_hours", sum(1 for n in local_hours.values() if n == 23)),
        ("chicago_days_with_25_hours", sum(1 for n in local_hours.values() if n == 25)),
    ]
    rows += [(f"missing_{v}", missing[v]) for v in variables]
    with open(os.path.join(RESULTS, "weather_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "value"])
        w.writerows(rows)
    for k, v in rows:
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
