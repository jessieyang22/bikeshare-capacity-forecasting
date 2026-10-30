# Divvy bike-share demand and capacity forecasting (Phase A results)

**Read this first.** The repository name says "themepark-wait-time-forecasting", but the
data is **Chicago Divvy bike-share trips, not theme-park waits**. The theme-park sources
checked were not usable for a public study (see DESIGN.md section 0: no public history, and
the terms do not allow a public repository to hold the recorded data). The bike-share
system was chosen as the closest public stand-in. The name should be changed before the
repo is published (for example to `bikeshare-capacity-forecasting`). That decision is
Jessie's. Nothing below says anything about theme parks.

Design, data access checks and every change to the protocol are in `DESIGN.md`. Each
deviation from the design is dated in its section 12.

## 1. Questions

1. **Demand.** How well can a probabilistic model forecast the number of rides that start
   at each of 297 high-volume Divvy stations in each clock hour? Does its 80% interval
   contain about 80% of held-out outcomes?
2. **Capacity (empty or full stations).** Can a forecast of "empty or full within 2 hours"
   beat simple baselines when scored on live inventory data?
3. **Where capacity binds.** Which station-hours have the highest predicted chance of
   being empty or full, and does that match what the live feed records?
4. **Truck workload.** How many station-hours would need a rebalancing visit under a stated
   rule?

**Status of each question:**

- Question 1 is answered for the locked test window (2025-07-01 to 2025-09-30). **The
  demand rule fails, and the interval rule fails.** The details are in section 5.
- Question 2 is **not run**. It needs live inventory snapshots, which start to be collected
  on 2026-11-02 (DESIGN.md 5.3). No snapshots exist yet.
- Question 3 is run only in a limited form. The model-based ranking exists, but it cannot be
  checked against observed outcomes, and its inputs are inconsistent (section 6).
- Question 4 is **not run** in the observed form, and only a model-based count exists (section 6).

## 2. Data

| Source | What it holds | Period used | Where it is kept |
|---|---|---|---|
| Divvy trip history (monthly zips) | One row per ride: start and end time, station name and ID, coordinates | 2021-01 to 2025-10 (2025-10 is read only for the ID check) | `data/raw/divvy/`, not committed (licence) |
| Open-Meteo archive | Hourly temperature, precipitation, wind for Chicago | 2021-01-01 to 2026-09-30 | `data/raw/weather/`, not committed |
| Divvy station list (GBFS) | Station names, coordinates, dock capacity | snapshot 2026-10-29 | `data/raw/gbfs/`, not committed |
| US federal holidays | Holiday flag per day | computed with the `holidays` package | `data/interim/` |

Checksums, retrieval times and the licence notes are in `data/README_data.md`.

