"""C2 post-hoc checks: diagnostics and comparisons computed from the frozen predictions.

Plain-English summary
---------------------
This file does not refit any model, does not change any frozen setting, and does not
rewrite the frozen test results (c2_test_metrics_main.csv, c2_rule_check_main.json,
c2_bootstrap_main.csv). It reads the saved predictions and arrays and writes new files
named results/c2_posthoc_*.csv. Everything here is a second look at the same data.
Each output is labelled as post-hoc in the README. None of them is a rule pass.

Parts
  1. Paired day-block bootstrap. Two models are scored on the same resampled days, so the
     difference between them is measured directly (main minus R2, main minus R3, GBM minus
     NB, NB against the B1 comparator, NB against B2 on validation).
  2. Interval diagnostics: integer 80% coverage, randomized probability-integral-transform
     (PIT) shares, and the share of lower bounds equal to 0.
  3. Post-hoc median check: the integer median of the NB distribution, and the NB mean
     scaled by 0.84. Both are diagnostics, not rule passes.
  4. Trend: July to September starts per station-hour in each year 2021 to 2025, and the
     monthly ratios of 2025 to 2024 network starts.
  5. Validation bias by hour of day for the NB model.
  6. Spring-forward false zero lag: station-hours whose one-week lag points at the
     nonexistent 02:00 hour (set to 0 in the code, not missing).
  7. Lag-correlation check for the placebo weather (R3): corr(temp_t, temp_{t-168}).
  8. ID drift: how much of each numeric station ID's 2021 to 2024 starts come from its
     most common name.
  9. Provenance: sha256 and modification time of the prediction and metric files.
 10. Station-level flags: stations with zero test-window starts, and stations whose July to
     September 2025 starts are below half of July to September 2024 (results/c2_posthoc_station_flags.csv).

Usage:  python3 src/c2_posthoc_checks.py
"""

import hashlib
import json
import os
import sys
import time

import numpy as np
import pandas as pd
from scipy import stats

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import c2_demand as c2  # noqa: E402  (constants and helpers; no model is refit here)

ROOT = os.path.join(HERE, "..")
INTERIM = os.path.join(ROOT, "data", "interim")
RESULTS = os.path.join(ROOT, "results")
N_BOOT = 2000
SEED = c2.SEED
PIT_SEED = 20261031


def load_preds(variant):
    z = np.load(os.path.join(INTERIM, f"c2_preds_{variant}.npz"))
    return {k: z[k] for k in z.files}


def unit_index(H, sub, block=1):
    """Row-level unit (day) index for the stacked station-hour rows."""
    _, day_of_hour = c2.day_index(H, sub)
    unit = day_of_hour // block
    unit_row = np.repeat(unit, len(sub))
    return unit_row, int(unit.max()) + 1


def paired_mae_boot(unit_row, n_units, mask, err_a, err_b, draws):
    """Bootstrap of mean(err_a) - mean(err_b) over resampled units, same draws for both."""
    cnt = np.bincount(unit_row[mask], minlength=n_units).astype(float)
    sa = np.bincount(unit_row[mask], weights=err_a[mask], minlength=n_units)
    sb = np.bincount(unit_row[mask], weights=err_b[mask], minlength=n_units)
    cs = cnt[draws].sum(axis=1)
    diff_b = sa[draws].sum(axis=1) / cs - sb[draws].sum(axis=1) / cs
    point = sa.sum() / cnt.sum() - sb.sum() / cnt.sum()
    return float(point), float(np.percentile(diff_b, 2.5)), float(np.percentile(diff_b, 97.5))


def paired_ratio_boot(unit_row, n_units, mask, err_a, err_b, draws):
    cnt = np.bincount(unit_row[mask], minlength=n_units).astype(float)
    sa = np.bincount(unit_row[mask], weights=err_a[mask], minlength=n_units)
    sb = np.bincount(unit_row[mask], weights=err_b[mask], minlength=n_units)
    ra = sa[draws].sum(axis=1) / sb[draws].sum(axis=1)
    point = sa.sum() / sb.sum()
    return float(point), float(np.percentile(ra, 2.5)), float(np.percentile(ra, 97.5))


