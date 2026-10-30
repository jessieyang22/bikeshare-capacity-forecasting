"""C2: probabilistic demand forecasting, Phase A (DESIGN.md sections 5.2, 5.4, 5.5, 5.6, 5.7, 6-C2).

Plain-English summary
---------------------
Question: how many bike rides start at each station in each clock hour, and can we say how
uncertain that number is?

Steps in this file:
1. Build the station-by-hour grid (297 stations, every clock hour from 2021-01-01 to
   2025-09-30). Hours with no rides are zeros. The grid comes from data/interim, built by
   src/c1_pipeline.py.
2. Build the inputs (features) for each station-hour: which station, hour of week,
   month, federal holiday, temperature, precipitation, wind, and the number of rides that
   started at the same station one week earlier (the "lag").
3. Fit the primary model: a Poisson rate model (log link, sparse one-hot design) for the
   average number of starts. The spread around that average uses a negative binomial
   distribution. Its size parameter (alpha) is estimated from training residuals by the
   method of moments.
4. Fit the secondary model: gradient-boosted trees with a Poisson loss (scikit-learn
   HistGradientBoostingRegressor, used in place of LightGBM, which is not installed).
5. Three baselines: (i) same hour last week, (ii) the station's average for the same hour
   of week in training, (iii) the citywide hour-of-week average split by station share.
6. Validation (2025-01-01 to 2025-06-30): choose the number of boosting rounds for the
   secondary model, and compute a conformal correction (CQR) for the negative binomial
   intervals. Everything chosen on validation is written to results/c2_frozen_settings.json.
7. Test (2025-07-01 to 2025-09-30): this file does NOT score the test window. The `score`
   command does, and it must be run only after the settings are frozen and committed.

Modes
  python3 src/c2_demand.py build                    build the arrays and cache them
  python3 src/c2_demand.py fit --variant main       fit all models, validation metrics, freeze settings
  python3 src/c2_demand.py fit --variant R1|R2|R3|R4  refit under one robustness change
  python3 src/c2_demand.py score --variant main     test metrics, interval coverage, bootstrap (run once)
  python3 src/c2_demand.py score --variant R1|R2|R3|R4|R7|R8

Variants (DESIGN.md section 6-C5):
  main  training 2021-01-08 to 2024-12-31 (the first 7 days are used only as lags)
  R1    training starts 2022-01-01
  R2    no weather features
  R3    placebo weather: weather values taken from 7 days earlier
  R4    only the 148 lowest-volume stations of the 297 (half, rounded down; volume from training years only)
  R7    same as main, bootstrap over 7-day blocks instead of single days (score only)
  R8    same as main, scored on the stations that were not matched by coordinates (score only)

Labels: every number from this file is from real Divvy trip counts and real Open-Meteo
weather. No simulated data is used here.
"""

import argparse
import json
import math
import os
import sys

import numpy as np
import pandas as pd
from scipy import sparse, stats
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import PoissonRegressor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
INTERIM = os.path.join(ROOT, "data", "interim")
RESULTS = os.path.join(ROOT, "results")
WEATHER = os.path.join(ROOT, "data", "raw", "weather", "open_meteo_chicago_hourly_2021-01-01_2026-09-30.json")
HOLIDAYS = os.path.join(INTERIM, "holidays_daily.csv")
COUNTS = os.path.join(INTERIM, "hourly_counts_300.csv.gz")
CROSSWALK = os.path.join(RESULTS, "c1_crosswalk_300.csv")
TZ = "America/Chicago"

T0 = pd.Timestamp("2021-01-01 00:00")
T1 = pd.Timestamp("2025-09-30 23:00")
HOURS = pd.date_range(T0, T1, freq="h")  # wall-clock hours, naive
LAG = 168

WINDOWS = {
    "main": dict(train=("2021-01-08 00:00", "2024-12-31 23:00")),
    "R1": dict(train=("2022-01-01 00:00", "2024-12-31 23:00")),
    "R2": dict(train=("2021-01-08 00:00", "2024-12-31 23:00")),
    "R3": dict(train=("2021-01-08 00:00", "2024-12-31 23:00")),
    "R4": dict(train=("2021-01-08 00:00", "2024-12-31 23:00")),
}
VAL = ("2025-01-01 00:00", "2025-06-30 23:00")
TEST = ("2025-07-01 00:00", "2025-09-30 23:00")
N_BOOT = 2000
SEED = 20261030