Licence and attribution: Divvy data is used under the Divvy Data License Agreement as source
material for a non-commercial analysis. Weather data is from Open-Meteo, CC BY 4.0
(https://open-meteo.com). Raw files are not committed because the Divvy licence does not
allow redistributing the data as a dataset.

**Two data problems that were found and handled:**

- **Station IDs changed in June 2025.** Before June 2025 each station has a numeric ID
  (for example 13022). From June 2025 the same stations have IDs such as CHI00285, and
  the numeric IDs disappear from the files. Without a fix, the locked test window would have
  almost no rides for most stations. The fix is a crosswalk from each of the 300 selected
  stations to its new name (292 exact name matches), then to the nearest new station within
  150 m (5 matches), with 3 stations unmatched and dropped. The analysis uses 297 stations.
  The crosswalk is `results/c1_crosswalk_300.csv` and the check is `results/c1_id_change_check.csv`.
- **Blank station IDs.** About 6.5% to 23% of rides per month have no start station ID (almost
  all are rides that did not start at a dock). These rides cannot be assigned to a station
  and are dropped. The monthly counts are in `results/c1_monthly_counts.csv`. This means the
  demand counts are lower bounds on the true number of starts.

Rides shorter than 60 seconds (621,358 rows across all months) are dropped, as the design
requires. 746 rides that end before they start are also dropped.

## 3. Method, step by step (plain English)

1. **Download the trip files.** Each file is one month of rides. Scripts are in `data/`.
2. **Count rides by station and hour.** Each ride is counted at its start hour (for demand)
   and at its end hour (for returns). Times are clock times in Chicago, as the trip files print
   them. The hours are kept as printed.
3. **Build the grid.** Every station (297) and every clock hour from 2021-01-01 to 2025-09-30
   gets a number, with zero where no rides started. The spring-forward hour that does not
   exist (02:00 on five days) is excluded. The repeated 01:00 hour on the four fall-back
   days is kept as one combined hour.
4. **Attach weather and calendar information.** Temperature, precipitation and wind for the
   same hour, the federal holiday flag, the month, and the hour of the week (day of week
   times hour). Each hour also gets the ride count for the same station one week earlier.
5. **Split the time in three, in order.** Training: 2021-01-08 to 2024-12-31 (the first
   week is used only to build the one-week lag; DESIGN.md section 12 records this). Validation:
   2025-01-01 to 2025-06-30. Test: 2025-07-01 to 2025-09-30. The test window is scored once.
   Validation is used only to pick settings and interval correction.
6. **Primary model (negative binomial style).** A Poisson rate model fits the average number
   of starts for each station-hour, using one-hot columns for station, hour of week and month,
   plus the holiday flag, weather and the lag. The spread of the counts around that average
   follows a negative binomial distribution. Its size parameter is estimated from training
   residuals by the method of moments. The mean is fit on a sparse matrix. A dense
   statistics-package fit (about 10 million rows by about 480 columns) was judged too large for
   the machine and was not tried.
7. **Secondary model (gradient boosting).** A tree-based model with a Poisson loss. It is
   trained on every fourth training hour and tested on the same window. The number of boosting
   rounds (100 or 300) is chosen on validation. It is included to test whether a more flexible
   model changes the conclusion. It is not the primary model.
8. **Three baselines.** Each baseline uses only past data and makes no fitted weights.
   - B1: the count at the same station one week earlier.
   - B2: the station's average count for the same hour of the week over 2021 to 2024.
   - B3: the citywide average for the same hour of the week, split across stations by each
     station's share of training rides.
9. **Intervals.** The primary model gives 80% and 95% ranges. Those ranges are then widened
   or narrowed with a conformal correction (a standard calibration step, here computed on
   validation only).
10. **Scoring on the test window.** Mean absolute error (MAE), Poisson deviance, the
    interval score, and the share of test outcomes inside each range. Confidence intervals
    come from a block bootstrap that resamples whole days (2,000 times). A second bootstrap
    resamples whole weeks (R7).
11. **Reliability check.** For several nominal levels (10% to 95%), the share of outcomes that
    fall inside the model's range at that level is computed on the test and validation windows.
    A well-calibrated model gives shares equal to the nominal levels.

Code: `src/c1_pipeline.py` (steps 1 to 3), `src/c2_demand.py` (steps 4 to 10),
`src/c2_frozen_checks.py` (bootstrap for every metric, reliability, mean checks; sections 5.1 to 5.4),
`src/c4_queueing.py` (section 6).

## 4. The locked decision rules (DESIGN.md 5.7)

- **Demand rule passes** only if the primary model's MAE on the test window is at least 5%
  below the best baseline, **and** its 80% interval covers between 75% and 85% of test outcomes.
- The rule was written before the test window was scored. The commit that froze the
  settings is `1f51ea7` (message: "Freeze Phase A demand protocol before test scoring").

## 5. Results: demand (Phase A, locked test window)

Test window: 2025-07-01 to 2025-09-30. 297 stations, 92 days, 655,776 station-hours.
Intervals are 95% day-block bootstrap intervals (2,000 resamples of whole days).

### 5.1 Main comparison (test window)

| Model | MAE (rides per station-hour) | 95% interval (MAE) | Mean Poisson deviance | 95% interval (deviance) |
|---|---|---|---|---|
| **NB (primary)** | **1.485** | 1.451 to 1.521 | 1.772 | 1.718 to 1.834 |
| GBM (secondary) | 1.462 | 1.426 to 1.499 | 1.757 | 1.703 to 1.816 |
| B1: same hour last week | 1.600 | 1.557 to 1.643 | 4.115 | 3.936 to 4.286 |
| **B2: station x hour-of-week mean (best baseline on MAE)** | **1.330** | 1.297 to 1.363 | 1.778 | 1.713 to 1.849 |
| B3: citywide profile x station share | 1.433 | 1.401 to 1.465 | 2.047 | 1.983 to 2.116 |

- **MAE ratio, primary model to best baseline: 1.116** (95% interval 1.099 to 1.134). The
  primary model is 11.6% worse on MAE, not 5% better. **The MAE rule fails.**
- The secondary model is also worse than B2 on MAE (1.462 against 1.330). It is slightly better
  than the primary model on MAE and on deviance, and its deviance is 1.2% below B2 (1.757 against
  1.778). Its intervals overlap the primary model's on both measures.
- The primary model is essentially tied with B2 on Poisson deviance (1.772 against 1.778).

Source: `results/c2_bootstrap_all_metrics_main.csv`, `results/c2_test_metrics_main.csv`.

### 5.2 Intervals (test window)

| Range | Nominal share | Share of test outcomes inside (after correction) | 95% interval | Interval score (95% interval) |
|---|---|---|---|---|
| 80% | 0.80 | **0.968** | 0.966 to 0.971 | 6.998 (6.853 to 7.150) |
| 95% | 0.95 | 0.994 | 0.993 to 0.994 | 11.125 (10.882 to 11.378) |

- The 80% ranges are too wide. They contain about 97% of outcomes instead of about 80%.
  **The coverage rule (75% to 85%) fails.**
- **The whole reliability curve is above the diagonal, not only the 80% point**
  (`results/c2_reliability_main.csv`, `figures/c2_reliability.png`). On the test window, a
  nominal 50% range contains 85% of outcomes, a nominal 80% range contains 97%, and a nominal
  90% range contains 99%. On validation the pattern is the same (nominal 50% gives 86%, nominal
  80% gives 96%). Counts are discrete, and a central range on small counts can contain more
  outcomes than its nominal share. That is one likely cause. It was not separated from the
  other possible causes (the spread estimate is a single value for all station-hours).
- **The conformal correction computed on validation was zero, and the code does not floor it.**
  `conformal_q` in `src/c2_demand.py` returns the quantile of the scores
  max(lower bound - outcome, outcome - upper bound) at the stated level, with no lower limit.
  On validation, **65% of the 80% scores are exactly 0** (the outcome sits exactly on a bound,
  for example 0 rides with a lower bound of 0), 31% are below 0 and 4% are above 0. The 80%
  quantile therefore falls in the block of zeros, and the correction is 0. The 95% case is the
  same (60% of scores exactly 0). Because the outcomes are whole numbers, the correction can
  only move a bound by whole rides. A method that narrows count intervals in smaller steps
  (for example randomized intervals) was not tried and is not part of the frozen protocol.
- The 80% interval score is reported as the mean over station-hours, with 0.2 as the
  significance level used in its penalty (the usual interval score at 80%).

### 5.3 Why the MAE rule fails (plain-English explanation)

- **The primary model predicts too many rides on average.** The test-window average is 2.116
  rides per station-hour. The primary model's average prediction is 2.505, which is 18% too high.
  On the validation window the same check gives 1.226 predicted against 1.083 observed (13% too high).
  The gradient-boosting model shows the same level error (2.474 on test, 17% high).
  The forecast is almost exactly the July to September 2021 to 2024 average of starts (2.505
  against 2.521, `results/c2_mean_checks_main.csv`). The July to September 2025 average was
  2.116, 16% below the earlier summers. So the over-prediction comes from 2025 summer demand
  being lower than the 2021 to 2024 summers. Why 2025 was lower was not tested here.
- **B2 predicts too few rides on average, and still has the lower MAE.** B2 predicts an average
  of 1.573 rides on the test window, which is 26% below the test average. For count data with many
  zero-count hours, a lower prediction can score better on MAE, because the MAE is smallest
  when the prediction is the median count, and the median of a count with many zeros is below
  its mean. The Poisson deviance does not show this effect, and on deviance the primary model
  and B2 are essentially tied. This explanation is consistent with the numbers, but it was not
  tested separately. **The MAE rule should be read with that in mind.**
- **B1 (same hour last week) predicts the average correctly** (2.125 against 2.116), but it is
  less accurate on MAE and much worse on deviance (4.115).
- **The advantage reversed between windows.** On the validation window (January to June 2025)
  the primary model's MAE was 0.909, better than B2 (1.159) and B1 (0.972). On the test window
  it was worse than B2. This instability between windows is the main finding of Phase A.

### 5.4 Validation window (January to June 2025): all five models

The validation window was used only to choose settings and to check the interval correction.
Its numbers are shown here for the comparison the design asks for. Source:
`results/c2_validation_metrics_main.csv`, `results/c2_bootstrap_all_metrics_main.csv`.

| Model | MAE | 95% interval (MAE) | Mean Poisson deviance | Average prediction vs observed (1.083) |
|---|---|---|---|---|
| **GBM (secondary)** | **0.882** | 0.831 to 0.936 | **1.252** | 1.236 (14% high) |
| **NB (primary)** | 0.909 | 0.859 to 0.960 | 1.306 | 1.226 (13% high) |
| B1: same hour last week | 0.972 | 0.916 to 1.030 | 3.348 | 1.011 (7% low) |
| B2: station x hour-of-week mean | 1.159 | 1.136 to 1.183 | 1.701 | 1.574 (45% high) |
| B3: citywide profile x share | 1.235 | 1.213 to 1.256 | 1.868 | 1.574 (45% high) |

- **On validation, the gradient-boosting model was the best model on both MAE and deviance.**
  The primary model was second. On validation, 300 boosting rounds were chosen over 100 for the
  secondary model, and the interval correction was set (it came out at zero).
- On the test window the order changed: GBM (1.462) and NB (1.485) were both worse than B2
  (1.330) on MAE. GBM remained slightly better than NB on test MAE and deviance.
- The validation coverage of the uncorrected 80% range was 0.960 (0.958 to 0.963), and of the
  95% range was 0.992 (0.991 to 0.993). The validation window shows the same over-width as the
  test window.

### 5.5 Robustness checks (DESIGN.md 6-C5)

All checks use the same test window and the same rule. "Best baseline" is B2 in every row.

| Check | What changed | NB MAE | Best baseline MAE | Change vs best baseline | NB deviance | 80% coverage | Rule |
|---|---|---|---|---|---|---|---|
| Main | none | 1.485 | 1.330 | +11.6% (worse) | 1.772 | 0.968 | fail |
| R1 | training starts 2022-01-01 | 1.461 | 1.328 | +10.0% (worse) | 1.751 | 0.968 | fail |
| R2 | no weather features | 1.449 | 1.330 | +9.0% (worse) | 1.741 | 0.961 | fail |
| R3 | placebo weather (weather from 7 days earlier) | 1.445 | 1.330 | +8.7% (worse) | 1.738 | 0.961 | fail |
| R4 | only the 148 lowest-volume stations (half of 297, rounded down) | 1.048 | 0.931 | +12.5% (worse) | 1.471 | 0.967 | fail |
| R6 | GBM as the primary model (the GBM result from the main run; no separate refit) | 1.462 (GBM) | 1.330 | +9.9% (worse) | 1.757 | not applicable | fail |
| R7 | 80% interval checks; bootstrap over whole weeks | 1.485 | 1.330 | ratio 1.116 (95% interval 1.096 to 1.139) | - | 0.968 (0.964 to 0.971) | fail |
| R8 | 292 stations, excluding the 5 matched only by coordinates | 1.489 | 1.335 | +11.5% (worse) | 1.767 | 0.967 | fail |
| R5 | drop the repeated fall-back hour | not run | - | - | - | - | the test window (July to September 2025) has no clock change, so this check cannot change the result |

What the robustness checks say:

- **Every variant fails the MAE rule**, so the Phase A demand conclusion does not depend on
  the training start date, the weather features, the station set or the model family.
- **Weather does not help on the test window.** Without weather (R2) the model is somewhat
  better, and a placebo weather series from 7 days earlier (R3) is better still. Real weather
  (main) is the worst of the three. This meets the failure criterion in DESIGN.md section 7,
  item 6: the placebo matches or beats the real weather, so the weather features add no
  measurable skill in this test. Note: the R3 model reached the optimizer's iteration limit
  (`lbfgs` did not converge; the warning is in `results/c2_fit_R3.log`), so its numbers are
  less certain than the others.
- **The same pattern holds in the low-volume half of stations (R4).** The primary model's MAE is
  12.5% above the best baseline there.

## 6. Results: capacity and queueing (C4, C6), limited

`src/c4_queueing.py` computes a steady-state probability of "no bike" or "no dock" for each
station-hour in the test window. It uses the forecast starts as the departure rate and the
training average of ride **ends** (same station and hour of week) as the arrival rate. Capacity
is the dock count from the 2026-10-29 station list.

- 291 of 297 stations have a capacity. Six are excluded (`results/c4_run_info.json`).
- **The results are not usable yet.** Across the network, rides that leave a station must
  arrive somewhere, so the average departure rate and the average arrival rate should be close
  over a long period. Here the departure rate averages 2.511 rides per station-hour over the
  291 stations with capacity (the NB forecast for July to September 2025; 2.505 over all 297
  stations), and the arrival rate averages 1.567 (the
  training average of ends over all months from 2021 to 2024). Their ratio is 1.60.
  The steady-state formula then puts most station-hours near empty. The predicted share of
  station-hours that are empty or full is 0.44, and 251,903 of 642,528 station-hours (39%)
  have a predicted chance above 0.5. The sensitivity to capacity is negligible (0.439 at
  current capacity, 0.437 with 20% more docks). These numbers reflect the mismatch between the
  two rates, not the stations. They must not be read as capacity findings.
- **Cause of the mismatch (measured).** The departure rate is the NB forecast for July to
  September 2025 (mean 2.505). The arrival rate is the average of ends over all months of
  2021 to 2024 (1.564 over all 297 stations; C4 reports 1.567 over the test hours for the 291
  stations with capacity). The ratio of the two on all 297 stations is 1.602 (C4 reports 1.60),
  and it splits into three factors that multiply out exactly (`results/c2_mean_checks_main.csv`,
  decomposition rows):
  - season: July to September 2021 to 2024 starts divided by the all-months ends average: **1.612**
    (the July to September average over those years is 2.521 starts per station-hour);
  - 2025 level: observed July to September 2025 starts divided by the July to September 2021 to
    2024 starts average: **0.839** (2.116 against 2.521);
  - over-prediction: NB forecast divided by observed July to September 2025 starts: **1.184**.

  So the arrival rate is an all-season average, which is too low for summer, and the 2025 summer
  came in below earlier summers. The forecast sits close to the earlier summer average. The
  largest single factor is the season, and the NB over-prediction is the second. The departure
  and arrival rates therefore should not be compared as if they were the same season.
- **The numbers that print as 1.57 are different values.** The B2 test-window average is
  1.5734, the training average of starts is 1.5741, the training average of ends is 1.5637, and
  the C4 arrival rate averages 1.5666 over the test hours (the ends, looked up by station and hour
  of week). The C4 code reads ends (`Ye`), not starts, so there is no column mix-up.
- **Simulation check (code test only, not a result).** A simulated birth-death chain with four
  settings agrees with the closed-form probabilities to within 0.01 in absolute terms
  (`results/c4_simulation_check.csv`). This confirms the formula is coded correctly. It does not
  validate the forecast. The relative error is larger for very small probabilities.
- **Pass rule not run.** The queueing rule in DESIGN.md 5.7 (Spearman correlation with observed
  empty or full frequency above 0.3, and a predicted-to-observed ratio between 0.5 and 2.0)
  needs the Phase B inventory data, which does not exist yet.
- **Truck counts (C6, model-based only).** The daily counts of station-hours with predicted
  chance above 0.5 range from 1,673 to 3,544 per day (`results/c4_daily_flags_test.csv`). These
  are not rebalancing estimates, because the underlying rates are inconsistent (above). They are
  reported only to show what the current model produces.

## 7. Failure report and rule table (DESIGN.md 5.7 and section 7)

| Rule or criterion | Number | Result |
|---|---|---|
| Demand MAE: primary at least 5% below best baseline | 1.485 vs 1.330 (ratio 1.116, 95% interval 1.099 to 1.134) | **Fail** |
| Demand coverage: 80% interval between 75% and 85% | 0.968 | **Fail** |
| Event model, Brier score below both baselines (Phase B) | not available | **Not run** (no inventory data until Phase B) |
| Event model, calibration error below 0.05 (Phase B) | not available | **Not run** |
| Queueing model, Spearman above 0.3 and ratio 0.5 to 2.0 (Phase B) | not available | **Not run** |
| Failure criterion 1: data cannot be read on the run date | trip files, weather and station list all read | no failure |
| Failure criterion 2: Phase B snapshots below 80% | no snapshots yet | **Not run**, not yet a failure. Collection starts 2026-11-02 |
| Failure criterion 3: demand model fails its rule | 1.485 vs 1.330; coverage 0.968 | **Triggered** |
| Failure criterion 4: event model fails its rule | not run | not applicable yet |
| Failure criterion 5: queueing model fails its rule | not run | not applicable yet |
| Failure criterion 6: placebo weather matches real weather | placebo 1.445, real 1.485, no weather 1.449 | **Triggered**: the placebo is at least as good as the real weather |

**Runs that were stopped or changed**

- A first full-data fit of the secondary model (gradient boosting on all training hours)
  was stopped after about 15 minutes, when the machine was swapping memory under heavy load
  from other jobs and the run was too slow to finish. The secondary model was then retrained on
  every fourth training hour. This change is logged in DESIGN.md section 12, before any test result.
- R4 uses 148 stations, not 150. The design rule "bottom half" rounds down from 297, and this
  rounding is logged in DESIGN.md section 12. A code comment that said 150 was corrected to 148;
  no computed result changed.
- The bootstrap intervals for B1, B3, all Poisson deviances and the interval scores were not in
  the first scoring run. They were added afterwards from the frozen predictions, with no model or
  setting changed (`src/c2_frozen_checks.py`; logged in DESIGN.md section 12).

**Stations excluded**

- Three legacy stations have no match in the 2025 station names and no station within 150 m
  (listed as "unmatched" in `results/c1_crosswalk_300.csv`). They are dropped from all models.
- Five stations are matched only by coordinates (`nearest_within_150m`). R8 shows that
  excluding them changes nothing material.
- Twenty-four stations are flagged in `results/station_map_300.csv` as needing a hand check
  against the live feed. They were not hand-checked. They are kept in the demand models and
  flagged in C4.

## 8. Limits

- **Operator.** This is a bike-share system. It says nothing about theme-park waits, and the
  repository name should be changed.
- **Phase B has not started.** No live inventory data exists. Empty and full stations are
  therefore unmeasured. Question 2 and the queueing pass rule are not answered.
- **Phase B timing.** The data collection window begins on 2026-11-02. The first Phase B result
  cannot come before about 13 weeks of data are collected, so it is at least early 2027.
- **Blank station IDs.** About 6.5% to 23% of rides are dropped because they have no station
  (section 2). The demand numbers are for docked rides only.
- **Station ID change.** The crosswalk was built from names and coordinates. A mismatch would
  move rides between stations without causing an error. Only the 5 coordinate matches carry that
  risk, and R8 shows little effect.
- **Model choices.** The primary model is fit as a Poisson mean with a method-of-moments
  dispersion. A joint negative binomial maximum likelihood fit was not run. The secondary model
  is scikit-learn's gradient boosting, not LightGBM, and it uses one-quarter of the training
  hours.
- **Discrete intervals.** Central 80% ranges for counts with a mean near one are conservative (see 5.2).
- **Drivers.** The only outside drivers are weather and federal holidays. School calendars,
  events and station-level maintenance are not included.
- **Summer only.** The locked test window is July to September 2025. Winter behaviour is not tested.
- **Return rate.** The queueing model uses a baseline (training average) return rate, not a fitted
  one, and capacity is the 2026-10-29 value, not the value in 2025.
- **Calendar handling.** Trip files give clock times with no time zone. The spring-forward
  hour is excluded and the fall-back hour is combined. A UTC-based treatment is not possible
  from these files.
- **Level error.** The NB average is 13% high on validation and 18% high on test. Section 5.3 gives
  the measured reference (the earlier summers), but why 2025 demand was lower than earlier years
  was not tested.

## 9. What did not work

- **The primary demand model did not beat a simple baseline on the locked test window.**
  It beat the baselines on validation and lost on test. Any claim that the model forecasts
  demand better than a station-by-hour-of-week average is not supported by this study.
- **The secondary model did not change the conclusion.** It was the best model on validation,
  but on test it was also worse than B2 on MAE.
- **Weather features did not add skill.** The placebo series did as well as, or better than,
  the real weather.
- **The interval rule failed.** The 80% ranges were too wide across the whole reliability curve,
  and the conformal step could not narrow them: its correction was zero because most scores tie at zero.
- **The queueing results are not usable.** The arrival and departure rates are inconsistent,
  so the probabilities mostly reflect that inconsistency.
- **The first full secondary-model fit was too slow under memory pressure** and was redone on a subsample.

## 10. How to reproduce

```
python3 data/download_divvy_trips.py          # trip zips into data/raw/divvy/
python3 data/download_weather.py              # weather JSON into data/raw/weather/
python3 src/station_set.py                    # 300-station set and GBFS station file
python3 src/holidays_flags.py                 # holiday flags into data/interim/
python3 src/c1_pipeline.py                    # crosswalk and hourly counts
python3 src/c2_demand.py build                # station-hour arrays
python3 src/c2_demand.py fit --variant main   # fit and freeze validation settings
python3 src/c2_demand.py score --variant main # test window (run once)
python3 src/c2_frozen_checks.py               # bootstrap for every metric, mean checks, reliability (no refit)
python3 src/c4_queueing.py                    # queueing ranking (not validated)
Rscript figures/R/fig_c2_test.R               # figures
Rscript figures/R/fig_c2_reliability.R        # reliability figure
```

A full run of the main variant took about 15 minutes on this machine (8.6 GB of memory, under
heavy load from other jobs). Memory use was not measured in detail. `src/c2_frozen_checks.py`
takes a few minutes, and it reads only the saved predictions.

## 11. Figures

- `figures/c2_test_mae.png`: MAE by model on the test window, with bootstrap intervals for NB and B2.
- `figures/c2_coverage_by_hour.png`: share of test outcomes inside the 80% range, by hour of day.
- `figures/c2_reliability.png`: nominal interval level against the share of outcomes inside it, on the
  test and validation windows, with bootstrap intervals.
- `figures/data_monthly_rides.png`: rides per monthly file and the blank-station share (data check).

## 12. Status summary

| Phase | Status |
|---|---|
| C1 data pipeline and crosswalk | done |
| C2 demand (Phase A) | done; locked test window scored once; rules fail; bootstrap for all metrics, validation table and reliability added from frozen predictions |
| C3 event models (Phase B) | not started; collection starts 2026-11-02 |
| C4 queueing | steady-state ranking run; not usable; pass rule not run |
| C5 robustness R1 to R8 | run (R5 not applicable to this window) |
| C6 truck workload | model-based counts only; observed comparison not run |
| C7 failure report | this section and section 7 |