def part1_paired(rows):
    main = load_preds("main")
    R2 = load_preds("R2")
    R3 = load_preds("R3")
    gbm_test = main["gbm_mu_test"]
    for window, H_key, y_key, sub_key in [("test", "test_H", "test_y", "test_sub"),
                                          ("validation", "val_H", "val_y", "val_sub")]:
        H = main[H_key]
        sub = main[sub_key]
        y = main[y_key]
        unit_row, n_units = unit_index(H, sub)
        mask = np.ones(len(y), bool)
        rng = np.random.default_rng(SEED)
        draws = rng.integers(0, n_units, size=(N_BOOT, n_units))
        pre = "test" if window == "test" else "val"
        e_main = np.abs(y - main[f"{pre}_mu_nb"])
        e_r2 = np.abs(y - R2[f"{pre}_mu_nb"])
        e_r3 = np.abs(y - R3[f"{pre}_mu_nb"])
        for label, e_b in [("main minus R2 (no weather), MAE", e_r2),
                           ("main minus R3 (placebo weather), MAE", e_r3)]:
            p, lo, hi = paired_mae_boot(unit_row, n_units, mask, e_main, e_b, draws)
            rows.append(dict(window=window, comparison=label, point=p, ci95_low=lo, ci95_high=hi))
        if window == "test":
            e_gbm = np.abs(y - gbm_test)
            p, lo, hi = paired_mae_boot(unit_row, n_units, mask, e_gbm, e_main, draws)
            rows.append(dict(window=window, comparison="GBM minus NB, MAE", point=p, ci95_low=lo, ci95_high=hi))
            e_b1 = np.abs(y - main["test_b1"])
            p, lo, hi = paired_ratio_boot(unit_row, n_units, mask, e_main, e_b1, draws)
            rows.append(dict(window=window, comparison="NB MAE / B1 MAE (ratio)", point=p, ci95_low=lo, ci95_high=hi))
            e_b2 = np.abs(y - main["test_b2"])
            p, lo, hi = paired_ratio_boot(unit_row, n_units, mask, e_main, e_b2, draws)
            rows.append(dict(window=window, comparison="NB MAE / B2 MAE (ratio)", point=p, ci95_low=lo, ci95_high=hi))
        else:
            e_b2 = np.abs(y - main["val_b2"])
            p, lo, hi = paired_mae_boot(unit_row, n_units, mask, e_main, e_b2, draws)
            rows.append(dict(window=window, comparison="NB minus B2, MAE", point=p, ci95_low=lo, ci95_high=hi))
            e_b1 = np.abs(y - main["val_b1"])
            p, lo, hi = paired_mae_boot(unit_row, n_units, mask, e_main, e_b1, draws)
            rows.append(dict(window=window, comparison="NB minus B1, MAE", point=p, ci95_low=lo, ci95_high=hi))
            p, lo, hi = paired_ratio_boot(unit_row, n_units, mask, e_main, e_b2, draws)
            rows.append(dict(window=window, comparison="NB MAE / B2 MAE (ratio)", point=p, ci95_low=lo, ci95_high=hi))
    return main, R2, R3


