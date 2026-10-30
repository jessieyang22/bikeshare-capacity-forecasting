"""Download Divvy monthly trip-history zip files from the public S3 bucket.

Plain-English summary
---------------------
Divvy publishes one zip file per month of rides. This script:
1. Asks the public bucket for its list of files.
2. Keeps only the monthly files in the requested range (default 2021-01 to 2025-10).
   The October 2025 file is included only so that rides which start on 2025-09-30 and end
   in October are not lost (the monthly files are not all cut by start time; see data/README_data.md).
3. Downloads each file into data/raw/divvy/ (skipped if already present with the same size).
4. Writes a manifest with the file size, SHA-256 checksum, the server's Last-Modified
   time and the time we downloaded it. The manifest records the data version.

The zip files are NOT unzipped here. Other scripts read the CSV inside each zip directly.
Nothing in data/raw/ is committed to git (see .gitignore), because the Divvy data
license does not allow publishing the trip data.

Usage
-----
    python3 data/download_divvy_trips.py                      # 202101 to 202510 (default)
    python3 data/download_divvy_trips.py --start 202101 --end 202609
    python3 data/download_divvy_trips.py --list-only         # print the bucket listing only

Standard library only (no third-party packages needed).
"""

import argparse
import csv
import hashlib
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone

BUCKET_URL = "https://divvy-tripdata.s3.amazonaws.com/"
MONTHLY_RE = re.compile(r"^(\d{6})-divvy-tripdata\.zip$")

HERE = os.path.dirname(os.path.abspath(__file__))
RAW_DIR = os.path.join(HERE, "raw", "divvy")
MANIFEST = os.path.join(RAW_DIR, "manifest.csv")


def list_bucket():
    """Return a list of (key, size_bytes, last_modified) for every object in the bucket.

    The S3 listing returns at most 1,000 keys per page. This follows the continuation token
    so no key is silently dropped.
    """
    objects = []
    token = None
    while True:
        url = BUCKET_URL + "?list-type=2&max-keys=1000"
        if token:
            url += "&continuation-token=" + urllib.request.quote(token, safe="")
        with urllib.request.urlopen(url, timeout=60) as resp:
            text = resp.read().decode("utf-8")
        # The listing is plain XML with one <Contents> block per object. Each field is read
        # with its own pattern, so the field order inside a block does not matter.
        # A regular expression is used so that no XML parser is involved.
        blocks = text.split("<Contents>")[1:]
        for block in blocks:
            key = re.search(r"<Key>([^<]+)</Key>", block).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
            last_modified = re.search(r"<LastModified>([^<]+)</LastModified>", block).group(1)
            objects.append((key, size, last_modified))
        truncated = re.search(r"<IsTruncated>(true|false)</IsTruncated>", text).group(1) == "true"
        if not truncated:
            break
        token = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", text).group(1)
    return objects


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest):
    """Stream a URL to dest. Returns the Last-Modified header from the server."""
    tmp = dest + ".part"
    with urllib.request.urlopen(url, timeout=300) as resp, open(tmp, "wb") as out:
        last_modified = resp.headers.get("Last-Modified", "")
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, dest)
    return last_modified


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="202101", help="first month, YYYYMM (default 202101)")
    ap.add_argument("--end", default="202510", help="last month, YYYYMM (default 202510)")
    ap.add_argument("--list-only", action="store_true", help="print the listing and exit")
    args = ap.parse_args()

    objects = list_bucket()
    if args.list_only:
        for key, size, lm in objects:
            print(f"{key}\t{size}\t{lm}")
        return 0

    monthly = []
    for key, size, lm in objects:
        m = MONTHLY_RE.match(key)
        if m and args.start <= m.group(1) <= args.end:
            monthly.append((m.group(1), key, size, lm))
    monthly.sort()
    if not monthly:
        print("No monthly files in that range.", file=sys.stderr)
        return 1

    os.makedirs(RAW_DIR, exist_ok=True)
    # Keep the first-download time and checksum of files that were already present.
    old_rows = {}
    if os.path.exists(MANIFEST):
        with open(MANIFEST, newline="") as f:
            old_rows = {r["file"]: r for r in csv.DictReader(f)}
    manifest_rows = []
    for yyyymm, key, size, listed_lm in monthly:
        dest = os.path.join(RAW_DIR, key)
        if os.path.exists(dest) and os.path.getsize(dest) == size:
            status = "kept (same size)"
            server_lm = listed_lm
        else:
            status = "downloaded"
            server_lm = download(BUCKET_URL + key, dest)
            if os.path.getsize(dest) != size:
                print(f"SIZE MISMATCH for {key}: listed {size}, got {os.path.getsize(dest)}", file=sys.stderr)
                return 2
        old = old_rows.get(key)
        if status.startswith("kept") and old:
            retrieved = old["retrieved_utc"]
            server_lm = old["server_last_modified"] or server_lm
        else:
            retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest_rows.append({
            "month": yyyymm,
            "file": key,
            "bytes": os.path.getsize(dest),
            "sha256": sha256_of(dest),
            "server_last_modified": server_lm or listed_lm,
            "retrieved_utc": retrieved,
            "status": status,
        })
        print(f"{yyyymm} {status} {size} bytes", flush=True)

    # The manifest is written after every run, covering all months requested this run.
    with open(MANIFEST, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest_rows[0].keys()))
        w.writeheader()
        w.writerows(manifest_rows)
    print(f"Wrote {MANIFEST} ({len(manifest_rows)} files).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
