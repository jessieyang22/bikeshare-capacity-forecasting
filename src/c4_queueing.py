"""C4 (Phase A, steady-state version only): where could a station run out of bikes or docks?

Plain-English summary
---------------------
Each station has a fixed dock count, C. The number of bikes at the station can be any whole
number from 0 to C. Bikes leave at rate lambda_out (rides that start there) and come back at
rate lambda_in (rides that end there). If both rates are held constant for an hour, the chance
of each number of bikes settles to a fixed pattern. Its ratio between neighbouring numbers is
rho = lambda_in / lambda_out. The chance of being empty is the chance of 0 bikes; the chance of
being full is the chance of C bikes.

Inputs (all real, all from earlier steps)
  lambda_out: NB demand forecast from src/c2_demand.py (main variant), test window (July to
              September 2025). This is the frozen forecast, not refit here.
  lambda_in:  baseline return rate = average ride ENDS at the same station and hour of week
              over the training years 2021 to 2024. Two versions are run:
                PRIMARY: July to September months only (same season as the forecast).
                SENSITIVITY: all months (the version used in the first C4 run, which put a
                winter-and-spring return rate against a summer departure forecast).
              Spring-forward nonexistent hours are excluded from the average.
  C:          dock count from the 2026-10-29 GBFS station list. Two ways to link a trip station
              to its GBFS record are run:
                PRIMARY: the crosswalk's 2025 trip-file station ID (for example CHI01747), looked
                         up as the GBFS short name. This is the same station identity the
                         demand model used.
                SENSITIVITY: results/station_map_300.csv, which matches the 2021 to 2024 station
                         name to the GBFS station name (src/station_map.py).
              Stations without a capacity under a method are listed and excluded.

Phase A limit: the trip files record movement, not the number of bikes present. So the result
here is a model-based probability for ranking, not a check against observed empty or full
events. The DESIGN.md rule (Spearman with observed frequency above 0.3, and a predicted to
observed ratio between 0.5 and 2.0) needs the Phase B inventory data and is reported as NOT RUN.

Also included, labelled "simulation check": a Gillespie simulation of the same birth-death
chain for a few settings, to confirm that the closed-form code is right. Its outputs are a code
check only and are not results.

Outputs (results/)
  c4_station_summary_test.csv     PRIMARY, one row per station: mean P(empty), P(full), P(empty or full)
  c4_top50_station_hours.csv      PRIMARY, the 50 station-hours with the highest P(empty or full)
  c4_daily_flags_test.csv         PRIMARY, per test day: count of station-hours with P(empty or full) > 0.5
  c4_sensitivity_capacity.csv     PRIMARY, the same counts if capacity is raised 10% or 20% (counterfactual)
  c4_variant_comparison.csv       all variants side by side (arrival baseline x capacity source)
  c4_capacity_source_check.csv    per analysis station: crosswalk-based and station-map capacity
  c4_simulation_check.csv         simulation check (code test only)
  c4_run_info.json                run metadata, including the 2025 / arrival ratio per variant

Usage:  python3 src/c4_queueing.py
"""

import json
import os

import numpy as np
import pandas as pd
from scipy.special import logsumexp

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
INTERIM = os.path.join(ROOT, "data", "interim")
RESULTS = os.path.join(ROOT, "results")
RAW_GBFS = os.path.join(ROOT, "data", "raw", "gbfs", "station_information_2026-10-29.json")
CROSSWALK = os.path.join(RESULTS, "c1_crosswalk_300.csv")
EPS = 0.01  # floor on hourly rates (a station with no rides in an hour gets this rate)
SUMMER = [7, 8, 9]


def steady_state_probs(lam_out, lam_in, C):
    """Return P(0 bikes) and P(C bikes) for a birth-death chain on 0..C.

    Births (a bike is returned) at lam_in while there is a free dock (k < C).
    Deaths (a bike is rented) at lam_out while there is a bike (k > 0).
    Stationary distribution: pi_k proportional to rho**k, rho = lam_in / lam_out.
    """
    lam_out = np.maximum(lam_out, EPS)
    lam_in = np.maximum(lam_in, EPS)
    log_rho = np.log(lam_in) - np.log(lam_out)
    k = np.arange(C + 1)
    logw = np.outer(log_rho, k)  # shape (n, C+1)
    logZ = logsumexp(logw, axis=1)
    p0 = np.exp(0 - logZ)
    pC = np.exp(logw[:, -1] - logZ)
    return p0, pC


