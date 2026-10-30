"""C4 (Phase A, steady-state version only): where could a station run out of bikes or docks?

Plain-English summary
---------------------
Each station is modelled with a fixed dock count, C (taken from the live feed), and the
number of bikes at the station can be any whole number from 0 to C. Bikes leave at rate lambda_out (rides that start there) and come
back at rate lambda_in (rides that end there). If both rates are held constant for an hour,
the chance of each number of bikes at the station settles to a fixed pattern. Its ratio
between neighbouring numbers is rho = lambda_in / lambda_out. The chance of being empty is
the chance of 0 bikes; the chance of being full is the chance of C bikes.

Inputs (all real, all from earlier steps)
  lambda_out: NB/Poisson demand forecast from src/c2_demand.py (main variant), test window.
  lambda_in:  training-period average of ride ENDS at the same station and hour of week
              (the baseline return rate). A fitted return model is NOT used here; this is a
              recorded deviation (DESIGN.md section 12).
  C:          station dock count from data for the 2026-10-29 GBFS snapshot
              (results/station_map_300.csv). It is not the 2025 count. Stations with no
              capacity are listed and excluded.

Phase A limit: the trip files record movement, not the number of bikes present. So the
result here is a model-based probability for ranking, not a check against observed
empty or full events. The DESIGN.md rule (Spearman with observed frequency above 0.3, and
a predicted to observed ratio between 0.5 and 2.0) needs the Phase B inventory data and is
reported as NOT RUN.

Also included, labelled "simulation check": a Gillespie simulation of the same birth-death
chain for a few station-hours, to confirm that the closed-form code is right. Its outputs
are a code check only and are not results.

Outputs (results/)
  c4_station_summary_test.csv   one row per station: mean predicted P(empty), P(full), P(empty or full)
  c4_top50_station_hours.csv    the 50 station-hours with the highest predicted P(empty or full)
  c4_daily_flags_test.csv       per test day: count of station-hours with P(empty or full) > 0.5
  c4_sensitivity_capacity.csv   the same counts if capacity is raised 10% or 20% (a model-based counterfactual)
  c4_simulation_check.csv       simulation check (code test only)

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
EPS = 0.01  # floor on hourly rates (a station with no rides in an hour gets this rate)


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


def main():
    z = np.load(os.path.join(INTERIM, "c2_preds_main.npz"))
    A = np.load(os.path.join(INTERIM, "c2_arrays.npz"))
    stations_all = A["stations"]
    Ys, Ye = A["Ys"], A["Ye"]
    how = A["how"]
    H = z["test_H"]
    sub = z["test_sub"]
    S = len(sub)
    lam_out_all = z["test_mu_nb"].reshape(len(H), S)

    # lambda_in: training average of ends by hour of week and station (baseline return rate)
    train_hours = np.arange(168, len(A["how"]))
    train_hours = train_hours[train_hours < int((pd.Timestamp("2025-01-01") - pd.Timestamp("2021-01-01")) / pd.Timedelta("1h"))]
    Ye_sub = Ye[:, sub].astype(float)
    sums = np.zeros((168, S))
    cnt = np.zeros(168)
    np.add.at(sums, how[train_hours], Ye_sub[train_hours])
    np.add.at(cnt, how[train_hours], 1)
    M_end = sums / np.maximum(cnt, 1)[:, None]
    lam_in_all = M_end[how[H]]

    # capacity from the station map (2026-10-29 GBFS snapshot)
    mp = pd.read_csv(os.path.join(RESULTS, "station_map_300.csv"), dtype=str)
    cap_map = dict(zip(mp.legacy_station_id, mp.gbfs_capacity))
    hand = dict(zip(mp.legacy_station_id, mp.needs_hand_check))
    sids = stations_all[sub]
    cap = np.array([float(cap_map[s]) if (s in cap_map and cap_map[s] == cap_map[s] and cap_map[s] not in ("", "nan")) else np.nan for s in sids])
    has_cap = ~np.isnan(cap)
    excluded = [(s, "no capacity in station map") for s, ok in zip(sids, has_cap) if not ok]
    print(f"stations={S} with capacity={int(has_cap.sum())} excluded={len(excluded)}")

    use = np.where(has_cap)[0]
    n_hours = len(H)
    day_of_hour = (pd.DatetimeIndex(pd.to_datetime(H, unit="h", origin=pd.Timestamp("2021-01-01"))).normalize()
                   - pd.Timestamp("2025-07-01")).days.values
    pairs = []
    for j in use:
        Cj = int(cap[j])
        p0, pC = steady_state_probs(lam_out_all[:, j], lam_in_all[:, j], Cj)
        pairs.append((j, Cj, p0, pC))

    rows = []
    for j, Cj, p0, pC in pairs:
        rows.append(dict(station=sids[j], capacity=Cj, mean_lambda_out=float(lam_out_all[:, j].mean()),
                         mean_lambda_in=float(lam_in_all[:, j].mean()), mean_p_empty=float(p0.mean()),
                         mean_p_full=float(pC.mean()), mean_p_empty_or_full=float((p0 + pC).mean()),
                         max_p_empty_or_full=float((p0 + pC).max()),
                         hours_p_empty_or_full_gt_0_5=int(((p0 + pC) > 0.5).sum()),
                         needs_hand_check_flag=hand.get(sids[j], "")))
    summ = pd.DataFrame(rows).sort_values("mean_p_empty_or_full", ascending=False)
    summ.to_csv(os.path.join(RESULTS, "c4_station_summary_test.csv"), index=False)

    # top 50 station-hours
    cand = []
    for j, Cj, p0, pC in pairs:
        for i in range(n_hours):
            cand.append((p0[i] + pC[i], sids[j], int(H[i]), Cj, lam_out_all[i, j], lam_in_all[i, j], p0[i], pC[i]))
    cand.sort(key=lambda r: -r[0])
    top = pd.DataFrame(cand[:50], columns=["p_empty_or_full", "station", "hour_index", "capacity",
                                             "lambda_out_per_hour", "lambda_in_per_hour", "p_empty", "p_full"])
    top["hour_wall_clock"] = [str(pd.Timestamp("2021-01-01") + pd.Timedelta(hours=int(h))) for h in top.hour_index]
    top.drop(columns=["hour_index"]).to_csv(os.path.join(RESULTS, "c4_top50_station_hours.csv"), index=False)

    # daily flags: station-hours with P(empty or full) > 0.5
    flags = np.zeros(int(day_of_hour.max()) + 1, dtype=int)
    for j, Cj, p0, pC in pairs:
        pe = p0 + pC
        np.add.at(flags, day_of_hour, (pe > 0.5).astype(int))
    daily = pd.DataFrame({"date": pd.date_range("2025-07-01", periods=len(flags), freq="D").strftime("%Y-%m-%d"),
                          "station_hours_gt_0_5": flags})
    daily.to_csv(os.path.join(RESULTS, "c4_daily_flags_test.csv"), index=False)

    # capacity sensitivity (model-based counterfactual, labelled)
    sens = []
    for factor in (1.0, 1.1, 1.2):
        mean_pe = []
        n_flag = 0
        for j, Cj, _, _ in pairs:
            Cnew = int(round(Cj * factor))
            p0, pC = steady_state_probs(lam_out_all[:, j], lam_in_all[:, j], Cnew)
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
        # simulate jump chain for a long time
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
        stations_in_analysis=int(S), stations_with_capacity=int(has_cap.sum()),
        stations_excluded=[e[0] for e in excluded],
        test_hours=int(n_hours), test_days=int(len(flags)),
        lambda_in_source="training-period mean of ride ends by station and hour of week (baseline)",
        pass_rule_status="NOT RUN: needs Phase B observed inventory (DESIGN.md 5.7 queueing rule)",
    )
    with open(os.path.join(RESULTS, "c4_run_info.json"), "w") as f:
        json.dump(meta, f, indent=2)
    print(json.dumps(meta, indent=2))
    print(summ.head(10).to_string(index=False))
    print(pd.DataFrame(sens).to_string(index=False))
    print(pd.DataFrame(chk).to_string(index=False))


if __name__ == "__main__":
    main()