def hour_index(ts):
    return int((pd.Timestamp(ts) - T0) / pd.Timedelta("1h"))


def mask_range(lo, hi):
    return np.arange(hour_index(lo), hour_index(hi) + 1)


# ----------------------------------------------------------------------------- build

def build():
    """Cache the grid, the hour-level inputs and the station list in data/interim."""
    os.makedirs(INTERIM, exist_ok=True)
    cw = pd.read_csv(CROSSWALK, dtype=str)
    stations = cw.loc[cw.method != "unmatched", "legacy_id"].tolist()
    method = dict(zip(cw.legacy_id, cw.method))
    st_pos = {lid: i for i, lid in enumerate(stations)}
    S = len(stations)
    T = len(HOURS)

    cnt = pd.read_csv(COUNTS, parse_dates=["hour"], dtype={"legacy_id": str})
    cnt = cnt[cnt.legacy_id.isin(st_pos) & (cnt.hour >= T0) & (cnt.hour <= T1)]
    ti = ((cnt.hour - T0) / pd.Timedelta("1h")).astype(int).values
    si = cnt.legacy_id.map(st_pos).values
    Ys = np.zeros((T, S), dtype=np.int32)
    Ye = np.zeros((T, S), dtype=np.int32)
    np.add.at(Ys, (ti, si), cnt.starts.values.astype(np.int32))
    np.add.at(Ye, (ti, si), cnt.ends.values.astype(np.int32))

    # weather on Chicago wall-clock hours
    wj = json.load(open(WEATHER))["hourly"]
    w = pd.DataFrame({
        "utc": pd.to_datetime(wj["time"]),
        "temp": wj["temperature_2m"],
        "precip": wj["precipitation"],
        "wind": wj["wind_speed_10m"],
    })
    w["wall"] = w.utc.dt.tz_localize("UTC").dt.tz_convert(TZ).dt.tz_localize(None)
    w = w.groupby("wall")[["temp", "precip", "wind"]].mean()
    w = w.reindex(HOURS).interpolate(method="time", limit_direction="both")

    # holidays
    hd = pd.read_csv(HOLIDAYS, parse_dates=["date"])
    hol_days = set(hd.loc[hd.is_federal_holiday == 1, "date"].dt.normalize())
    hol = HOURS.normalize().isin(list(hol_days)).astype(np.int8)

    idx = pd.DatetimeIndex(HOURS)
    nonexist = idx.tz_localize(TZ, nonexistent="NaT", ambiguous="NaT").isna()
    nonexist = np.asarray(nonexist) & np.asarray(idx.tz_localize(TZ, nonexistent="NaT", ambiguous=np.ones(T, bool)).isna())
    ambig = np.asarray(idx.tz_localize(TZ, nonexistent="NaT", ambiguous="NaT").isna()) & ~nonexist

    np.savez_compressed(
        os.path.join(INTERIM, "c2_arrays.npz"),
        Ys=Ys, Ye=Ye, stations=np.array(stations),
        temp=w.temp.values, precip=w.precip.values, wind=w.wind.values,
        how=(HOURS.dayofweek * 24 + HOURS.hour).values.astype(np.int16),
        month=(HOURS.month - 1).values.astype(np.int16),
        hol=hol, nonexist=nonexist, ambig=ambig,
        match_method=np.array([method[s] for s in stations]),
    )
    print(f"build: stations={S} hours={T} nonexistent_hours={int(nonexist.sum())} "
          f"fall_back_ambiguous_hours={int(ambig.sum())} holiday_hours={int(hol.sum())}")


def load_arrays():
    z = np.load(os.path.join(INTERIM, "c2_arrays.npz"))
    return {k: z[k] for k in z.files}


# ----------------------------------------------------------------------------- features

def weather_views(A, variant):
    """Return hour-level weather arrays, shifted for the placebo variant."""
    temp, precip, wind = A["temp"], A["precip"], A["wind"]
    if variant == "R3":  # placebo: weather from 7 days earlier
        temp = np.roll(temp, LAG)
        precip = np.roll(precip, LAG)
        wind = np.roll(wind, LAG)
    return temp, precip, wind