def part2_intervals(main, rows):
    for window in ("validation", "test"):
        pre = "val" if window == "validation" else "test"
        y = main[f"{pre}_y"].astype(float)
        mu = main[f"{pre}_mu_nb"]
        alpha = float(main["alpha"])
        n = 1.0 / alpha
        p = 1.0 / (1.0 + alpha * mu)
        d = stats.nbinom(n, p)
        lo80, hi80 = main[f"{pre}_nb_lo80"], main[f"{pre}_nb_hi80"]
        rows.append(dict(window=window, item="integer NB 80% coverage (uncorrected)",
                         value=float(np.mean((y >= lo80) & (y <= hi80)))))
        implied = d.cdf(hi80) - d.cdf(lo80 - 1)
        rows.append(dict(window=window, item="model-implied 80% coverage of the integer interval (mean of P(lo <= Y <= hi) under the NB)",
                         value=float(np.mean(implied))))
        rows.append(dict(window=window, item="share of rows with lower 80% bound equal to 0",
                         value=float(np.mean(lo80 == 0))))
        # randomized PIT: u uniform between F(y-1) and F(y)
        rng = np.random.default_rng(PIT_SEED)
        F_hi = d.cdf(y)
        F_lo = d.cdf(y - 1)
        u = F_lo + rng.uniform(size=len(y)) * (F_hi - F_lo)
        rows.append(dict(window=window, item="randomized PIT central 80% share (0.10 to 0.90)",
                         value=float(np.mean((u > 0.1) & (u < 0.9)))))
        dec = np.histogram(u, bins=np.linspace(0, 1, 11))[0] / len(u)
        for k, s in enumerate(dec):
            rows.append(dict(window=window, item=f"randomized PIT decile share {k + 1}", value=float(s)))


def part3_median(main, rows):
    for window in ("validation", "test"):
        pre = "val" if window == "validation" else "test"
        y = main[f"{pre}_y"].astype(float)
        mu = main[f"{pre}_mu_nb"]
        alpha = float(main["alpha"])
        d = stats.nbinom(1.0 / alpha, 1.0 / (1.0 + alpha * mu))
        med = d.ppf(0.5)
        rows.append(dict(window=window, model="NB integer median (post-hoc)", mae=float(np.mean(np.abs(y - med)))))
        rows.append(dict(window=window, model="NB mean scaled by 0.84 (post-hoc)", mae=float(np.mean(np.abs(y - 0.84 * mu)))))
        rows.append(dict(window=window, model="NB mean (frozen)", mae=float(np.mean(np.abs(y - mu)))))
        rows.append(dict(window=window, model="B2 (frozen)", mae=float(np.mean(np.abs(y - main[f'{pre}_b2'])))))


def part4_trend(A, rows, monthly_rows):
    Ys = A["Ys"].astype(float)
    ex = A["nonexist"]
    idx = c2.HOURS
    month = idx.month
    year = idx.year
    S = Ys.shape[1]
    for y_ in range(2021, 2026):
        m = (year == y_) & np.isin(month, [7, 8, 9]) & (~ex)
        rows.append(dict(year=y_, quantity="July-Sept starts per station-hour (297 stations)",
                         value=float(Ys[m].mean())))
    for y_ in (2024, 2025):
        for mo in (7, 8, 9):
            m = (year == y_) & (month == mo) & (~ex)
            monthly_rows.append(dict(year=y_, month=mo, network_starts=float(Ys[m].sum()),
                                     starts_per_station_hour=float(Ys[m].mean())))
    mdf = pd.DataFrame(monthly_rows)
    for mo in (7, 8, 9):
        a = mdf[(mdf.year == 2025) & (mdf.month == mo)].network_starts.iloc[0]
        b = mdf[(mdf.year == 2024) & (mdf.month == mo)].network_starts.iloc[0]
        rows.append(dict(year=2025, quantity=f"network starts ratio 2025/2024, month {mo}", value=float(a / b)))
    # per-station July-Sept ratio 2025/2024
    s24 = np.array([Ys[(year == 2024) & np.isin(month, [7, 8, 9]) & (~ex), j].sum() for j in range(S)])
    s25 = np.array([Ys[(year == 2025) & np.isin(month, [7, 8, 9]) & (~ex), j].sum() for j in range(S)])
    ok = s24 > 0
    rows.append(dict(year=2025, quantity="per-station July-Sept starts ratio 2025/2024, median",
                     value=float(np.median(s25[ok] / s24[ok]))))


def part5_hour_bias(main, rows):
    H = main["val_H"]
    sub = main["val_sub"]
    y = main["val_y"]
    mu = main["val_mu_nb"]
    hr = np.repeat(c2.HOURS[H].hour.values, len(sub))
    for h in range(24):
        m = hr == h
        rows.append(dict(window="validation", item=f"NB mean / observed starts, hour {h:02d}",
                         value=float(mu[m].mean() / y[m].mean()) if y[m].mean() > 0 else float("nan")))


