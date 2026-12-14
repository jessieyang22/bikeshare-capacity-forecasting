# Data files: what they are and how they were retrieved

Nothing in `data/raw/` or `data/interim/` is committed (see `.gitignore`). Every file here
can be rebuilt by the scripts in `data/` and `src/`. Checksums below are from the run on
2026-10-30 (UTC).

## Raw files (data/raw/, not committed)

| File | What it is | Retrieved | Checksum / size | Script |
|---|---|---|---|---|
| `data/raw/divvy/YYYYMM-divvy-tripdata.zip` (58 files, 202101 to 202510) | Divvy monthly trip history. One row per ride: start and end time, station names and IDs, coordinates, bike type, member or casual. | 2026-10-30 | Per-file SHA-256 and server `Last-Modified` in `data/raw/divvy/manifest.csv`. Total about 990 MB. | `data/download_divvy_trips.py` |
| `data/raw/weather/open_meteo_chicago_hourly_2021-01-01_2026-09-30.json` | Hourly temperature (2 m), precipitation and 10 m wind speed for 41.86 N, 87.65 W (Chicago), in GMT. 50,376 hours. | 2026-10-30 03:20 UTC | SHA-256 `48e224911b980b4ea658ed106c46bbd6bedf6c5824e0179573a2015b83c947ec`, 1,688,511 bytes. See `data/raw/weather/manifest.csv`. | `data/download_weather.py` |
| `data/raw/gbfs/station_information_2026-10-29.json` | Divvy station list (names, coordinates, dock capacity) from the public GBFS feed. | 2026-10-29 | SHA-256 `73be4d36e750283501fcdb5f89c7d174a4d10dfa95ffbb8176a8c8ab2bf4e29a`, 1,133,413 bytes. | `src/station_set.py` |
| `data/raw/gbfs/YYYY-MM-DD_station_status.csv.gz`, `..._station_status_first.json.gz`, `..._station_information.csv.gz`, `..._station_information.json.gz`, `poll_log.csv` | Phase B station status, one block of rows per 5-minute poll, appended to one file per Chicago day. The first full status response of each day and the daily station information are also kept as raw JSON. | From 2026-12-14 15:33 CST (pre-registered start 2026-11-02 was missed, see DESIGN.md section 12) | Daily coverage in `results/phaseb_poll_coverage.csv` (committed). | `data/download_gbfs_snapshots.py`, run every 300 seconds by launchd through `data/run_gbfs_poll.sh` |

Divvy data licence: Divvy Data License Agreement (divvybikes.com/data-license-agreement).
Use as source material for a non-commercial analysis is allowed. Redistribution of the
data as a dataset is not, which is why the raw files are not committed.

Weather licence: Open-Meteo archive, CC BY 4.0. Attribution is given in the README.

## Derived files (data/interim/, not committed)

| File | What it is | Made by |
|---|---|---|
| `data/interim/hourly_counts_300.csv.gz` | 7.76 million rows: each row is a station (legacy ID) and a clock hour with at least one start or end. Counts of rides starting and ending in that hour. About 29 MB. | `src/c1_pipeline.py` |
| `data/interim/c2_arrays.npz` | Station-by-hour arrays (starts and ends), hour-level weather, holiday flag, day-of-week and month, and flags for the two daylight-saving hours. About 11 MB. | `src/c2_demand.py build` |
| `data/interim/c2_preds_*.npz` | Model predictions and intervals for validation and test windows, by variant. Used only by the scoring step. | `src/c2_demand.py fit` |
| `data/interim/holidays_daily.csv` | One row per calendar day with the US federal holiday flag. | `src/holidays_flags.py` |

## Small derived tables (results/, committed)

See `results/` and the README. Every committed CSV or JSON is under 5 MB.

## Retrieval rules

- Each download script saves the SHA-256 and the server's `Last-Modified` value next to the file.
- `download_divvy_trips.py` keeps a file if its size matches the previous download, and records "kept (same size)" in the manifest.
- The GBFS status poller writes a line to `data/raw/gbfs/poll_log.csv` for every poll, including failed polls.
- Re-running `download_weather.py` overwrites the saved weather file. On 2026-10-30 a re-run returned the same
  hourly values as the pinned file, but a different byte count and hash (1,688,512 bytes), because the API adds a
  `generationtime_ms` field. The pinned file in the table above (1,688,511 bytes) is the reference.