def make_inputs(A, variant, sub, train_hours):
    """Standardize weather and lag using training hours only. Returns hour-level pieces."""
    S_all = A["Ys"].shape[1]
    temp, precip, wind = weather_views(A, variant)
    lagY = np.zeros_like(A["Ys"], dtype=np.float64)
    lagY[LAG:] = np.log1p(A["Ys"][:-LAG].astype(np.float64))
    tr = train_hours

    def z(x_tr_flat, x_all):
        m, s = float(np.mean(x_tr_flat)), float(np.std(x_tr_flat))
        s = s if s > 0 else 1.0
        return (x_all - m) / s

    tr_lag = lagY[tr][:, sub].ravel()
    lag_z = (lagY[:, sub] - np.mean(tr_lag)) / np.std(tr_lag)
    pieces = dict(
        temp=z(temp[tr], temp),
        temp2=z(temp[tr] ** 2, temp ** 2),
        precip=z(np.log1p(precip[tr]), np.log1p(precip)),
        wind=z(wind[tr], wind),
        lag_z=lag_z,
        lag_raw=lagY[:, sub],
        how=A["how"].astype(np.int64),
        month=A["month"].astype(np.int64),
        hol=A["hol"].astype(np.float64),
        temp_raw=temp,
        precip_raw=precip,
        wind_raw=wind,
    )
    return pieces


def sparse_design(H, sub, P, weather=True):
    """Sparse design: station one-hot, hour-of-week one-hot, month one-hot, holiday, numerics."""
    n, S = len(H), len(sub)
    i_idx = np.repeat(np.arange(n), S)
    j_idx = np.tile(np.arange(S), n)
    t = H[i_idx]
    n_rows = n * S
    base = S + 168 + 12 + 1
    rows = [np.arange(n_rows)] * 4
    cols = [j_idx, S + P["how"][t], S + 168 + P["month"][t], np.full(n_rows, S + 180, dtype=np.int64)]
    data = [np.ones(n_rows), np.ones(n_rows), np.ones(n_rows), P["hol"][t]]
    n_cols = base
    if weather:
        num = [P["temp"][t], P["temp"][t] ** 2, P["precip"][t], P["wind"][t]]
        # the four weather columns are standardized hour values
        for k, v in enumerate(num):
            rows.append(np.arange(n_rows))
            cols.append(np.full(n_rows, base + k, dtype=np.int64))
            data.append(v)
        n_cols = base + 4
    lag = P["lag_z"][H].ravel()
    rows.append(np.arange(n_rows))
    cols.append(np.full(n_rows, n_cols, dtype=np.int64))
    data.append(lag)
    n_cols += 1
    # keep the lag column last; `weather` flag decides whether weather columns are present
    X = sparse.csr_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
        shape=(n_rows, n_cols),
    )
    return X


def dense_gbm(H, sub, P, station_logmean):
    n, S = len(H), len(sub)
    i_idx = np.repeat(np.arange(n), S)
    j_idx = np.tile(np.arange(S), n)
    t = H[i_idx]
    cols = [
        station_logmean[j_idx],
        P["how"][t],
        P["month"][t],
        P["hol"][t],
        P["temp_raw"][t],
        P["precip_raw"][t],
        P["wind_raw"][t],
        P["lag_raw"][H].ravel(),
    ]
    return np.column_stack(cols).astype(np.float32)


def y_of(Y, H, sub):
    return Y[H][:, sub].ravel().astype(np.float64)


# ----------------------------------------------------------------------------- baselines

def baseline_tables(A, H_tr, sub):
    Ys = A["Ys"][:, sub].astype(np.float64)
    how = A["how"]
    sums = np.zeros((168, len(sub)))
    cnt = np.zeros(168)
    np.add.at(sums, how[H_tr], Ys[H_tr])
    np.add.at(cnt, how[H_tr], 1)
    M = sums / np.maximum(cnt, 1)[:, None]  # (168, S) average starts by hour of week
    tot = Ys[H_tr].sum(axis=1)
    P = np.zeros(168)
    np.add.at(P, how[H_tr], tot)
    P = P / np.maximum(cnt, 1)  # citywide average starts per hour of week
    share = Ys[H_tr].sum(axis=0) / max(Ys[H_tr].sum(), 1)
    return M, P, share