def capacity_from_crosswalk(stations):
    """Dock count for each analysis station, via the crosswalk's 2025 trip-file ID."""
    with open(RAW_GBFS, "rb") as f:
        live = json.loads(f.read().decode("utf-8"))["data"]["stations"]
    by_short = {s["short_name"]: s["capacity"] for s in live if "short_name" in s}
    cw = pd.read_csv(CROSSWALK, dtype=str)
    new_id = dict(zip(cw.legacy_id, cw.new_id.where(cw.method != "unmatched")))
    out = {}
    for sid in stations:
        nid = new_id.get(sid)
        out[sid] = float(by_short[nid]) if isinstance(nid, str) and nid in by_short else np.nan
    return out


def capacity_from_station_map(stations):
    mp = pd.read_csv(os.path.join(RESULTS, "station_map_300.csv"), dtype=str)
    cap = {}
    for sid, c in zip(mp.legacy_station_id, mp.gbfs_capacity):
        try:
            cap[sid] = float(c)
        except (TypeError, ValueError):
            cap[sid] = np.nan
    return {sid: cap.get(sid, np.nan) for sid in stations}


def return_rate(Ye, how, train_hours, sub, months_mask):
    """Average ends by station and hour of week over the selected training hours."""
    Ye_sub = Ye[:, sub].astype(float)
    sums = np.zeros((168, len(sub)))
    cnt = np.zeros(168)
    hrs = train_hours[months_mask[train_hours]]
    np.add.at(sums, how[hrs], Ye_sub[hrs])
    np.add.at(cnt, how[hrs], 1)
    return sums / np.maximum(cnt, 1)[:, None]


def run_variant(name, H, sub, lam_out, lam_in, cap_by_station, sids):
    """Return per-station probabilities and summary numbers for one variant."""
    has_cap = np.array([not np.isnan(cap_by_station[s]) for s in sids])
    use = np.where(has_cap)[0]
    pairs = []
    for j in use:
        Cj = int(cap_by_station[sids[j]])
        p0, pC = steady_state_probs(lam_out[:, j], lam_in[:, j], Cj)
        pairs.append((j, Cj, p0, pC))
    pe_all = np.concatenate([p0 + pC for _, _, p0, pC in pairs])
    dep = float(lam_out[:, use].mean())
    arr = float(lam_in[:, use].mean())
    summary = dict(
        variant=name, stations_with_capacity=int(has_cap.sum()), stations_excluded=int((~has_cap).sum()),
        mean_departure_rate=dep, mean_arrival_rate=arr, arrival_over_departure=arr / dep,
        mean_p_empty=float(np.mean([p0.mean() for _, _, p0, _ in pairs])),
        mean_p_full=float(np.mean([pC.mean() for _, _, _, pC in pairs])),
        mean_p_empty_or_full=float(pe_all.reshape(len(pairs), -1).mean()),
        station_hours=int(pe_all.size),
        station_hours_p_empty_or_full_gt_0_5=int((pe_all > 0.5).sum()),
        share_station_hours_gt_0_5=float((pe_all > 0.5).mean()),
    )
    return summary, pairs


