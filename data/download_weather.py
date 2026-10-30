"""Download hourly historical weather for Chicago from the Open-Meteo archive.

Plain-English summary
---------------------
Open-Meteo publishes past hourly weather for any point on Earth at no cost for
non-commercial use (data: CC BY 4.0; attribution is given in README.md). This script asks
for one point near downtown Chicago and saves the answer as JSON.

Times are requested in GMT (timezone=GMT). The conversion to Chicago local time is done in
code (src/c1_pipeline.py), not by the server. This avoids the duplicated hour on the
fall-back day and the missing hour on the spring-forward day that local-time output
would otherwise have to handle.

Variables requested (all hourly):
    temperature_2m     air temperature at 2 m, degrees Celsius
    precipitation      total precipitation in the hour, millimetres
    wind_speed_10m     wind speed at 10 m, km/h

Usage
-----
    python3 data/download_weather.py                 # 2021-01-01 to 2026-09-30 (default)

Output: data/raw/weather/open_meteo_chicago_hourly_<start>_<end>.json plus a manifest line
in data/raw/weather/manifest.csv (sha256, bytes, retrieval time, API generation metadata).

Standard library only.
"""

import argparse
import csv
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
LAT, LON = 41.8781, -87.6298  # downtown Chicago
HOURLY = ["temperature_2m", "precipitation", "wind_speed_10m"]

HERE = os.path.dirname(os.path.abspath(__file__))
RAW_DIR = os.path.join(HERE, "raw", "weather")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2026-09-30")
    args = ap.parse_args()

    params = {
        "latitude": LAT,
        "longitude": LON,
        "start_date": args.start,
        "end_date": args.end,
        "hourly": ",".join(HOURLY),
        "timezone": "GMT",
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
        "precipitation_unit": "mm",
    }
    url = ARCHIVE_URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=120) as resp:
        body = resp.read()
    payload = json.loads(body.decode("utf-8"))
    if "hourly" not in payload:
        print("Unexpected response: no 'hourly' key.", file=sys.stderr)
        return 1

    os.makedirs(RAW_DIR, exist_ok=True)
    name = f"open_meteo_chicago_hourly_{args.start}_{args.end}.json"
    dest = os.path.join(RAW_DIR, name)
    with open(dest, "wb") as f:
        f.write(body)

    n_hours = len(payload["hourly"]["time"])
    manifest = os.path.join(RAW_DIR, "manifest.csv")
    new = not os.path.exists(manifest)
    with open(manifest, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["file", "bytes", "sha256", "hours", "first_time_gmt", "last_time_gmt",
                        "api_latitude", "api_longitude", "api_elevation_m", "retrieved_utc"])
        w.writerow([
            name, len(body), hashlib.sha256(body).hexdigest(), n_hours,
            payload["hourly"]["time"][0], payload["hourly"]["time"][-1],
            payload.get("latitude"), payload.get("longitude"), payload.get("elevation"),
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ])
    print(f"Wrote {dest} ({n_hours} hours).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