def baseline_preds(A, H, sub, M, P, share):
    Ys = A["Ys"][:, sub].astype(np.float64)
    how = A["how"]
    b1 = Ys[H - LAG].ravel()
    b2 = M[how[H]].ravel()
    b3 = (P[how[H]][:, None] * share[None, :]).ravel()
    return b1, b2, b3


# ----------------------------------------------------------------------------- metrics

def poisson_dev(y, mu):
    mu = np.maximum(mu, 0.01)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(y > 0, y * np.log(y / mu), 0.0)
    return 2 * (term - (y - mu))


def interval_score(y, lo, hi, alpha):
    return (hi - lo) + (2 / alpha) * np.maximum(lo - y, 0) + (2 / alpha) * np.maximum(y - hi, 0)


def nb_intervals(mu, alpha):
    n = 1.0 / alpha
    p = 1.0 / (1.0 + alpha * mu)
    d = stats.nbinom(n, p)
    return dict(
        lo80=d.ppf(0.10), hi80=d.ppf(0.90),
        lo95=d.ppf(0.025), hi95=d.ppf(0.975),
    )


def conformal_q(y, lo, hi, level):
    s = np.maximum(lo - y, y - hi)
    n = len(s)
    lvl = min(1.0, math.ceil((n + 1) * level) / n)
    return float(np.quantile(s, lvl))


# ----------------------------------------------------------------------------- fit

