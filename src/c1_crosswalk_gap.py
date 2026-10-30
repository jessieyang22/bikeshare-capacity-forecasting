"""C1 check: how many test-window starts does each station-matching rule capture?

Plain-English summary
---------------------
The 2025 trip files use new station IDs (CHI-format) and new names. The demand counts use the
crosswalk in results/c1_crosswalk_300.csv. This check counts July to September 2025 starts (the
test window), keeping each ride by its start time in three ways, using the same cleaning rules as src/c1_pipeline.py (rides under 60
seconds and rides with unreadable times are dropped):

  name rule : the start station name is a crosswalk name for one of the 297 analysis stations
              (the method the pipeline uses);
  ID rule   : the start station ID is a crosswalk new ID for one of the 297 analysis stations;
  model     : the starts in the frozen model's test-window arrays (data/interim/c2_arrays.npz).

It writes results/c1_crosswalk_gap_2025Q3.csv. It changes no model and no frozen result.

Usage:  python3 src/c1_crosswalk_gap.py
"""

import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import c1_pipeline as c1  # noqa: E402

TEST_MONTHS = ("202507", "202508", "202509")
RESULTS = c1.RESULTS
INTERIM = c1.INTERIM


def main():
    cw = pd.read_csv(c1.CROSSWALK if hasattr(c1, "CROSSWALK") else os.path.join(RESULTS, "c1_crosswalk_300.csv"), dtype=str)
    cw = cw[cw.method != "unmatched"]
    name_to_legacy = {r.new_name: r.legacy_id for r in cw.itertuples() if r.new_name}
    id_to_legacy = {r.new_id: r.legacy_id for r in cw.itertuples() if isinstance(r.new_id, str) and r.new_id}
    analysis = set(cw.legacy_id)

    rows = []
    tot = dict(name=0, id=0, both=0, name_only=0, id_only=0)
    # The monthly files are not cut by start time, so each file is read and rides are kept by
    # their start time (July 1 to September 30, 2025 inclusive). The files read are 202506 to 202510.
    for m, path in c1.month_files("202506", "202510"):
        df = c1.read_month(path)
        start_ts = pd.to_datetime(df.started_at, format="ISO8601", errors="coerce")
        end_ts = pd.to_datetime(df.ended_at, format="ISO8601", errors="coerce")
        dur = (end_ts - start_ts).dt.total_seconds()
        bad_time = start_ts.isna() | end_ts.isna()
        in_q3 = (start_ts >= pd.Timestamp("2025-07-01")) & (start_ts < pd.Timestamp("2025-10-01"))
        keep = ~bad_time & ~((dur < c1.MIN_SECONDS) & ~bad_time) & in_q3
        if not in_q3.any():
            continue
        by_name = df.start_station_name.map(name_to_legacy)
        by_id = df.start_station_id.map(id_to_legacy)
        name_ok = by_name.notna() & keep
        id_ok = by_id.notna() & keep
        both = name_ok & id_ok & (by_name == by_id)
        r = dict(month=m, starts_name_rule=int(name_ok.sum()), starts_id_rule=int(id_ok.sum()),
                 starts_both_rules=int(both.sum()), name_only=int((name_ok & ~id_ok).sum()),
                 id_only=int((id_ok & ~name_ok).sum()),
                 id_and_name_point_to_different_stations=int((name_ok & id_ok & (by_name != by_id)).sum()))
        rows.append(r)
        for k, key in [("name", "starts_name_rule"), ("id", "starts_id_rule"), ("both", "starts_both_rules"),
                       ("name_only", "name_only"), ("id_only", "id_only")]:
            tot[k] += r[key]

    # frozen model test-window starts at the 297 analysis stations (all hours in the test window)
    A = np.load(os.path.join(INTERIM, "c2_arrays.npz"))
    stations = list(A["stations"])
    Ys = A["Ys"].astype(np.int64)
    import c2_demand as c2  # noqa: E402
    H = c2.mask_range(*c2.TEST)
    model_total = int(Ys[H].sum())
    rows.append(dict(month="model_test_window_arrays", starts_name_rule=model_total,
                     starts_id_rule=np.nan, starts_both_rules=np.nan, name_only=np.nan, id_only=np.nan,
                     id_and_name_point_to_different_stations=np.nan))
    out = pd.DataFrame(rows)
    out.to_csv(os.path.join(RESULTS, "c1_crosswalk_gap_2025Q3.csv"), index=False)
    print(out.to_string(index=False))
    print("totals over July to September 2025:", tot, "model arrays:", model_total,
          "name rule minus model:", tot["name"] - model_total)


if __name__ == "__main__":
    main()
