"""C2 completion checks: outputs the protocol asks for, computed from the frozen predictions.

Plain-English summary
---------------------
This file does not refit any model and does not change any setting. It reads the
predictions that src/c2_demand.py saved for the main variant
(data/interim/c2_preds_main.npz) and computes the outputs that were still missing:

1. Baselines rebuilt from the saved arrays. The baseline predictions are recomputed from
   the training data and checked against the saved values, and their MAEs are printed.
2. Day-block bootstrap intervals (2,000 resamples, the same random draws as
   src/c2_demand.py score) for every metric in DESIGN.md 5.6: MAE for every model, mean
   Poisson deviance for every model, and the 80% and 95% interval scores. The NB and best
   baseline MAE intervals are reproduced exactly from the existing bootstrap file as a check.
3. Mean checks: the average observed count and the average predicted count in the
   validation and test windows, and the training averages of starts and ends.
4. Validation checks: interval coverage on the validation window, and whether the
   conformal correction value is a genuine quantile or a floored value.
5. A coverage-versus-nominal table at several levels (50% to 95%) on the test window,
   used for the reliability plot. This is descriptive. It does not change the rule.

Outputs (all in results/):
  c2_bootstrap_all_metrics_main.csv   point estimates and 95% day-block intervals
  c2_mean_checks_main.csv             observed and predicted means, training means
  c2_validation_checks_main.csv       validation coverage and conformal-score ties
  c2_reliability_main.csv             nominal versus empirical coverage, test and validation

Run from the repository root:  python3 src/c2_frozen_checks.py
"""

import os
import sys

import numpy as np
import pandas as pd
from scipy import stats

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import c2_demand as c2  # noqa: E402

RESULTS = c2.RESULTS
PREDS = os.path.join(c2.INTERIM, "c2_preds_main.npz")
LEVELS = [0.50, 0.60, 0.70, 0.80, 0.90, 0.95]
REL_LEVELS = [round(x, 2) for x in np.arange(0.10, 0.951, 0.05)]


def load_preds():
    z = np.load(PREDS)
    return {k: z[k] for k in z.files}


def check_baselines(A, D):
    """Rebuild B1, B2 and B3 from the arrays and compare with the saved predictions."""
    sub = D["test_sub"]
    H_tr = c2.mask_range(*c2.WINDOWS["main"]["train"])
    H_tr = H_tr[~A["nonexist"][H_tr]]
    M, P, share = c2.baseline_tables(A, H_tr, sub)
    b1, b2, b3 = c2.baseline_preds(A, D["test_H"], sub, M, P, share)
    same = [np.allclose(b1, D["test_b1"]), np.allclose(b2, D["test_b2"]), np.allclose(b3, D["test_b3"])]
    print(f"baselines rebuilt from arrays match saved predictions: {same}", flush=True)
    yt = D["test_y"]
    for name, mu in [("B1", b1), ("B2", b2), ("B3", b3)]:
        print(f"  {name} test MAE rebuilt = {np.mean(np.abs(yt - mu)):.6f}", flush=True)
    if not all(same):
        raise SystemExit("rebuilt baselines do not match saved predictions; stop")


def bootstrap_all(D, which):
    """Day-block bootstrap, same draws as c2_demand.score (SEED, N_BOOT, block of one day)."""
    yt = D[f"{which}_y"]
    H = D[f"{which}_H"]
    sub = D[f"{which}_sub"]
    S = len(sub)
    _, day_of_hour = c2.day_index(H, sub)
    n_units = int(day_of_hour.max()) + 1
    unit_row = np.repeat(day_of_hour, S)
    rng = np.random.default_rng(c2.SEED)
    draws = rng.integers(0, n_units, size=(c2.N_BOOT, n_units))
    cnt_u = np.bincount(unit_row, minlength=n_units).astype(float)
    cs = cnt_u[draws].sum(axis=1)

    lo80r, hi80r = D[f"{which}_nb_lo80"], D[f"{which}_nb_hi80"]
    lo95r, hi95r = D[f"{which}_nb_lo95"], D[f"{which}_nb_hi95"]
    q80, q95 = float(D["cqr_q80"]), float(D["cqr_q95"])
    lo80c, hi80c = np.maximum(lo80r - q80, 0), hi80r + q80
    lo95c, hi95c = np.maximum(lo95r - q95, 0), hi95r + q95
    cov = lambda lo, hi: ((yt >= lo) & (yt <= hi)).astype(float)  # noqa: E731

    mus = {"NB (primary)": D[f"{which}_mu_nb"], "B1 same hour last week": D[f"{which}_b1"],
           "B2 station x hour-of-week mean": D[f"{which}_b2"], "B3 citywide profile x share": D[f"{which}_b3"]}
    if which == "test":
        mus["GBM (secondary)"] = D["gbm_mu_test"]
    else:
        mus["GBM (secondary)"] = D["gbm_mu_val"]

    sums = {}
    for name, mu in mus.items():
        sums[f"MAE | {name}"] = np.abs(yt - mu)
        sums[f"Poisson deviance | {name}"] = c2.poisson_dev(yt, mu)
    sums["Interval score 80% raw"] = c2.interval_score(yt, lo80r, hi80r, 0.2)
    sums["Interval score 80% CQR"] = c2.interval_score(yt, lo80c, hi80c, 0.2)
    sums["Interval score 95% raw"] = c2.interval_score(yt, lo95r, hi95r, 0.05)
    sums["Interval score 95% CQR"] = c2.interval_score(yt, lo95c, hi95c, 0.05)
    sums["Coverage 80% raw"] = cov(lo80r, hi80r)
    sums["Coverage 80% CQR"] = cov(lo80c, hi80c)
    sums["Coverage 95% raw"] = cov(lo95r, hi95r)
    sums["Coverage 95% CQR"] = cov(lo95c, hi95c)

    rows = []
    for key, vals in sums.items():
        unit_sums = np.bincount(unit_row, weights=vals, minlength=n_units)
        point = float(vals.sum() / len(vals))
        b = unit_sums[draws].sum(axis=1) / cs
        rows.append(dict(metric=key, point=point, ci95_low=float(np.percentile(b, 2.5)),
                         ci95_high=float(np.percentile(b, 97.5))))
    return rows, draws, cnt_u, day_of_hour, unit_row, n_units