def main():
    z = np.load(os.path.join(INTERIM, "c2_preds_main.npz"))
    A = np.load(os.path.join(INTERIM, "c2_arrays.npz"))
    stations_all = A["stations"]
    Ye = A["Ye"]
    how = A["how"]
    ex = A["nonexist"]
    H = z["test_H"]
    sub = z["test_sub"]
    S = len(sub)
    sids = list(stations_all[sub])
    lam_out = z["test_mu_nb"].reshape(len(H), S)
    n_hours = len(H)
    month = pd.DatetimeIndex(pd.to_datetime(np.arange(len(how)), unit="h", origin=pd.Timestamp("2021-01-01"))).month.values
    summer_mask = np.isin(month, SUMMER) & (~ex)
    all_mask = ~ex
    train_hours = np.arange(168, len(how))
    train_hours = train_hours[train_hours < int((pd.Timestamp("2025-01-01") - pd.Timestamp("2021-01-01")) / pd.Timedelta("1h"))]

    lam_in_summer = return_rate(Ye, how, train_hours, sub, summer_mask)[how[H]]
    lam_in_all = return_rate(Ye, how, train_hours, sub, all_mask)[how[H]]

    cap_cw = capacity_from_crosswalk(sids)
    cap_map = capacity_from_station_map(sids)
    _mp = pd.read_csv(os.path.join(RESULTS, "station_map_300.csv"), dtype=str)
    hand = dict(zip(_mp.legacy_station_id, _mp.needs_hand_check))

    cmp_rows = []
    for s, a, b in zip(sids, [cap_cw[s] for s in sids], [cap_map[s] for s in sids]):
        cmp_rows.append(dict(legacy_station_id=s, capacity_crosswalk_code=a, capacity_station_map=b,
                             agree=(a == b) or (np.isnan(a) and np.isnan(b))))
    cmp = pd.DataFrame(cmp_rows)
    cmp.to_csv(os.path.join(RESULTS, "c4_capacity_source_check.csv"), index=False)
    n_disagree = int((~cmp.agree).sum())

    variants = [
        ("PRIMARY: July-Sept arrival, crosswalk capacity", lam_in_summer, cap_cw),
        ("SENS: all-months arrival, crosswalk capacity", lam_in_all, cap_cw),
        ("SENS: July-Sept arrival, station-map capacity", lam_in_summer, cap_map),
    ]
    summaries, results = [], {}
    for name, lam_in, cap in variants:
        summ, pairs = run_variant(name, H, sub, lam_out, lam_in, cap, sids)
        summaries.append(summ)
        results[name] = (pairs, lam_in)
    pd.DataFrame(summaries).to_csv(os.path.join(RESULTS, "c4_variant_comparison.csv"), index=False)

    # PRIMARY outputs
    pairs, lam_in = results[variants[0][0]]
    day_of_hour = (pd.DatetimeIndex(pd.to_datetime(H, unit="h", origin=pd.Timestamp("2021-01-01"))).normalize()
                   - pd.Timestamp("2025-07-01")).days.values
    rows = []
    for j, Cj, p0, pC in pairs:
        rows.append(dict(station=sids[j], capacity=Cj, mean_lambda_out=float(lam_out[:, j].mean()),
                         mean_lambda_in=float(lam_in[:, j].mean()), mean_p_empty=float(p0.mean()),
                         mean_p_full=float(pC.mean()), mean_p_empty_or_full=float((p0 + pC).mean()),
                         max_p_empty_or_full=float((p0 + pC).max()),
                         hours_p_empty_or_full_gt_0_5=int(((p0 + pC) > 0.5).sum()),
                         needs_hand_check_flag=hand.get(sids[j], "")))
    summ_df = pd.DataFrame(rows).sort_values("mean_p_empty_or_full", ascending=False)
    summ_df.to_csv(os.path.join(RESULTS, "c4_station_summary_test.csv"), index=False)

    cand = []
    for j, Cj, p0, pC in pairs:
        for i in range(n_hours):
            cand.append((p0[i] + pC[i], sids[j], int(H[i]), Cj, lam_out[i, j], lam_in[i, j], p0[i], pC[i]))
    cand.sort(key=lambda r: -r[0])
    top = pd.DataFrame(cand[:50], columns=["p_empty_or_full", "station", "hour_index", "capacity",
                                             "lambda_out_per_hour", "lambda_in_per_hour", "p_empty", "p_full"])
    top["hour_wall_clock"] = [str(pd.Timestamp("2021-01-01") + pd.Timedelta(hours=int(h))) for h in top.hour_index]
    top["hour_of_day"] = [int(pd.Timestamp(w).hour) for w in top.hour_wall_clock]
    top.drop(columns=["hour_index"]).to_csv(os.path.join(RESULTS, "c4_top50_station_hours.csv"), index=False)
    top50_info = dict(
        top50_lambda_in_below_0_05=int((top.lambda_in_per_hour < 0.05).sum()),
        top50_lambda_in_median=float(top.lambda_in_per_hour.median()),
        top50_hour_of_day_0_to_2=int(top.hour_of_day.isin([0, 1, 2]).sum()),
        top50_distinct_stations=int(top.station.nunique()),
    )

    flags = np.zeros(int(day_of_hour.max()) + 1, dtype=int)
    for j, Cj, p0, pC in pairs:
        np.add.at(flags, day_of_hour, ((p0 + pC) > 0.5).astype(int))
    daily = pd.DataFrame({"date": pd.date_range("2025-07-01", periods=len(flags), freq="D").strftime("%Y-%m-%d"),
                          "station_hours_gt_0_5": flags})
    daily.to_csv(os.path.join(RESULTS, "c4_daily_flags_test.csv"), index=False)

    sens = []
    for factor in (1.0, 1.1, 1.2):
        mean_pe, n_flag = [], 0
        for j, Cj, _, _ in pairs:
            Cnew = int(round(Cj * factor))
            p0, pC = steady_state_probs(lam_out[:, j], lam_in[:, j], Cnew)
            mean_pe.append((p0 + pC).mean())
            n_flag += int(((p0 + pC) > 0.5).sum())
        sens.append(dict(capacity_factor=factor, mean_p_empty_or_full=float(np.mean(mean_pe)),
                         station_hours_gt_0_5_total=n_flag))
    pd.DataFrame(sens).to_csv(os.path.join(RESULTS, "c4_sensitivity_capacity.csv"), index=False)

    # simulation check (code test only): Gillespie simulation of the same chain
    rng = np.random.default_rng(7)
    chk = []
    for lo, li, C in [(3.0, 2.5, 10), (5.0, 5.0, 8), (1.0, 4.0, 6), (6.0, 2.0, 12)]:
        p0, pC = steady_state_probs(np.array([lo]), np.array([li]), C)
        k, t_total, t_empty, t_full = 0, 0.0, 0.0, 0.0
        T_end = 20000.0
        while t_total < T_end:
            birth = li if k < C else 0.0
            death = lo if k > 0 else 0.0
            rate = birth + death
            dt = rng.exponential(1.0 / rate)
            if k == 0:
                t_empty += dt
            if k == C:
                t_full += dt
            t_total += dt
            k += 1 if rng.random() < birth / rate else -1
        chk.append(dict(lambda_out=lo, lambda_in=li, capacity=C, closed_form_p_empty=float(p0[0]),
                        simulated_p_empty=t_empty / t_total, closed_form_p_full=float(pC[0]),
                        simulated_p_full=t_full / t_total))
    pd.DataFrame(chk).to_csv(os.path.join(RESULTS, "c4_simulation_check.csv"), index=False)

    meta = dict(
        stations_in_analysis=int(S), test_hours=int(n_hours), test_days=int(len(flags)),
        primary_capacity_source="crosswalk 2025 trip-file ID matched to GBFS short_name (2026-10-29 snapshot)",
        primary_arrival_source="July-Sept training-period mean of ride ends by station and hour of week (2021-2024)",
        capacity_source_disagreements_between_methods=n_disagree,
        primary_top50=top50_info,
        pass_rule_status="NOT RUN: needs Phase B observed inventory (DESIGN.md 5.7 queueing rule)",
    )
    with open(os.path.join(RESULTS, "c4_run_info.json"), "w") as f:
        json.dump(meta, f, indent=2)
    print(json.dumps(meta, indent=2))
    print(pd.DataFrame(summaries).T.to_string())
    print(pd.DataFrame(sens).to_string(index=False))
    print(pd.DataFrame(chk).to_string(index=False))


if __name__ == "__main__":
    main()