def part6_lag_defect(A, rows):
    ex = A["nonexist"]
    T = len(ex)
    LAG = c2.LAG
    windows = {"training": c2.mask_range(*c2.WINDOWS["main"]["train"]),
               "validation": c2.mask_range(*c2.VAL), "test": c2.mask_range(*c2.TEST)}
    S = A["Ys"].shape[1]
    target = np.zeros(T, bool)
    e_idx = np.where(ex)[0]
    for e in e_idx:
        t = e + LAG
        if t < T and not ex[t]:
            target[t] = True
    for name, H in windows.items():
        n_hours = int(target[H].sum())
        rows.append(dict(window=name, item="hours whose one-week lag is a nonexistent hour (set to zero)",
                         value=n_hours))
        rows.append(dict(window=name, item="station-hours with a false zero lag",
                         value=n_hours * S))
    rows.append(dict(window="all", item="nonexistent (spring-forward) hours in the grid", value=int(ex.sum())))


def part7_weather_corr(A, rows):
    temp = A["temp"]
    LAG = c2.LAG
    for name, H in [("training", c2.mask_range(*c2.WINDOWS["main"]["train"])),
                    ("test", c2.mask_range(*c2.TEST))]:
        a = temp[H]
        b = temp[H - LAG]
        rows.append(dict(window=name, item="corr(temp_t, temp_t-168)", value=float(np.corrcoef(a, b)[0, 1])))


def part8_id_drift(rows):
    d = pd.read_csv(os.path.join(RESULTS, "station_id_drift.csv"), dtype=str)
    d = d[d.kind == "id"].copy()
    analysis_ids = set(pd.read_csv(os.path.join(RESULTS, "station_set_300.csv"), dtype=str).start_station_id)
    d = d[d.key.isin(analysis_ids)].copy()
    d["total_starts"] = d.total_starts.astype(float)
    d["top_partner_starts"] = d.top_partner_starts.astype(float)
    d["top_share"] = d.top_partner_starts / d.total_starts
    d = d[d.total_starts > 0]
    rows.append(dict(window="2021-2024", item="analysis station IDs in the drift file", value=int(len(d))))
    rows.append(dict(window="2021-2024", item="IDs whose top name covers below 90% of starts", value=int((d.top_share < 0.90).sum())))
    rows.append(dict(window="2021-2024", item="IDs whose top name covers below 70% of starts", value=int((d.top_share < 0.70).sum())))
    worst = d.sort_values("top_share").head(5)
    for _, r in worst.iterrows():
        rows.append(dict(window="2021-2024", item=f"lowest top-name share: ID {r.key} ({r.top_partner})",
                         value=float(r.top_share)))


def part9_provenance(rows):
    files = [os.path.join(INTERIM, "c2_preds_main.npz"), os.path.join(RESULTS, "c2_test_metrics_main.csv"),
             os.path.join(RESULTS, "c2_rule_check_main.json"), os.path.join(INTERIM, "c2_arrays.npz")]
    for f in files:
        h = hashlib.sha256(open(f, "rb").read()).hexdigest()
        mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(f)))
        rows.append(dict(window="provenance", item=os.path.relpath(f, ROOT), value=f"sha256={h} mtime={mtime}"))