def fit(variant):
    A = load_arrays()
    cw = pd.read_csv(CROSSWALK, dtype=str)
    S_all = A["Ys"].shape[1]
    stations = A["stations"]

    train_lo, train_hi = WINDOWS[variant]["train"]
    H_tr_all = mask_range(train_lo, train_hi)
    H_tr_all = H_tr_all[~A["nonexist"][H_tr_all]]
    H_va = mask_range(*VAL)
    H_va = H_va[~A["nonexist"][H_va]]
    H_te = mask_range(*TEST)
    H_te = H_te[~A["nonexist"][H_te]]

    if variant == "R4":
        vol = A["Ys"][H_tr_all].sum(axis=0)
        order = np.argsort(vol)  # ascending
        sub = np.sort(order[: S_all // 2])  # bottom 148 of 297 by training volume (floor of 297 / 2)
    else:
        sub = np.arange(S_all)
    S = len(sub)
    print(f"variant={variant} stations used={S} train_hours={len(H_tr_all)}", flush=True)

    P = make_inputs(A, variant, sub, H_tr_all)
    weather = variant != "R2"

    # ---- primary model: Poisson mean (sparse) + negative binomial spread
    X_tr = sparse_design(H_tr_all, sub, P, weather=weather)
    y_tr = y_of(A["Ys"], H_tr_all, sub)
    pr = PoissonRegressor(alpha=1e-8, fit_intercept=False, max_iter=500, tol=1e-6)
    pr.fit(X_tr, y_tr)
    mu_tr = pr.predict(X_tr)
    ok = mu_tr > 0
    alpha = float(np.clip(np.mean(((y_tr - mu_tr) ** 2 - mu_tr)[ok] / mu_tr[ok] ** 2), 1e-4, 100))
    print(f"NB spread alpha (moments, train) = {alpha:.5f}", flush=True)
    del X_tr

    settings = dict(variant=variant, stations=int(S), train_window=[train_lo, train_hi],
                    nb_alpha_train_moments=alpha, nb_poisson_mean_model="PoissonRegressor(alpha=1e-8, sparse one-hot)",
                    weather_used=weather, interval_primary="cqr")

    out = {}
    split_H = {"val": H_va, "test": H_te}
    # baselines from training
    M, Pw, share = baseline_tables(A, H_tr_all, sub)

    # ---- secondary model: gradient boosting (Poisson), choose rounds on validation only
    gb_settings = {}
    if variant == "main":
        logmean = np.log1p(A["Ys"][H_tr_all][:, sub].astype(np.float64)).mean(axis=0)
        # GBM uses every 4th training hour (a fixed, stated subsample) to fit in memory;
        # the NB model uses all training hours.
        H_gb = H_tr_all[::4]
        y_gb = y_of(A["Ys"], H_gb, sub)
        Xg_tr = dense_gbm(H_gb, sub, P, logmean)
        Xg_va = dense_gbm(H_va, sub, P, logmean)
        best = None  # (deviance, rounds, fitted model)
        for it in (100, 300):
            gb_c = HistGradientBoostingRegressor(
                loss="poisson", learning_rate=0.1, max_iter=it, max_leaf_nodes=63,
                min_samples_leaf=200, l2_regularization=1.0, categorical_features=[1, 2], random_state=SEED,
            )
            gb_c.fit(Xg_tr, y_gb)
            mu_v = gb_c.predict(Xg_va)
            dev = float(np.mean(poisson_dev(y_of(A["Ys"], H_va, sub), mu_v)))
            print(f"GBM max_iter={it} validation mean Poisson deviance={dev:.4f}", flush=True)
            if best is None or dev < best[0]:
                best = (dev, it, gb_c)
        gb = best[2]
        settings["gbm_training_rows_subsample"] = "every 4th training hour (all stations)"
        gb_settings = dict(gbm_max_iter_chosen_on_validation=best[1], gbm_candidates=[100, 300],
                           gbm_val_deviance_of_chosen=best[0],
                           gbm_library="sklearn HistGradientBoostingRegressor(loss='poisson') in place of LightGBM")
        settings.update(gb_settings)
        Xg_te = dense_gbm(H_te, sub, P, logmean)
        out["gbm_mu_val"] = gb.predict(Xg_va)
        out["gbm_mu_test"] = gb.predict(Xg_te)
        del Xg_tr, Xg_va, Xg_te, y_gb

    for name, H in split_H.items():
        X = sparse_design(H, sub, P, weather=weather)
        mu = pr.predict(X)
        y = y_of(A["Ys"], H, sub)
        iv = nb_intervals(mu, alpha)
        out[f"{name}_y"] = y
        out[f"{name}_mu_nb"] = mu
        for k, v in iv.items():
            out[f"{name}_nb_{k}"] = v
        b1, b2, b3 = baseline_preds(A, H, sub, M, Pw, share)
        out[f"{name}_b1"], out[f"{name}_b2"], out[f"{name}_b3"] = b1, b2, b3
        out[f"{name}_H"] = H
        out[f"{name}_sub"] = sub
        del X

    # ---- conformal correction (CQR) on validation only
    yv = out["val_y"]
    q80 = conformal_q(yv, out["val_nb_lo80"], out["val_nb_hi80"], 0.80)
    q95 = conformal_q(yv, out["val_nb_lo95"], out["val_nb_hi95"], 0.95)
    settings.update(cqr_q80_on_validation=q80, cqr_q95_on_validation=q95)
    settings["validation_window"] = list(VAL)
    settings["test_window"] = list(TEST)
    settings["test_window_locked"] = True
    settings["rules"] = dict(
        demand_mae_margin="best baseline MAE minus model MAE must be >= 5% of best baseline MAE",
        demand_80_coverage="CQR 80% interval coverage on test must be between 0.75 and 0.85",
        bootstrap="2000 day-block resamples (weeks for R7)",
    )
    if variant == "main":
        with open(os.path.join(RESULTS, "c2_frozen_settings.json"), "w") as f:
            json.dump(settings, f, indent=2, default=float)
    else:
        with open(os.path.join(RESULTS, f"c2_settings_{variant}.json"), "w") as f:
            json.dump(settings, f, indent=2, default=float)

    # save predictions (interim, gitignored)
    np.savez_compressed(os.path.join(INTERIM, f"c2_preds_{variant}.npz"),
                        **{k: np.asarray(v) for k, v in out.items()},
                        cqr_q80=q80, cqr_q95=q95, alpha=alpha)
    # validation summary only (test is not printed here)
    rows = []
    for mname, mu in [("NB", out["val_mu_nb"]), ("B1 lag168", out["val_b1"]),
                      ("B2 station-hour-of-week mean", out["val_b2"]), ("B3 citywide profile x share", out["val_b3"])] \
            + ([("GBM", out["gbm_mu_val"])] if variant == "main" else []):
        yy = out["val_y"]
        rows.append(dict(model=mname, MAE=float(np.mean(np.abs(yy - mu))),
                         mean_poisson_deviance=float(np.mean(poisson_dev(yy, mu)))))
    pd.DataFrame(rows).to_csv(os.path.join(RESULTS, f"c2_validation_metrics_{variant}.csv"), index=False)
    print(f"fit done variant={variant} alpha={alpha:.5f} cqr_q80={q80:.3f} cqr_q95={q95:.3f}", flush=True)


# ----------------------------------------------------------------------------- score

def day_index(H, sub):
    """Per-row day index (0 = first day of the window) and week index."""
    S = len(sub)
    day_of_hour = (HOURS[H].normalize() - HOURS[H[0]].normalize()).days.values
    day_row = np.repeat(day_of_hour, S)
    return day_row, day_of_hour


def score(variant, subset=None):
    z = np.load(os.path.join(INTERIM, f"c2_preds_{'main' if variant in ('R5', 'R6', 'R7', 'R8') else variant}.npz"))
    D = {k: z[k] for k in z.files}
    A = load_arrays()
    sub = D["test_sub"]
    H = D["test_H"]
    yt = D["test_y"]
    S = len(sub)
    day_row, day_of_hour = day_index(H, sub)
    mask = np.ones(len(yt), bool)
    if variant == "R8":
        cw = pd.read_csv(CROSSWALK, dtype=str)
        stations = A["stations"][sub]
        keep = np.array([s not in set(cw.loc[cw.method == "nearest_within_150m", "legacy_id"]) for s in stations])
        mask = np.tile(keep, len(H))

    models = {
        "NB (primary)": D["test_mu_nb"],
        "GBM (secondary)": D.get("gbm_mu_test", None),
        "B1 same hour last week": D["test_b1"],
        "B2 station x hour-of-week mean": D["test_b2"],
        "B3 citywide profile x share": D["test_b3"],
    }
    models = {k: v for k, v in models.items() if v is not None}
    best_base_name = min([k for k in models if k.startswith("B")], key=lambda k: np.mean(np.abs(yt - models[k])[mask]))
    rows = []
    for name, mu in models.items():
        e = np.abs(yt - mu)[mask]
        rows.append(dict(model=name, MAE=float(e.mean()),
                         mean_poisson_deviance=float(poisson_dev(yt, mu)[mask].mean())))
    tab = pd.DataFrame(rows)
    tab.to_csv(os.path.join(RESULTS, f"c2_test_metrics_{variant}.csv"), index=False)

    # interval results (NB only)
    q80, q95 = float(D["cqr_q80"]), float(D["cqr_q95"])
    lo80r, hi80r = D["test_nb_lo80"], D["test_nb_hi80"]
    lo95r, hi95r = D["test_nb_lo95"], D["test_nb_hi95"]
    lo80c, hi80c = np.maximum(lo80r - q80, 0), hi80r + q80
    lo95c, hi95c = np.maximum(lo95r - q95, 0), hi95r + q95
    cov = lambda lo, hi: (yt >= lo) & (yt <= hi)
    iv = dict(
        raw_cov80=float(cov(lo80r, hi80r)[mask].mean()),
        raw_cov95=float(cov(lo95r, hi95r)[mask].mean()),
        cqr_cov80=float(cov(lo80c, hi80c)[mask].mean()),
        cqr_cov95=float(cov(lo95c, hi95c)[mask].mean()),
        raw_interval_score80=float(interval_score(yt, lo80r, hi80r, 0.2)[mask].mean()),
        cqr_interval_score80=float(interval_score(yt, lo80c, hi80c, 0.2)[mask].mean()),
        raw_interval_score95=float(interval_score(yt, lo95r, hi95r, 0.05)[mask].mean()),
        cqr_interval_score95=float(interval_score(yt, lo95c, hi95c, 0.05)[mask].mean()),
    )
    pd.DataFrame([{"item": k, "value": v} for k, v in iv.items()]).to_csv(
        os.path.join(RESULTS, f"c2_interval_metrics_{variant}.csv"), index=False)

    # day-block (or week-block) bootstrap over the test window
    block = 7 if variant == "R7" else 1
    days = day_of_hour
    n_days = int(days.max()) + 1
    unit = days // block
    n_units = int(unit.max()) + 1
    unit_row = np.repeat(unit, S)
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, n_units, size=(N_BOOT, n_units))
    cnt_u = np.bincount(unit_row[mask], minlength=n_units).astype(float)

    def unit_sum(vals):
        return np.bincount(unit_row[mask], weights=vals[mask], minlength=n_units)

    sums = {
        "NB": unit_sum(np.abs(yt - D["test_mu_nb"])),
        "BEST": unit_sum(np.abs(yt - models[best_base_name])),
        "cov80c": unit_sum(cov(lo80c, hi80c).astype(float)),
        "cov80r": unit_sum(cov(lo80r, hi80r).astype(float)),
        "cov95c": unit_sum(cov(lo95c, hi95c).astype(float)),
    }
    if "GBM (secondary)" in models:
        sums["GBM"] = unit_sum(np.abs(yt - models["GBM (secondary)"]))
    rows = []
    cs = cnt_u[draws].sum(axis=1)
    def boot(key):
        return sums[key][draws].sum(axis=1) / cs
    point = {k: float(v.sum() / cnt_u.sum()) for k, v in sums.items()}
    base_mae_b = boot("BEST")
    nb_mae_b = boot("NB")
    ratio_b = nb_mae_b / base_mae_b
    for k in sums:
        b = boot(k)
        rows.append(dict(metric=k, point=point[k], ci95_low=float(np.percentile(b, 2.5)), ci95_high=float(np.percentile(b, 97.5))))
    rows.append(dict(metric="MAE ratio NB / best baseline", point=point["NB"] / point["BEST"],
                     ci95_low=float(np.percentile(ratio_b, 2.5)), ci95_high=float(np.percentile(ratio_b, 97.5))))
    pd.DataFrame(rows).to_csv(os.path.join(RESULTS, f"c2_bootstrap_{variant}.csv"), index=False)

    # rule 5.7 (demand)
    best_mae = float(np.mean(np.abs(yt - models[best_base_name])[mask]))
    nb_mae = float(np.mean(np.abs(yt - D["test_mu_nb"])[mask]))
    rule = dict(
        variant=variant, best_baseline=best_base_name, best_baseline_mae=best_mae, nb_mae=nb_mae,
        mae_reduction_vs_best_baseline=(best_mae - nb_mae) / best_mae,
        mae_rule_passed=bool((best_mae - nb_mae) / best_mae >= 0.05),
        cqr_cov80=iv["cqr_cov80"], coverage_rule_passed=bool(0.75 <= iv["cqr_cov80"] <= 0.85),
        demand_rule_passed=bool(((best_mae - nb_mae) / best_mae >= 0.05) and (0.75 <= iv["cqr_cov80"] <= 0.85)),
        n_test_rows=int(mask.sum()), n_stations=int(S if variant != "R8" else mask.sum() // len(H)),
        n_test_days=n_days,
    )
    with open(os.path.join(RESULTS, f"c2_rule_check_{variant}.json"), "w") as f:
        json.dump(rule, f, indent=2)

    # coverage by hour of day and month (main only) for the reliability table
    if variant == "main":
        hr = HOURS[H].hour.values
        hr_row = np.repeat(hr, S)
        rel = []
        for h in range(24):
            m = (hr_row == h) & mask
            rel.append(dict(hour=h, n=int(m.sum()), mean_actual=float(yt[m].mean()),
                            mean_nb=float(D["test_mu_nb"][m].mean()),
                            cqr_cov80=float(cov(lo80c, hi80c)[m].mean()),
                            cqr_cov95=float(cov(lo95c, hi95c)[m].mean())))
        pd.DataFrame(rel).to_csv(os.path.join(RESULTS, "c2_coverage_by_hour_main.csv"), index=False)
    print(json.dumps(rule, indent=2))
    print(tab.to_string(index=False))
    print(pd.DataFrame([{"item": k, "value": round(v, 4)} for k, v in iv.items()]).to_string(index=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "fit", "score"])
    ap.add_argument("--variant", default="main")
    args = ap.parse_args()
    if args.mode == "build":
        build()
    elif args.mode == "fit":
        fit(args.variant)
    else:
        score(args.variant)


if __name__ == "__main__":
    main()