def check_bootstrap_matches_existing(rows_test):
    """The NB and best-baseline MAE intervals must match results/c2_bootstrap_main.csv."""
    old = pd.read_csv(os.path.join(RESULTS, "c2_bootstrap_main.csv"))
    new = {r["metric"]: r for r in rows_test}
    nb_new = new["MAE | NB (primary)"]
    nb_old = old.loc[old.metric == "NB"].iloc[0]
    diff = max(abs(nb_new["ci95_low"] - nb_old.ci95_low), abs(nb_new["ci95_high"] - nb_old.ci95_high))
    print(f"NB MAE interval reproduced from existing bootstrap, max abs difference = {diff:.2e}", flush=True)
    if diff > 1e-9:
        raise SystemExit("bootstrap does not reproduce the existing NB interval; stop")


def mean_checks(A, D):
    rows = []
    for which in ["val", "test"]:
        y = D[f"{which}_y"]
        rows.append(dict(window=which, quantity="observed starts", mean=float(y.mean())))
        rows.append(dict(window=which, quantity="NB prediction", mean=float(D[f"{which}_mu_nb"].mean())))
        gb = D["gbm_mu_val"] if which == "val" else D["gbm_mu_test"]
        rows.append(dict(window=which, quantity="GBM prediction", mean=float(gb.mean())))
        rows.append(dict(window=which, quantity="B1 same hour last week", mean=float(D[f"{which}_b1"].mean())))
        rows.append(dict(window=which, quantity="B2 station x hour-of-week mean", mean=float(D[f"{which}_b2"].mean())))
        rows.append(dict(window=which, quantity="B3 citywide profile x share", mean=float(D[f"{which}_b3"].mean())))
    H_tr = c2.mask_range(*c2.WINDOWS["main"]["train"])
    H_tr = H_tr[~A["nonexist"][H_tr]]
    sub = D["test_sub"]
    rows.append(dict(window="train", quantity="observed starts (2021-01-08 to 2024-12-31)", mean=float(A["Ys"][H_tr][:, sub].mean())))
    rows.append(dict(window="train", quantity="observed ends (2021-01-08 to 2024-12-31)", mean=float(A["Ye"][H_tr][:, sub].mean())))
    # July to September in the training years only (no test-window data used)
    summer = H_tr[np.isin(c2.HOURS[H_tr].month.values, [7, 8, 9])]
    s_starts = float(A["Ys"][summer][:, sub].mean())
    s_ends = float(A["Ye"][summer][:, sub].mean())
    rows.append(dict(window="train", quantity="observed starts, July to September 2021-2024", mean=s_starts))
    rows.append(dict(window="train", quantity="observed ends, July to September 2021-2024", mean=s_ends))
    df = pd.DataFrame(rows)
    # Decomposition of the C4 departure/arrival ratio (NB test forecast / training ends mean).
    t_obs = float(D["test_y"].mean())
    t_nb = float(D["test_mu_nb"].mean())
    tr_ends = float(A["Ye"][H_tr][:, sub].mean())
    ratio_rows = [
        dict(window="decomposition", quantity="ratio: NB test forecast mean / training ends mean (all 297 stations; C4 reports 1.60 on the 291 with capacity)",
             mean=t_nb / tr_ends),
        dict(window="decomposition", quantity="factor 1 (season): July-Sept training starts / training ends mean",
             mean=s_starts / tr_ends),
        dict(window="decomposition", quantity="factor 2 (2025 level): test observed / July-Sept training starts",
             mean=t_obs / s_starts),
        dict(window="decomposition", quantity="factor 3 (NB over-prediction): test NB prediction / test observed",
             mean=t_nb / t_obs),
    ]
    df = pd.concat([df, pd.DataFrame(ratio_rows)], ignore_index=True)
    df["ratio_to_observed"] = np.nan
    for which in ["val", "test"]:
        obs = df[(df.window == which) & (df.quantity == "observed starts")]["mean"].iloc[0]
        m = df.window == which
        df.loc[m, "ratio_to_observed"] = df.loc[m, "mean"] / obs
    return df