def part10_station_flags(A):
    """Station-level flags: zero test-window starts, and July-Sept 2025/2024 starts ratio below 0.5."""
    Ys = A["Ys"].astype(np.int64)
    ex = A["nonexist"]
    stations = list(A["stations"])
    month = c2.HOURS.month.values
    year = c2.HOURS.year.values
    summer = np.isin(month, [7, 8, 9]) & (~ex)
    H_te = c2.mask_range(*c2.TEST)
    names = pd.read_csv(os.path.join(RESULTS, "station_set_300.csv"), dtype=str)
    name_of = dict(zip(names.start_station_id, names.most_common_name))
    cw = pd.read_csv(os.path.join(RESULTS, "c1_crosswalk_300.csv"), dtype=str)
    method_of = dict(zip(cw.legacy_id, cw.method))
    rows = []
    for j, sid in enumerate(stations):
        s24 = int(Ys[(year == 2024) & summer, j].sum())
        s25 = int(Ys[(year == 2025) & summer, j].sum())
        test_starts = int(Ys[H_te, j].sum())
        rows.append(dict(station=sid, name=name_of.get(sid, ""), crosswalk_method=method_of.get(sid, ""),
                         test_window_starts=test_starts, july_sept_2024_starts=s24, july_sept_2025_starts=s25,
                         ratio_2025_over_2024=(s25 / s24) if s24 > 0 else np.nan,
                         flag_zero_test_starts=int(test_starts == 0),
                         flag_ratio_below_0_5=int(s24 > 0 and s25 / s24 < 0.5)))
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(RESULTS, "c2_posthoc_station_flags.csv"), index=False)
    print(f"stations with zero test-window starts: {int(df.flag_zero_test_starts.sum())}")
    print(f"stations with July-Sept 2025/2024 ratio below 0.5: {int(df.flag_ratio_below_0_5.sum())}")
    print(df[(df.flag_zero_test_starts == 1) | (df.flag_ratio_below_0_5 == 1)].to_string(index=False))
    return df


def main():
    A = c2.load_arrays()
    paired, intervals, median, trend, hourb, lag, wcorr, drift, prov = ([] for _ in range(9))
    monthly = []
    main_p, _, _ = part1_paired(paired)
    _, n_week = unit_index(main_p["test_H"], main_p["test_sub"], block=7)
    _, n_day = unit_index(main_p["test_H"], main_p["test_sub"], block=1)
    paired.append(dict(window="test", comparison=f"bootstrap blocks: days={n_day}, weeks={n_week}", point=np.nan,
                       ci95_low=np.nan, ci95_high=np.nan))
    part2_intervals(main_p, intervals)
    part3_median(main_p, median)
    part4_trend(A, trend, monthly)
    part5_hour_bias(main_p, hourb)
    part6_lag_defect(A, lag)
    part7_weather_corr(A, wcorr)
    part8_id_drift(drift)
    part9_provenance(prov)
    part10_station_flags(A)

    pd.DataFrame(paired).to_csv(os.path.join(RESULTS, "c2_posthoc_paired_bootstrap.csv"), index=False)
    pd.DataFrame(intervals).to_csv(os.path.join(RESULTS, "c2_posthoc_interval_diagnostics.csv"), index=False)
    pd.DataFrame(median).to_csv(os.path.join(RESULTS, "c2_posthoc_median_check.csv"), index=False)
    pd.DataFrame(trend).to_csv(os.path.join(RESULTS, "c2_posthoc_trend.csv"), index=False)
    pd.DataFrame(monthly).to_csv(os.path.join(RESULTS, "c2_posthoc_monthly_network.csv"), index=False)
    pd.DataFrame(hourb).to_csv(os.path.join(RESULTS, "c2_posthoc_validation_hour_bias.csv"), index=False)
    pd.DataFrame(lag).to_csv(os.path.join(RESULTS, "c2_posthoc_spring_forward_lag.csv"), index=False)
    pd.DataFrame(wcorr).to_csv(os.path.join(RESULTS, "c2_posthoc_weather_lag_corr.csv"), index=False)
    pd.DataFrame(drift).to_csv(os.path.join(RESULTS, "c2_posthoc_id_drift_summary.csv"), index=False)
    pd.DataFrame(prov).to_csv(os.path.join(RESULTS, "c2_posthoc_provenance.csv"), index=False)
    for name, rows in [("paired", paired), ("intervals", intervals), ("median", median), ("trend", trend),
                       ("lag", lag), ("weather_corr", wcorr), ("drift", drift)]:
        print(f"--- {name}")
        print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main()
