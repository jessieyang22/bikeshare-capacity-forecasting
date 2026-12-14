"""Tests for the Phase B poller (data/download_gbfs_snapshots.py).

The fixtures are real responses from the Divvy GBFS feed, saved on 2026-12-14:
- tests/fixtures/station_status_excerpt_2026-12-14.json: the first station_status response
  saved by the poller that day (feed last_updated 1797284081, 2,088 stations), cut to 6
  stations with their values unchanged (the first 3, the first with no bike, the first
  with no free dock, and the first not renting). Only an excerpt is kept, because the
  Divvy licence does not allow the feed to be republished as a dataset.
- tests/fixtures/gbfs_index_2026-12-14.json: the gbfs.json feed index, unchanged.

If the full raw snapshot is on this machine (data/raw/gbfs/, not committed), one more test
parses all of it.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""

import csv
import glob
import gzip
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")

spec = importlib.util.spec_from_file_location("gbfs", os.path.join(REPO, "data", "download_gbfs_snapshots.py"))
gbfs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gbfs)


def load(name):
    with open(os.path.join(FIX, name)) as f:
        return json.load(f)


class TestParseStationStatus(unittest.TestCase):
    def setUp(self):
        self.status = load("station_status_excerpt_2026-12-14.json")

    def test_last_updated_and_count(self):
        feed_updated, rows = gbfs.parse_station_status(self.status)
        self.assertEqual(feed_updated, 1797284081)
        self.assertEqual(len(rows), 6)

    def test_fields_kept_in_order_and_unchanged(self):
        _, rows = gbfs.parse_station_status(self.status)
        for s, row in zip(self.status["data"]["stations"], rows):
            self.assertEqual(len(row), len(gbfs.KEEP_FIELDS))
            self.assertEqual(row, [s[k] for k in gbfs.KEEP_FIELDS])

    def test_empty_full_and_not_renting_stations_are_kept(self):
        _, rows = gbfs.parse_station_status(self.status)
        i_bikes = gbfs.KEEP_FIELDS.index("num_bikes_available")
        i_docks = gbfs.KEEP_FIELDS.index("num_docks_available")
        i_renting = gbfs.KEEP_FIELDS.index("is_renting")
        self.assertTrue(any(r[i_bikes] == 0 for r in rows))
        self.assertTrue(any(r[i_docks] == 0 for r in rows))
        self.assertTrue(any(r[i_renting] == 0 for r in rows))

    def test_rows_round_trip_through_gzip_csv(self):
        _, rows = gbfs.parse_station_status(self.status)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "day.csv.gz")
            gbfs.append_gzip_csv(path, gbfs.STATUS_HEADER, [[1, "t1"] + r for r in rows])
            gbfs.append_gzip_csv(path, gbfs.STATUS_HEADER, [[2, "t2"] + r for r in rows])
            with gzip.open(path, "rt", newline="") as f:
                back = list(csv.reader(f))
        self.assertEqual(back[0], gbfs.STATUS_HEADER)
        self.assertEqual(len(back), 1 + 2 * len(rows))  # one header, then both polls
        self.assertEqual(back[1][2:], [str(v) for v in rows[0]])

    def test_missing_station_id_is_an_error(self):
        bad = json.loads(json.dumps(self.status))
        del bad["data"]["stations"][0]["station_id"]
        with self.assertRaises(ValueError):
            gbfs.parse_station_status(bad)

    @unittest.skipUnless(glob.glob(os.path.join(REPO, "data", "raw", "gbfs", "*_station_status_first.json.gz")),
                         "no full raw snapshot on this machine")
    def test_full_raw_snapshot(self):
        path = sorted(glob.glob(os.path.join(REPO, "data", "raw", "gbfs", "*_station_status_first.json.gz")))[0]
        with gzip.open(path, "rt") as f:
            status = json.load(f)
        feed_updated, rows = gbfs.parse_station_status(status)
        self.assertIsInstance(feed_updated, int)
        self.assertGreater(len(rows), 1000)
        self.assertEqual(len({r[0] for r in rows}), len(rows))  # station IDs are unique


class TestFeedIndex(unittest.TestCase):
    def test_station_status_url_found_in_real_index(self):
        index = load("gbfs_index_2026-12-14.json")
        url = gbfs.feed_url_from_index(index, "station_status")
        self.assertTrue(url.startswith("https://"))
        self.assertTrue(url.endswith("/en/station_status.json"))
        self.assertIsNone(gbfs.feed_url_from_index(index, "no_such_feed"))


class TestExpectedPolls(unittest.TestCase):
    def test_normal_and_clock_change_days(self):
        self.assertEqual(gbfs.expected_polls(date(2026, 12, 14)), 288)
        self.assertEqual(gbfs.expected_polls(date(2027, 3, 14)), 276)  # spring forward, 23 hours
        self.assertEqual(gbfs.expected_polls(date(2026, 11, 1)), 300)  # fall back, 25 hours


if __name__ == "__main__":
    unittest.main()