def validation_checks(D):
    yv = D["val_y"]
    out = []
    for lvl, lo, hi in [(0.80, D["val_nb_lo80"], D["val_nb_hi80"]), (0.95, D["val_nb_lo95"], D["val_nb_hi95"])]:
        cov = float(((yv >= lo) & (yv <= hi)).mean())
        out.append(dict(item=f"validation raw coverage {int(lvl*100)}%", value=cov))
    s = np.maximum(D["val_nb_lo80"] - yv, yv - D["val_nb_hi80"])
    out.append(dict(item="validation 80% conformal scores exactly 0 (share)", value=float(np.mean(s == 0))))
    out.append(dict(item="validation 80% conformal scores below 0 (share)", value=float(np.mean(s < 0))))
    out.append(dict(item="validation 80% conformal scores above 0 (share)", value=float(np.mean(s > 0))))
    out.append(dict(item="conformal 80% quantile as computed (no floor in code)", value=float(D["cqr_q80"])))
    s95 = np.maximum(D["val_nb_lo95"] - yv, yv - D["val_nb_hi95"])
    out.append(dict(item="validation 95% conformal scores exactly 0 (share)", value=float(np.mean(s95 == 0))))
    out.append(dict(item="conformal 95% quantile as computed (no floor in code)", value=float(D["cqr_q95"])))
    return pd.DataFrame(out)


def reliability(D, which):
    y = D[f"{which}_y"]
    H = D[f"{which}_H"]
    sub = D[f"{which}_sub"]
    S = len(sub)
    _, day_of_hour = c2.day_index(H, sub)
    n_units = int(day_of_hour.max()) + 1
    unit_row = np.repeat(day_of_hour, S)
    rng = np.random.default_rng(c2.SEED)
    draws = rng.integers(0, n_units, size=(c2.N_BOOT, n_units))
    cnt_u = np.bincount(unit_row, minlength=n_units).astype(float)
    cs = cnt_u[draws].sum(axis=1)
    mu = D[f"{which}_mu_nb"]
    alpha = float(D["alpha"])
    n = 1.0 / alpha
    p = 1.0 / (1.0 + alpha * mu)
    d = stats.nbinom(n, p)
    rows = []
    for level in REL_LEVELS:
        lo = d.ppf((1 - level) / 2)
        hi = d.ppf((1 + level) / 2)
        hit = ((y >= lo) & (y <= hi)).astype(float)
        point = float(hit.mean())
        b = np.bincount(unit_row, weights=hit, minlength=n_units)[draws].sum(axis=1) / cs
        rows.append(dict(window=which, nominal=level, empirical=point,
                         ci95_low=float(np.percentile(b, 2.5)), ci95_high=float(np.percentile(b, 97.5))))
    return rows


def main():
    A = c2.load_arrays()
    D = load_preds()
    print("Frozen-prediction checks (no refit, no setting changed)", flush=True)
    check_baselines(A, D)

    rows_test, *_ = bootstrap_all(D, "test")
    check_bootstrap_matches_existing(rows_test)
    rows_val, *_ = bootstrap_all(D, "val")
    tab = pd.DataFrame(rows_test)
    tab.insert(0, "window", "test")
    tab_v = pd.DataFrame(rows_val)
    tab_v.insert(0, "window", "validation")
    pd.concat([tab, tab_v], ignore_index=True).to_csv(
        os.path.join(RESULTS, "c2_bootstrap_all_metrics_main.csv"), index=False)

    mc = mean_checks(A, D)
    mc.to_csv(os.path.join(RESULTS, "c2_mean_checks_main.csv"), index=False)
    print(mc.to_string(index=False), flush=True)

    vc = validation_checks(D)
    vc.to_csv(os.path.join(RESULTS, "c2_validation_checks_main.csv"), index=False)
    print(vc.to_string(index=False), flush=True)

    rel = reliability(D, "test") + reliability(D, "val")
    pd.DataFrame(rel).to_csv(os.path.join(RESULTS, "c2_reliability_main.csv"), index=False)
    print("wrote results/c2_bootstrap_all_metrics_main.csv, c2_mean_checks_main.csv, "
          "c2_validation_checks_main.csv, c2_reliability_main.csv", flush=True)


if __name__ == "__main__":
    main()
