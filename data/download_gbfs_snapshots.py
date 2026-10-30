"""Record Divvy live station status every 5 minutes (Phase B data).

Plain-English summary
---------------------
Divvy's public GBFS feed shows, for every station, how many bikes and free docks it has
right now. The feed does not keep history, so the only way to get it is to ask for it
repeatedly and save the answers. This script does that.

Each poll:
1. Reads the station status feed (station_status.json).
2. Keeps only the fields the forecasting project needs (see KEEP_FIELDS).
3. Appends one row per station to a gzip-compressed CSV for that Chicago calendar day,
   at data/raw/gbfs/YYYY-MM-DD_station_status.csv.gz by default.
4. Once per Chicago day, also saves the station information table (names, capacity,
   coordinates) at data/raw/gbfs/YYYY-MM-DD_station_information.csv.gz.
5. Writes a line to data/raw/gbfs/poll_log.csv for every poll, including failed polls.
   The log is what the 80%-of-polls rule in DESIGN.md section 5.3 is checked against.

Two modes
---------
    python3 data/download_gbfs_snapshots.py --once            # one poll, then exit
    python3 data/download_gbfs_snapshots.py --loop            # poll every 5 minutes until stopped

Loop mode waits until the next 5-minute mark on the clock (00, 05, 10, ...), so polls
line up across days. It is NOT installed as a scheduled job by this repo. Someone must
start it on a machine that stays awake. If the machine sleeps, polls are lost and the
log shows the gap. Collection is planned to start 2026-11-02 (DESIGN.md section 5.3).

Standard library only.
"""

import argparse
import csv
import gzip
import io
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

STATUS_URL = "https://gbfs.divvybikes.com/gbfs/en/station_status.json"
INFO_URL = "https://gbfs.divvybikes.com/gbfs/en/station_information.json"
CHICAGO = ZoneInfo("America/Chicago")
POLL_SECONDS = 300

# Only these fields are kept. The full feed has about 2,000 stations and about 0.76 MB per
# response. Keeping the needed fields only keeps the 13-week collection small (see data/README_data.md).
KEEP_FIELDS = [
    "station_id",
    "num_bikes_available",
    "num_docks_available",
    "num_bikes_disabled",
    "num_docks_disabled",
    "is_installed",
    "is_renting",
    "is_returning",
    "last_reported",
]
INFO_FIELDS = ["station_id", "short_name", "name", "lat", "lon", "capacity"]

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "raw", "gbfs")


def fetch_json(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def append_gzip_csv(path, header, rows):
    """Append rows to a gzip CSV. Gzip allows several members in one file, so each poll
    adds its own compressed block and a crash cannot corrupt earlier polls."""
    new_file = not os.path.exists(path)
    buf = io.StringIO()
    w = csv.writer(buf)
    if new_file:
        w.writerow(header)
    w.writerows(rows)
    with gzip.open(path, "at", newline="") as f:
        f.write(buf.getvalue())


def poll_once(out_dir, log_path):
    now_utc = datetime.now(timezone.utc)
    now_chi = now_utc.astimezone(CHICAGO)
    day = now_chi.strftime("%Y-%m-%d")
    status_path = os.path.join(out_dir, f"{day}_station_status.csv.gz")
    info_path = os.path.join(out_dir, f"{day}_station_information.csv.gz")
    os.makedirs(out_dir, exist_ok=True)

    poll_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    poll_epoch = int(now_utc.timestamp())
    try:
        status = fetch_json(STATUS_URL)
        feed_updated = status.get("last_updated")
        stations = status["data"]["stations"]
        rows = []
        for s in stations:
            row = [poll_epoch, poll_utc] + [s.get(k, "") for k in KEEP_FIELDS]
            rows.append(row)
        header = ["poll_epoch", "poll_utc"] + KEEP_FIELDS
        append_gzip_csv(status_path, header, rows)

        # Station information once per Chicago day (names, capacity, short_name).
        if not os.path.exists(info_path):
            info = fetch_json(INFO_URL)
            info_rows = [[s.get(k, "") for k in INFO_FIELDS] for s in info["data"]["stations"]]
            append_gzip_csv(info_path, INFO_FIELDS, info_rows)

        result = "ok"
        n = len(stations)
    except Exception as exc:  # record the failure and keep going
        feed_updated, n = "", 0
        result = f"error: {type(exc).__name__}: {exc}"[:200]

    new_log = not os.path.exists(log_path)
    with open(log_path, "a", newline="") as f:
        w = csv.writer(f)
        if new_log:
            w.writerow(["poll_utc", "poll_chicago", "feed_last_updated", "n_stations", "result"])
        w.writerow([poll_utc, now_chi.strftime("%Y-%m-%d %H:%M:%S %Z"), feed_updated, n, result])
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="poll once and exit")
    mode.add_argument("--loop", action="store_true", help="poll every 5 minutes until stopped")
    ap.add_argument("--out-dir", default=DEFAULT_OUT, help="where to write (default data/raw/gbfs)")
    args = ap.parse_args()

    log_path = os.path.join(args.out_dir, "poll_log.csv")
    os.makedirs(args.out_dir, exist_ok=True)

    if args.once:
        print(poll_once(args.out_dir, log_path))
        return 0

    while True:
        # Sleep until the next 5-minute mark on the clock.
        now = time.time()
        time.sleep(POLL_SECONDS - (now % POLL_SECONDS))
        result = poll_once(args.out_dir, log_path)
        print(datetime.now(CHICAGO).strftime("%Y-%m-%d %H:%M:%S %Z"), result, flush=True)


if __name__ == "__main__":
    sys.exit(main())
