"""Record Divvy live station status every 5 minutes (Phase B data).

Plain-English summary
---------------------
Divvy's public GBFS feed shows, for every station, how many bikes and free docks it has
right now. The feed does not keep history, so the only way to get it is to ask for it
repeatedly and save the answers. This script does that.

Each poll:
1. Reads the station status feed (station_status.json). If that URL fails, it reads the
   feed index (gbfs.json) to find the current station_status URL and tries that once.
2. Keeps only the fields the forecasting project needs (see KEEP_FIELDS).
3. Appends one row per station to a gzip-compressed CSV for that Chicago calendar day,
   at data/raw/gbfs/YYYY-MM-DD_station_status.csv.gz by default.
4. Saves the first full status response of each Chicago day as raw JSON
   (data/raw/gbfs/YYYY-MM-DD_station_status_first.json.gz), so the parser can be
   checked against a real response later.
5. Once per Chicago day, also saves the station information table (names, capacity,
   coordinates) at data/raw/gbfs/YYYY-MM-DD_station_information.csv.gz, plus the raw JSON.
6. Writes a line to data/raw/gbfs/poll_log.csv for every poll, including failed polls.
   The log is what the 80%-of-polls rule in DESIGN.md section 5.3 is checked against.
7. Rewrites results/phaseb_poll_coverage.csv from the log: one row per Chicago day with
   the polls recorded and the polls expected (288 on a normal day).

Two modes
---------
    python3 data/download_gbfs_snapshots.py --once            # one poll, then exit
    python3 data/download_gbfs_snapshots.py --loop            # poll every 5 minutes until stopped
    python3 data/download_gbfs_snapshots.py --coverage        # rebuild the coverage CSV only

On Jessie's Mac the poller runs as a launchd job that calls --once every 300 seconds
(data/run_gbfs_poll.sh). If the machine sleeps, polls are lost and the log shows the gap.
Collection started 2026-12-14 (DESIGN.md sections 5.3 and 12).

Politeness: one status request per poll (two on the first poll of a day, for station
information), a plain User-Agent with no personal details, a 20 second timeout, and at
most 3 tries per request. The whole poll stops trying after 120 seconds, well inside the
5-minute cadence.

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
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

STATUS_URL = "https://gbfs.divvybikes.com/gbfs/en/station_status.json"
INFO_URL = "https://gbfs.divvybikes.com/gbfs/en/station_information.json"
INDEX_URL = "https://gbfs.divvybikes.com/gbfs/gbfs.json"
CHICAGO = ZoneInfo("America/Chicago")
POLL_SECONDS = 300
USER_AGENT = "bikeshare-capacity-forecasting-poller/1.0 (non-commercial research; one request per 5 minutes)"
TIMEOUT_SECONDS = 20
TRIES = 3
RETRY_WAITS = [10, 30]  # seconds to wait before the 2nd and 3rd tries
POLL_DEADLINE_SECONDS = 120  # no new try starts after this many seconds into a poll
MIN_POLL_GAP_SECONDS = 150  # two ok polls closer than this count once in the coverage table
COVERAGE_RULE = 0.80  # DESIGN.md 5.3: a day with fewer than 80% of expected polls is missing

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
STATUS_HEADER = ["poll_epoch", "poll_utc"] + KEEP_FIELDS
LOG_HEADER = ["poll_utc", "poll_chicago", "feed_last_updated", "n_stations", "result"]
COVERAGE_HEADER = [
    "date_chicago", "first_poll_chicago", "expected_polls", "ok_polls", "failed_polls",
    "coverage", "day_missing", "partial_day",
]

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_OUT = os.path.join(HERE, "raw", "gbfs")
DEFAULT_COVERAGE = os.path.join(REPO, "results", "phaseb_poll_coverage.csv")


# ---------------------------------------------------------------- network

def fetch_bytes(url, deadline):
    """GET a URL with a timeout and up to TRIES tries. Never starts a try after the deadline."""
    last_exc = None
    for attempt in range(TRIES):
        if attempt > 0:
            wait = RETRY_WAITS[attempt - 1]
            if time.monotonic() + wait + TIMEOUT_SECONDS > deadline:
                break
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code == 404:  # moved: retrying the same URL will not help
                break
        except Exception as exc:  # timeouts, resets, short reads
            last_exc = exc
    raise last_exc if last_exc else RuntimeError("no try made before the poll deadline")


def feed_url_from_index(index, feed_name):
    """Find a feed's URL in a gbfs.json index. Handles GBFS 1.x/2.x (data.<lang>.feeds)
    and 3.x (data.feeds). Prefers English."""
    data = index.get("data", {})
    if isinstance(data.get("feeds"), list):
        feed_lists = [data["feeds"]]
    else:
        langs = ["en"] + [k for k in data if k != "en"]
        feed_lists = [data[k]["feeds"] for k in langs if isinstance(data.get(k), dict) and "feeds" in data[k]]
    for feeds in feed_lists:
        for f in feeds:
            if f.get("name") == feed_name:
                return f.get("url")
    return None


def fetch_feed(url, feed_name, deadline):
    """Fetch and decode a feed. If the named URL fails, look it up in gbfs.json and try once more.
    Returns (raw_bytes, parsed_json, url_used)."""
    try:
        raw = fetch_bytes(url, deadline)
        return raw, json.loads(raw.decode("utf-8")), url
    except Exception as first_exc:
        try:
            index = json.loads(fetch_bytes(INDEX_URL, deadline).decode("utf-8"))
            alt = feed_url_from_index(index, feed_name)
        except Exception:
            raise first_exc
        if not alt or alt == url:
            raise first_exc
        raw = fetch_bytes(alt, deadline)
        return raw, json.loads(raw.decode("utf-8")), alt


# ---------------------------------------------------------------- parsing

def parse_station_status(status):
    """Turn a station_status.json response into (feed_last_updated, rows).
    Each row holds KEEP_FIELDS in order; a field missing for a station is ''."""
    feed_updated = status.get("last_updated")
    stations = status["data"]["stations"]
    if not isinstance(stations, list):
        raise ValueError("data.stations is not a list")
    rows = []
    for s in stations:
        if "station_id" not in s:
            raise ValueError("station without station_id")
        rows.append([s.get(k, "") for k in KEEP_FIELDS])
    return feed_updated, rows


def parse_station_information(info):
    return [[s.get(k, "") for k in INFO_FIELDS] for s in info["data"]["stations"]]


# ---------------------------------------------------------------- files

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


def write_gzip_bytes(path, raw):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, path)


def poll_once(out_dir, log_path):
    now_utc = datetime.now(timezone.utc)
    now_chi = now_utc.astimezone(CHICAGO)
    day = now_chi.strftime("%Y-%m-%d")
    status_path = os.path.join(out_dir, f"{day}_station_status.csv.gz")
    status_raw_path = os.path.join(out_dir, f"{day}_station_status_first.json.gz")
    info_path = os.path.join(out_dir, f"{day}_station_information.csv.gz")
    info_raw_path = os.path.join(out_dir, f"{day}_station_information.json.gz")
    os.makedirs(out_dir, exist_ok=True)

    poll_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    poll_epoch = int(now_utc.timestamp())
    deadline = time.monotonic() + POLL_DEADLINE_SECONDS
    feed_updated, n, notes = "", 0, []
    try:
        raw, status, used = fetch_feed(STATUS_URL, "station_status", deadline)
        if used != STATUS_URL:
            notes.append(f"status from index url {used}")
        feed_updated, rows = parse_station_status(status)
        append_gzip_csv(status_path, STATUS_HEADER, [[poll_epoch, poll_utc] + r for r in rows])
        if not os.path.exists(status_raw_path):
            write_gzip_bytes(status_raw_path, raw)
        n = len(rows)
        result = "ok"
    except Exception as exc:  # record the failure and keep going
        result = f"error: {type(exc).__name__}: {exc}"[:200]

    # Station information once per Chicago day (names, capacity, short_name).
    # A failure here is noted but does not make the status poll fail.
    if result == "ok" and not os.path.exists(info_path):
        try:
            raw_i, info, _ = fetch_feed(INFO_URL, "station_information", deadline)
            append_gzip_csv(info_path, INFO_FIELDS, parse_station_information(info))
            write_gzip_bytes(info_raw_path, raw_i)
        except Exception as exc:
            notes.append(f"station_information failed: {type(exc).__name__}")
    if notes:
        result = (result + "; " + "; ".join(notes))[:200]

    new_log = not os.path.exists(log_path)
    with open(log_path, "a", newline="") as f:
        w = csv.writer(f)
        if new_log:
            w.writerow(LOG_HEADER)
        w.writerow([poll_utc, now_chi.strftime("%Y-%m-%d %H:%M:%S %Z"), feed_updated, n, result])
    return result


# ---------------------------------------------------------------- coverage

def expected_polls(day, start=None):
    """Polls expected in one Chicago calendar day: one per 5 minutes of real elapsed time.
    288 on a normal day, 276 on the spring-forward day, 300 on the fall-back day.
    If start (an aware datetime inside the day) is given, count only from start to the end of the day."""
    d0 = datetime(day.year, day.month, day.day, tzinfo=CHICAGO)
    nxt = day + timedelta(days=1)
    d1 = datetime(nxt.year, nxt.month, nxt.day, tzinfo=CHICAGO)
    t0 = d0.timestamp() if start is None else max(d0.timestamp(), start.timestamp())
    return int(round((d1.timestamp() - t0) / POLL_SECONDS))


def coverage_rows(log_path):
    """One row per Chicago day from the poll log. ok polls closer than MIN_POLL_GAP_SECONDS
    to the previous counted ok poll count once (a hand-run poll next to a scheduled one).
    The first day counts expected polls from the first poll only and is flagged partial_day,
    but the 80% rule (day_missing) is applied against the full day, as DESIGN.md 5.3 states."""
    if not os.path.exists(log_path):
        return []
    polls = []
    with open(log_path, newline="") as f:
        for r in csv.DictReader(f):
            t = datetime.strptime(r["poll_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            polls.append((t, r["result"].startswith("ok")))
    if not polls:
        return []
    polls.sort()
    first = polls[0][0].astimezone(CHICAGO)
    by_day, last_ok = {}, None
    for t, ok in polls:
        d = t.astimezone(CHICAGO).date()
        rec = by_day.setdefault(d, {"ok": 0, "fail": 0, "first": t.astimezone(CHICAGO)})
        if ok:
            if last_ok is None or (t - last_ok).total_seconds() >= MIN_POLL_GAP_SECONDS:
                rec["ok"] += 1
                last_ok = t
        else:
            rec["fail"] += 1
    out = []
    today = datetime.now(CHICAGO).date()
    d = first.date()
    while d <= max(max(by_day), today):
        rec = by_day.get(d, {"ok": 0, "fail": 0, "first": None})
        full = expected_polls(d)
        partial = d == first.date() and first > datetime(d.year, d.month, d.day, tzinfo=CHICAGO) + timedelta(seconds=POLL_SECONDS)
        exp = expected_polls(d, first) if partial else full
        ok = min(rec["ok"], exp)
        out.append([
            d.isoformat(),
            rec["first"].strftime("%H:%M:%S") if rec["first"] else "",
            exp, ok, rec["fail"],
            f"{ok / full:.3f}",
            int(ok < COVERAGE_RULE * full),
            int(partial or d == today),
        ])
        d += timedelta(days=1)
    return out


def write_coverage(log_path, coverage_path):
    rows = coverage_rows(log_path)
    os.makedirs(os.path.dirname(coverage_path), exist_ok=True)
    tmp = coverage_path + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COVERAGE_HEADER)
        w.writerows(rows)
    os.replace(tmp, coverage_path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="poll once and exit")
    mode.add_argument("--loop", action="store_true", help="poll every 5 minutes until stopped")
    mode.add_argument("--coverage", action="store_true", help="rebuild the coverage CSV from the log and exit")
    ap.add_argument("--out-dir", default=DEFAULT_OUT, help="where to write (default data/raw/gbfs)")
    ap.add_argument("--coverage-csv", default=DEFAULT_COVERAGE, help="daily coverage table (default results/phaseb_poll_coverage.csv)")
    args = ap.parse_args()

    log_path = os.path.join(args.out_dir, "poll_log.csv")
    os.makedirs(args.out_dir, exist_ok=True)

    def stamp():
        return datetime.now(CHICAGO).strftime("%Y-%m-%d %H:%M:%S %Z")

    if args.coverage:
        write_coverage(log_path, args.coverage_csv)
        return 0

    if args.once:
        result = poll_once(args.out_dir, log_path)
        write_coverage(log_path, args.coverage_csv)
        print(stamp(), result, flush=True)
        return 0 if result.startswith("ok") else 1

    while True:
        # Sleep until the next 5-minute mark on the clock.
        now = time.time()
        time.sleep(POLL_SECONDS - (now % POLL_SECONDS))
        result = poll_once(args.out_dir, log_path)
        write_coverage(log_path, args.coverage_csv)
        print(stamp(), result, flush=True)


if __name__ == "__main__":
    sys.exit(main())
