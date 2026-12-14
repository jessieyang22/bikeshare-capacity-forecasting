# Divvy bike-share demand and capacity forecasting (Phase A results)

**Read this first.** This repository was planned as a theme-park wait-time study, but the data is **Chicago Divvy bike-share trips, not theme-park waits**. The theme-park sources checked were not usable for a public study (see DESIGN.md section 0: no public history, and the terms do not allow a public repository to hold the recorded data). The bike-share system was chosen as the closest public stand-in: a smaller operator whose operational data is public. Nothing below says anything about theme parks.

**What is and is not finished.** Phase A is complete: the demand forecast was scored once on
the locked test window, and the rules failed. Phase B (live station-status polling) was
pre-registered to start on 2026-11-02 but started on 2026-12-14, so its 13-week window moved to
2026-12-14 to 2027-03-14 (DESIGN.md section 12). It has only days of data so far. So the questions
about empty and full stations are not answered by observed data yet. See section 12.

Design, data access checks and every change to the protocol are in `DESIGN.md`. Each
deviation from the design is dated in its section 12.

## 0. Glossary (plain English)

- **Station-hour.** One station in one clock hour. Demand is counted per station-hour.
- **Lag.** The value of the same quantity one week earlier (168 hours).
- **Poisson model.** A model for counts (rides per hour) whose average is set by the inputs.
- **Negative binomial (NB) distribution.** A count distribution with more spread than a
  Poisson distribution. Its size parameter (alpha) sets how much extra spread there is.
- **Method of moments.** A way to estimate a parameter by matching an average of observed values
  to its model value. Here it sets alpha from the training residuals.
- **One-hot columns.** A way to feed a category (for example station number) into a model:
  one yes-or-no column per category.
- **Sparse matrix.** A table that stores only its non-zero entries, which lowers the memory needed
  for the fit (about 10 million rows).
- **Gradient boosting.** A model that builds many small decision trees one after another.
- **Poisson deviance.** A score for count forecasts, where lower is better. It is zero only when the
  forecast equals the outcome.
- **MAE (mean absolute error).** The average size of the miss, in rides. Lower is better.
  The smallest possible MAE is reached by forecasting the median of the outcomes, not the mean.
- **Median and mean.** The mean is the average. The median is the middle outcome. For counts
  with many zeros, the median is often below the mean.
- **Interval (80% range).** A low and a high number between which the forecast says the outcome
  should fall 80% of the time. A well-calibrated 80% range contains about 80% of outcomes.
- **Conformal correction.** A step that widens or narrows the intervals so that they match a
  target share of outcomes, using a separate window (here, validation) to measure the gap.
- **Probability integral transform (PIT).** For each outcome, the chance the model gives to
  an outcome at or below it. If the model is right, these chances are spread evenly from 0 to 1.
  A randomized version is used for counts, because a count can sit exactly on a boundary.
- **Interval score.** A single number that rewards a narrow interval and penalises outcomes
  outside it.
- **Bootstrap.** A way to measure uncertainty by re-drawing the data many times. Here whole days
  are re-drawn (2,000 times), so that hours on the same day are kept together.
- **Birth-death chain.** A model where a count goes up by one (a dock is filled by a returned
  bike) or down by one (a bike is rented). Its long-run pattern gives the chance of being empty
  or full.
- **Steady state.** The long-run pattern of such a chain, assuming the rates stay fixed.
- **Spearman correlation.** A score for whether two rankings agree (from -1 to 1).
- **lbfgs.** The numerical method used to fit the Poisson regression. It stops after a set number
  of steps; if it stops before converging, the fit is flagged.

Design, data access checks and every change to the protocol are in `DESIGN.md`.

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
- Question 2 is **not run**. It needs live inventory snapshots. Collection started on
  2026-12-14, six weeks after the pre-registered 2026-11-02 start, and runs to 2027-03-14
  (DESIGN.md 5.3 and section 12). The test window (2027-02-15 to 2027-03-14) has not begun.
- Question 3 is run only in a limited, model-based form (section 6). It cannot be checked against
  observed outcomes yet.
- Question 4 is **not run** in the observed form. Only a model-based count exists (section 6),
  and it is not a truck estimate.

## 2. Data

| Source | What it holds | Period used | Where it is kept |
|---|---|---|---|
| Divvy trip history (monthly zips) | One row per ride: start and end time, station name and ID, coordinates | 2021-01 to 2025-10 (2025-06 to 2025-10 names were used to build the crosswalk before the freeze; see section 4) | `data/raw/divvy/`, not committed (licence) |
| Open-Meteo archive | Hourly temperature, precipitation, wind for Chicago (grid point 41.862915, -87.64877 in the saved file; the script asks for 41.8781, -87.6298) | 2021-01-01 to 2026-09-30 | `data/raw/weather/`, not committed |
| Divvy station list (GBFS) | Station names, short codes, coordinates, dock capacity | snapshot 2026-10-29 (pinned in `src/station_map.py`) | `data/raw/gbfs/`, not committed |
| US federal holidays | Holiday flag per day | computed with the `holidays` package | `data/interim/` |

Checksums, retrieval times and the licence notes are in `data/README_data.md`.

Licence and attribution: Divvy data is used under the Divvy Data License Agreement as source
material for a non-commercial analysis. The licence was re-read on 2026-10-31
(https://divvybikes.com/data-license-agreement). It allows using the data "for any lawful purpose" and including it as source
material in analyses, reports or studies published for non-commercial purposes. It prohibits publishing or distributing the data as a
stand-alone dataset, using the DIVVY trademark without permission, implying endorsement, and linking the data to named riders. It has no
attribution requirement. It does not say whether derived tables and charts count as redistribution beyond the publication allowance, so this repository
commits only summary tables and figures and none of the raw trip files. This project is not affiliated with or endorsed by Divvy or Bikeshare. Weather data is from Open-Meteo, CC BY 4.0
(https://open-meteo.com). Raw files are not committed because the Divvy licence does not
allow redistributing the data as a dataset.

**Data problems that were found and handled:**

- **Station IDs changed in June 2025.** Before June 2025 each station has a numeric ID
  (for example 13022). From June 2025 the same stations have IDs such as CHI00285, and
  the numeric IDs disappear from the files. Without a fix, the locked test window would have
  almost no rides for most stations. The fix is a crosswalk from each of the 300 selected
  stations to its new name (292 exact name matches), then to the nearest new station within
  150 m (5 matches), with 3 stations unmatched and dropped. The analysis uses 297 stations.
  The crosswalk is `results/c1_crosswalk_300.csv` and the check is `results/c1_id_change_check.csv`.
  Matching by name is the method used. For July to September 2025 (rides kept by start time, read
  from the 202506 to 202510 files), the name rule captures 1,387,525 starts, which matches the frozen
  arrays exactly. The ID rule captures 1,408,836, and the two rules agree on 1,379,171. The ID rule alone
  adds 28,833 starts and the name rule alone adds 7,522; 832 rides point to different stations under the
  two rules. The ID rule was not used. Check: `results/c1_crosswalk_gap_2025Q3.csv`, from
  `src/c1_crosswalk_gap.py`.
- **Blank station IDs.** About 6.5% to 23% of rides per month have no start station ID (almost
  all are rides that did not start at a dock). These rides cannot be assigned to a station
  and are dropped. The monthly counts are in `results/c1_monthly_counts.csv`. This means the
  demand counts are lower bounds on the true number of starts.
- **Short and negative rides.** Rides shorter than 60 seconds are dropped as the design requires.
  This is 621,358 rows across all months (`results/c1_monthly_counts.csv`). The 746 rides whose
  end time is before their start time are inside that count, because they are also shorter than
  60 seconds. They are not dropped twice.
- **Numeric station IDs carry more than one name in 2021 to 2024.** The unit of analysis is the
  numeric station ID, so one series can mix two physical stations. In `results/station_id_drift.csv`,
  for 16 of the 300 analysis IDs the most common name covers less than 90% of their 2021 to 2024
  starts, and for 7 IDs less than 70%. The lowest is TA1309000042 (Lincoln Ave & Melrose St), where
  the most common name covers 38% of starts. Summary: `results/c2_posthoc_id_drift_summary.csv`.
  This is a limit (section 8) and was not tested station by station.

## 3. Method, step by step (plain English)

1. **Download the trip files.** Each file is one month of rides. Scripts are in `data/`.
2. **Count rides by station and hour.** Each ride is counted at its start hour (for demand)
   and at its end hour (for returns). Times are clock times in Chicago, as the trip files print
   them. The hours are kept as printed.
3. **Build the grid.** Every station (297) and every clock hour from 2021-01-01 to 2025-09-30
   gets a number, with zero where no rides started. The spring-forward hour that does not
   exist (02:00 on five days) is excluded from fitting and scoring, but see the lag problem in
   section 8. The repeated 01:00 hour on the four fall-back days is kept as one combined hour.
4. **Attach weather and calendar information.** Temperature, precipitation and wind for the
   same hour (observed values, not forecasts), the federal holiday flag, the month, and the hour
   of the week (day of week times hour). Each hour also gets the ride count for the same station
   one week earlier (the lag).
5. **Split the time in three, in order.** Training: 2021-01-08 to 2024-12-31 (the first
   week is used only to build the one-week lag; DESIGN.md section 12 records this). Validation:
   2025-01-01 to 2025-06-30. Test: 2025-07-01 to 2025-09-30. The test window is scored once.
   Validation is used only to pick settings and interval correction.
6. **Primary model (negative binomial style).** A Poisson regression fits the average number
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
9. **Intervals.** The primary model gives 80% and 95% ranges from its distribution. Those ranges
   are then widened or narrowed with a conformal correction, computed on validation only.
10. **Scoring on the test window.** MAE, Poisson deviance, the interval score, and the share of
    test outcomes inside each range. Confidence intervals come from a block bootstrap that
    resamples whole days (2,000 times). A second bootstrap resamples whole weeks (R7).
11. **Reliability check.** For several nominal levels (10% to 95%), the share of outcomes that
    fall inside the model's range at that level is computed on the test and validation windows.
    A well-calibrated model gives shares equal to the nominal levels.
12. **Paired comparisons (post hoc).** Two models are scored on the same resampled days, so the
    difference between them has its own interval. This is used where two models are compared
    (section 5.5).

Code: `src/c1_pipeline.py` (steps 1 to 3), `src/c2_demand.py` (steps 4 to 10),
`src/c2_frozen_checks.py` (bootstrap for every metric, reliability, mean checks; sections 5.1 to 5.4),
`src/c2_posthoc_checks.py` (post-hoc paired comparisons and diagnostics; section 5 and 8),
`src/c4_queueing.py` (section 6).

## 4. The locked decision rules and the timeline (DESIGN.md 5.7)

- **Demand rule passes** only if the primary model's MAE on the test window is at least 5%
  below the best baseline, **and** its 80% interval covers between 75% and 85% of test outcomes.
- **"Best baseline" is not defined in DESIGN.md 5.7.** The scoring code (`score()` in
  `src/c2_demand.py`) chose the baseline with the lowest MAE **on the test window**. That is B2.
  On the validation window, the lowest MAE is B1. Section 5.1 reports both comparisons. This
  choice is logged in DESIGN.md section 12.
- **Timeline of the freeze** (file times and git times, local time, UTC-4):
  - 01:25:24 `results/c2_frozen_settings.json` written, with the validation window and rules.
  - 01:25:27 `data/interim/c2_preds_main.npz` written. This file already holds the test-window
    arrays (test outcomes and forecasts). Its metrics were not printed.
  - 01:26:10 freeze commit `1f51ea7` ("Freeze Phase A demand protocol before test scoring").
  - 01:26:18 `results/c2_test_metrics_main.csv` and `results/c2_rule_check_main.json` written.
  - 01:30 to 01:42 robustness predictions R1 to R4 written.
  - 01:44 test scoring commit `8b76da2`.
  - So the rules and settings were fixed before any test metric was printed or written, but after the
    test-window arrays existed in the predictions file (written 43 seconds before the freeze). `fit`
    printed validation metrics only. The change-log row for 2026-10-29 cannot be checked from git.
- **The crosswalk used 2025-06 to 2025-10 station names and coordinates**, and the monthly counts
  include July to September 2025, before the freeze. These were used for ID matching only, not for
  any model result.

## 5. Results: demand (Phase A, locked test window)

Test window: 2025-07-01 to 2025-09-30. 297 stations, 92 days, 655,776 station-hours.
Intervals are 95% day-block bootstrap intervals (2,000 resamples of whole days).

### 5.1 Main comparison (test window)

| Model | MAE (rides per station-hour) | 95% interval (MAE) | Mean Poisson deviance | 95% interval (deviance) |
|---|---|---|---|---|
| **NB (primary)** | **1.485** | 1.451 to 1.521 | 1.772 | 1.718 to 1.834 |
| GBM (secondary) | 1.462 | 1.426 to 1.499 | 1.757 | 1.703 to 1.816 |
| B1: same hour last week | 1.600 | 1.557 to 1.643 | 4.115 | 3.936 to 4.286 |
| **B2: station x hour-of-week mean (best baseline on test MAE)** | **1.330** | 1.297 to 1.363 | 1.778 | 1.713 to 1.849 |
| B3: citywide profile x station share | 1.433 | 1.401 to 1.465 | 2.047 | 1.983 to 2.116 |

Source: `results/c2_bootstrap_all_metrics_main.csv`, `results/c2_test_metrics_main.csv`.

- **MAE ratio, primary model to B2 (the test-selected baseline): 1.116** (95% interval 1.099 to 1.134).
  The NB model is 11.6% worse on MAE than B2. **The MAE leg of the rule fails against B2.**
- **MAE ratio, primary model to B1 (post hoc comparator): 0.928** (95% day-block interval 0.914 to
  0.941; `results/c2_posthoc_paired_bootstrap.csv`). Against B1 the NB model is 7.2% better, which
  would meet the 5% margin. B1 is the baseline with the lowest MAE on the **validation** window, so
  this comparison is not a test-selected one, but it was chosen after the test result was seen.
  The MAE leg therefore depends on which baseline is used as the comparator. The coverage leg
  (section 5.2) fails under either comparator, so **the overall demand rule fails either way.**
- **Paired comparisons with GBM** (post hoc): GBM minus NB on test MAE is -0.023, with a paired
  day-block interval of -0.036 to -0.008. GBM is slightly better on test MAE, and the interval
  excludes zero. The intervals in the table above overlap, but the paired difference does not.
  GBM is also better than NB on deviance (1.757 against 1.772).
- The primary model is essentially tied with B2 on Poisson deviance (1.772 against 1.778).
- On test MAE the order is B2 (1.330), B3 (1.433), GBM (1.462), NB (1.485), B1 (1.600), so GBM
  sits between B3 and NB. On deviance NB is better than B1 and B3 and essentially tied with B2.

### 5.2 Intervals (test window)

| Range | Nominal share | Share of test outcomes inside (after correction) | 95% interval | Interval score (95% interval) |
|---|---|---|---|---|
| 80% | 0.80 | **0.968** | 0.966 to 0.969 | 6.998 (6.853 to 7.150) |
| 95% | 0.95 | 0.994 | 0.993 to 0.994 | 11.125 (10.882 to 11.378) |

- The 80% ranges are too wide. They contain about 97% of outcomes instead of about 80%.
  **The coverage rule (75% to 85%) fails.**
- **Part of the excess is because the outcomes are whole numbers.** Computed from the NB
  distribution itself, the integer 80% range covers 0.922 of test outcomes (0.935 on validation)
  in expectation (`results/c2_posthoc_interval_diagnostics.csv`). Discreteness therefore accounts
  for about 0.12 of the 0.17 excess on test. The remaining excess, about 0.045 (0.968 against 0.922),
  comes from the model's distribution being wider or shifted relative to the outcomes. The level
  error in section 5.3 is one likely contributor. This was not separated further.
- **Randomized PIT check** (post hoc, fixed seed): the share of PIT values in the central 80%
  (0.10 to 0.90) is 0.871 on test and 0.837 on validation. A calibrated model gives 0.80. The PIT
  deciles are skewed on test: 0.080 in the lowest decile and 0.050 in the highest. So there is
  both over-width and skew.
- **The whole reliability curve is above the diagonal, not only the 80% point**
  (`results/c2_reliability_main.csv`, `figures/c2_reliability.png`). On the test window, a
  nominal 50% range contains 85% of outcomes, a nominal 80% range contains 97%, and a nominal
  90% range contains 99%. On validation the pattern is the same (nominal 50% gives 86%, nominal
  80% gives 96%).
- **The conformal correction computed on validation was zero, and the code does not floor it.**
  `conformal_q` in `src/c2_demand.py` returns the quantile of the scores
  max(lower bound - outcome, outcome - upper bound) at the stated level, with no lower limit.
  On validation, **65% of the 80% scores are exactly 0** (the outcome sits exactly on a bound),
  31% are below 0 and 4% are above 0. The 80% quantile therefore falls in the block of zeros, and
  the correction is 0. The 95% case is the same (60% of scores exactly 0). A method that narrows
  count intervals in smaller steps was not tried and is not part of the frozen protocol.
- **The lower bound of the 80% range is 0 on 96.9% of test rows (99.3% of validation rows).** The
  80% range is therefore effectively an upper bound on most rows.
- The 80% interval score is reported as the mean over station-hours, with 0.2 as the
  significance level used in its penalty (the usual interval score at 80%).

### 5.3 Why the MAE rule fails (what the checks show)

- **The primary model predicts too many rides on average.** The test-window average is 2.116
  rides per station-hour. The primary model's average prediction is 2.505, which is 18% too high.
  On the validation window the same check gives 1.226 predicted against 1.083 observed (13% too high).
  The gradient-boosting model shows the same level error (2.474 on test, 17% high).
  The forecast is close to the July to September 2021 to 2024 average of starts (2.505 against 2.521,
  `results/c2_mean_checks_main.csv`).
- **The 2025 summer was lower than the summers before it, and the decline started before 2025.**
  July to September starts per station-hour (297 stations, `results/c2_posthoc_trend.csv`):
  2.79 (2021), 2.54 (2022), 2.38 (2023), 2.38 (2024), 2.12 (2025). The model has no year or trend
  term, so its level is set by the pooled 2021 to 2024 summers. That is consistent with the 18%
  over-prediction on test. Within the test window, network starts in September 2025 were 0.80 of
  September 2024, against 0.93 in July and 0.94 in August (`results/c2_posthoc_trend.csv`). That drop is
  not explained and was not tested. Training from 2022 (R1) gives a lower test MAE than the main model
  (1.461 against 1.485, a point difference only; see section 5.5). **The cause of the decline was
  not tested.**
- **The NB over-predicts most at night on validation.** The ratio of the NB mean to observed starts
  by hour (`results/c2_posthoc_validation_hour_bias.csv`) is between 1.44 and 1.57 from 00:00 to
  03:00, and between 1.05 and 1.19 from 10:00 to 19:00. It is below 1 at 07:00 and 08:00 (0.96 and 0.94). The additive model has no station x hour-of-week interaction, while
  B2 has exactly that term. This is a measured gap in the model, not a tested cause of the MAE gap.
- **B2 has a lower MAE than the NB mean, and the gap is about the point forecast, not the
  distribution (post hoc).** MAE is smallest when the forecast is the median of the outcomes. For
  counts with many zeros, the median is below the mean. Using the NB distribution's own integer
  median as the point forecast gives:
  - test MAE 1.316 (against 1.485 for the NB mean and 1.330 for B2);
  - validation MAE 0.788 (against 0.909 for the NB mean and 1.159 for B2).

  So the integer median removes the test gap (about 1% below B2) and widens the validation
  advantage. Scaling the NB mean by 0.84 gives test MAE 1.381, so a lower level alone does not do it.
  These are post-hoc diagnostics (`results/c2_posthoc_median_check.csv`). **They are not a rule
  pass.** The rule was written for the model's forecast as the mean, and the frozen MAE stays 1.485.
- **B2 has the wrong level in each window.** B2 predicts 1.574 on validation (45% above the observed
  1.083) and 1.573 on test (26% below the observed 2.116). Its MAE therefore depends on where the
  window's level falls. MAE rewards low predictions for zero-heavy counts, so B2 looks better on test
  and worse on validation.
- **B1 (same hour last week) predicts the average correctly** (2.125 against 2.116), but it is
  less accurate on MAE and much worse on deviance (4.115).
- **The MAE ranking reversed between windows.** On validation (January to June 2025) the primary
  model's MAE was 0.909, better than B2 (1.159) and B1 (0.972). On test it was worse than B2. The
  ranking depends on the baseline's level in each window, so the window-to-window instability is
  mostly about B2's level (see the note above), not about the NB model alone.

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

- On validation, the gradient-boosting model was the best model on both MAE and deviance.
  The primary model was second. On validation, 300 boosting rounds were chosen over 100 for the
  secondary model, and the interval correction was set (it came out at zero).
- On the test window the order changed (section 5.1).
- The validation coverage of the uncorrected 80% range was 0.960 (0.958 to 0.963), and of the
  95% range was 0.992 (0.991 to 0.993). The validation window shows the same over-width as the
  test window.
- Paired comparisons on validation (post hoc, `results/c2_posthoc_paired_bootstrap.csv`): NB minus
  B2 is -0.250 (-0.305 to -0.193) on MAE, and NB minus B1 is -0.063 (-0.081 to -0.045). NB is
  better than both baselines on validation.

### 5.5 Robustness checks (DESIGN.md 6-C5) and paired weather comparisons

All checks use the same test window and the same rule. The table shows the test-window results
with the baseline each check was scored against (the test-selected B2).

| Check | What changed | NB MAE | Best baseline MAE (B2) | Change vs B2 | NB deviance | 80% coverage | Rule |
|---|---|---|---|---|---|---|---|
| Main | none | 1.485 | 1.330 | +11.6% (worse) | 1.772 | 0.968 | fail |
| R1 | training starts 2022-01-01 | 1.461 | 1.328 | +10.0% (worse) | 1.751 | 0.968 | fail |
| R2 | no weather features | 1.449 | 1.330 | +9.0% (worse) | 1.741 | 0.961 | fail |
| R3 | placebo weather (weather from 7 days earlier) | 1.445 | 1.330 | +8.7% (worse) | 1.738 | 0.961 | fail |
| R4 | only the 148 lowest-volume stations (half of 297, rounded down) | 1.048 | 0.931 | +12.5% (worse) | 1.471 | 0.967 | fail |
| R6 | GBM as the primary model (the GBM result from the main run; no separate refit) | 1.462 (GBM) | 1.330 | +9.9% (worse) | 1.757 | not applicable | fail |
| R7 | 80% interval checks; bootstrap over whole weeks (14 blocks, see below) | 1.485 | 1.330 | ratio 1.116 (95% interval 1.096 to 1.139) | - | 0.968 (0.964 to 0.971) | fail |
| R8 | 292 stations, excluding the 5 matched only by coordinates (post hoc, not in DESIGN 6-C5) | 1.489 | 1.335 | +11.5% (worse) | 1.767 | 0.967 | fail |
| R5 | drop the repeated fall-back hour | not run | - | - | - | - | the test window (July to September 2025) has no clock change, so this check cannot change the result |

Notes on the rows:

- **R7 has 14 blocks.** The test window is 92 days, which is 13 full weeks and one
  extra day, so the bootstrap resamples 14 blocks (the last one is a single day). Its interval is
  therefore rough and is not a reliable week-level interval.
- **Every variant is scored on the same test window.** The rule outcome is the same in every row.

**Paired weather comparisons (post hoc).** Each row is main minus the variant, with the same resampled
days for both. Positive means the main model is worse.

| Comparison | Validation (paired interval) | Test (paired interval) |
|---|---|---|
| Main minus R2 (no weather), MAE | -0.023 (-0.037 to -0.010) | +0.035 (0.022 to 0.049) |
| Main minus R3 (placebo weather), MAE | -0.024 (-0.038 to -0.011) | +0.039 (0.026 to 0.053) |

Source: `results/c2_posthoc_paired_bootstrap.csv`.

What the weather results say:

- **The weather effect changes sign between the two windows.** On validation, real weather helps
  (both comparisons are negative and their intervals exclude zero). On test, real weather hurts
  (both are positive and exclude zero). The earlier statement that weather adds no measurable skill
  rested on the test-window point estimates only and is not supported as a general claim.
- **The pre-registered failure criterion 6 is still triggered on test.** The placebo (R3, 1.445)
  matched or beat the real weather (1.485) on the locked test window, as DESIGN.md section 7 says.
  That is the test the design asked for, and it stays a failure.
- **The placebo is not a clean null.** The correlation between temperature and temperature one week
  earlier is 0.485 over the test window and 0.790 over training
  (`results/c2_posthoc_weather_lag_corr.csv`). The placebo still carries real weather information, most
  of all in training. So R3 tests whether the timing of weather matters, not whether weather is absent.
- **R3 did not converge.** Its fit reached the optimizer's iteration limit (lbfgs; see
  `results/c2_fit_R3.log`), so its numbers are less certain than the others.
- **The same pattern holds in the low-volume half of stations (R4).** The primary model's MAE is
  12.5% above the best baseline there, on the test-selected baseline.

**Multiplicity.** The test window was evaluated for the main model, GBM, R1, R2, R3, R4, R7 and R8,
and the post-hoc comparisons in this section and section 8 were also computed on it. No adjustment for
multiple looks is applied. The verdict is robust because every variant fails the same rule. The
variants are not independent evidence, and each one is a second look at the test window.

## 6. Results: capacity and queueing (C4, C6), model-based only

`src/c4_queueing.py` computes a steady-state probability of "no bike" or "no dock" for each
station-hour in the test window. It uses the frozen NB forecast of starts as the departure rate and
the training average of ride **ends** (same station and hour of week) as the arrival rate. Capacity is
the dock count from the 2026-10-29 station list. The probabilities come from a simple birth-death chain with states from 0 to C bikes, so they are a
model's view and not a check against observed inventory.

The earlier version of this section reported a network-level probability of 0.44 and 39% of
station-hours above 0.5. **Those headlines are withdrawn.** They came from comparing an all-months
arrival rate with a July to September departure forecast, a construction error. The corrected run
uses a July to September arrival rate.

**Corrected primary run** (`results/c4_variant_comparison.csv`):

- 289 of 297 stations have a capacity under the primary capacity method (8 excluded). The
  dock count for each station comes from its 2025 trip-file ID matched to the GBFS short name. The
  alternative station-name match (`results/station_map_300.csv`) gives 291 stations, and the two
  methods disagree for 16 analysis stations (`results/c4_capacity_source_check.csv`).
- Mean departure rate 2.506 rides per station-hour and mean arrival rate 2.505, so the ratio is
  0.999. The two rates balance over the test window.
- Mean predicted chance of being empty 0.213, full 0.146, empty or full 0.359.
- 161,519 of 638,112 station-hours (25.3%) have a predicted chance of empty or full above 0.5.
- Per test day, the count of station-hours above 0.5 ranges from 1,393 to 2,875
  (`results/c4_daily_flags_test.csv`).
- Capacity sensitivity (a counterfactual): raising every dock count by 20% changes the mean
  predicted chance of empty or full from 0.359 to 0.355 and the number of station-hours above 0.5
  by 5 (`results/c4_sensitivity_capacity.csv`). The result does not depend on capacity.

**Sensitivity runs** (the same forecast, different inputs):

| Variant | Arrival over departure | Mean P(empty or full) | Station-hours above 0.5 |
|---|---|---|---|
| Primary: July-Sept arrival, crosswalk capacity | 0.999 | 0.359 | 25.3% |
| All-months arrival, crosswalk capacity (the earlier construction error) | 0.623 | 0.438 | 39.0% |
| July-Sept arrival, station-map capacity | 1.000 | 0.359 | 25.3% |

The all-months row comes close to the earlier headline (0.439 and 39.2% in the first run, which
used the station-map capacity). It shows that the earlier numbers came from the arrival baseline, not
from the stations.

**What the top-50 list shows.** The 50 station-hours with the highest predicted chance of empty or
full (`results/c4_top50_station_hours.csv`) all have a training return rate below 0.05 rides per
hour. They come from four stations: KA1503000014 (23 of the 50), KA1503000071 (12), 13341 (12) and
TA1307000130 (3). They fall at 02:00 (24 of 50) and at 05:00 (26 of 50). The ranking therefore
reflects stations whose training return rate is near zero at those hours, not the forecast of
departures alone. The median training return rate across the 50 is 0.0 rides per hour, so the code's
0.01 rate floor sets the return rate for most of them, and their probabilities mostly reflect the
departure forecast against that floor. It is not a finding about where capacity binds.

- **Simulation check (code test only, not a result).** A simulated birth-death chain with four
  settings agrees with the closed-form probabilities to within 0.01 in absolute terms
  (`results/c4_simulation_check.csv`). This confirms the formula is coded correctly. It does not
  validate the forecast.
- **Steady-state assumption not tested.** The formula assumes the rates are constant for the hour.
  Over the test window the arrival and departure rates vary by hour and by day, so the steady state
  may not be reached within an hour. This is not tested here.
- **Pass rule not run.** The queueing rule in DESIGN.md 5.7 (Spearman correlation with observed
  empty or full frequency above 0.3, and a predicted-to-observed ratio between 0.5 and 2.0)
  needs the Phase B inventory data, which does not exist yet.
- **Truck counts (C6, model-based only).** The daily counts of station-hours with predicted chance
  above 0.5 are in `results/c4_daily_flags_test.csv`. They are not rebalancing estimates. They are
  reported only to show what the current model produces.

## 7. Failure report and rule table (DESIGN.md 5.7 and section 7)

| Rule or criterion | Number | Result |
|---|---|---|
| Demand MAE: primary at least 5% below the best baseline, test-selected B2 | 1.485 vs 1.330 (ratio 1.116, 95% interval 1.099 to 1.134) | **Fail** |
| Demand MAE, post-hoc comparator B1 (not the frozen choice) | 1.485 vs 1.600 (ratio 0.928, 95% interval 0.914 to 0.941) | would pass; reported for transparency |
| Demand coverage: 80% interval between 75% and 85% | 0.968 | **Fail** under either comparator |
| Event model, Brier score below both baselines (Phase B) | not available | **Not run** (no inventory data until Phase B) |
| Event model, calibration error below 0.05 (Phase B) | not available | **Not run** |
| Queueing model, Spearman above 0.3 and ratio 0.5 to 2.0 (Phase B) | not available | **Not run** |
| Failure criterion 1: data cannot be read on the run date | trip files, weather and station list all read | no failure |
| Failure criterion 2: Phase B snapshots below 80% | collection started 2026-12-14; daily counts in `results/phaseb_poll_coverage.csv` | **Not run**, not yet a failure. Test window 2027-02-15 to 2027-03-14 |
| Failure criterion 3: demand model fails its rule | 1.485 vs 1.330; coverage 0.968 | **Triggered** |
| Failure criterion 4: event model fails its rule | not run | not applicable yet |
| Failure criterion 5: queueing model fails its rule | not run | not applicable yet |
| Failure criterion 6: placebo weather matches real weather | test: placebo 1.445, real 1.485, no weather 1.449 | **Triggered** on test; validation shows the opposite sign (section 5.5) |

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
- C4 was rebuilt after a second look (section 6). The arrival baseline and capacity source changed, and the
  earlier headline numbers are withdrawn. The demand results are unchanged.
- The spring-forward lag defect (section 8) was found after test scoring. It is not corrected in the
  frozen predictions, because a fix would require a refit and a logged amendment.

**Stations excluded**

- Three legacy stations have no match in the 2025 station names and no station within 150 m
  (listed as "unmatched" in `results/c1_crosswalk_300.csv`). They are dropped from all models.
- Five stations are matched only by coordinates (`nearest_within_150m`). R8 shows that
  excluding them changes the NB MAE by 0.004.
- Twenty-four stations are flagged in `results/station_map_300.csv` as needing a hand check
  against the live feed. **They were not hand-checked** (a deviation from DESIGN.md 6-C1, logged in
  section 12). They are kept in the demand models and flagged in C4.

## 8. Limits

- **Operator.** This is a bike-share system. It says nothing about theme-park waits, and the
  repository name should be changed.
- **Phase B started late and has little data.** Collection started on 2026-12-14, not 2026-11-02.
  Empty and full stations are therefore unmeasured so far. Question 2 and the queueing pass rule are not answered.
- **The one-day requirement is not yet met.** Phase A's commits span about 70 minutes on 2026-10-30
  (01:26 to 02:35, local time). The requirement that the work could not be built in one day rests on
  Phase B, which started on 2026-12-14 and needs 13 weeks. Phase A alone does not show it.
- **Look-ahead.** Each forecast is a one-week-ahead setting with observed same-hour weather. A live
  forecast would not know the same-hour temperature, precipitation or wind in advance, and it would
  need a weather forecast instead. This favours the demand model, so the failure stands, but the
  result is not a live forecast.
- **Spring-forward lag defect (not corrected).** The 02:00 hour that does not exist is stored as zero
  starts and zero ends. The hour 168 hours later therefore gets a lag of zero, when the true value is
  unknown. This affects 4 training hours (1,188 station-hours) and 1 validation hour (297 station-hours,
  2025-03-16 02:00), and no test hour (`results/c2_posthoc_spring_forward_lag.csv`, see section 12). The
  README wording "excluded" applied only to fitting and scoring, not to the lag. The effect is small,
  but it is real, and a fix needs a refit.
- **No trend term.** The model's level is set by the 2021 to 2024 summers, and summer starts fell from
  2021 to 2023, were flat in 2024, and fell again in 2025 (section 5.3). The model cannot follow a trend.
- **No station x hour-of-week interaction in the NB model.** B2 has one. This is one measured reason
  for the NB over-prediction at night (section 5.3).
- **Blank station IDs.** About 6.5% to 23% of rides are dropped because they have no station
  (section 2). The demand numbers are for docked rides only.
- **Station ID change and ID drift.** The crosswalk was built from names and coordinates. A mismatch
  would move rides between stations without causing an error. Only the 5 coordinate matches carry that
  risk, and R8 shows little effect. Separately, 16 of the 300 numeric IDs carry more than one name in
  2021 to 2024 (section 2). The model treats each ID as one station, so those series can mix two
  physical stations. This was not tested station by station.
- **Station-level flags (post hoc, not tested).** No analysis station has zero starts in the test window.
  Eight stations have July to September 2025 starts below half of their July to September 2024 starts
  (`results/c2_posthoc_station_flags.csv`). The largest drops are 13022 Streeter Dr & Grand Ave (0.28, from
  30,716 to 8,546 starts) and TA1305000030 Clark St & Randolph St (0.002; 11 starts in the test window).
  TA1305000030 is matched by coordinates, so R8, which excludes coordinate matches, already leaves it out.
  The others below half are State St & 33rd St (0.26), Calumet Ave & 33rd St (0.22), Franklin St & Adams St
  (Temp) (0.24, coordinate-matched), MLK Jr Dr & 29th St (0.34), Rhodes Ave & 32nd St (0.37) and Morgan St &
  Polk St (0.499). These drops are not explained and were not tested.
- **Station-matching methods for capacity disagree for 16 stations** (section 6). The C4 result is
  model-based and sensitive to this choice (section 6 shows the sensitivity).
- **Model choices.** The primary model is fit as a Poisson mean with a method-of-moments dispersion. A
  joint negative binomial maximum likelihood fit was not run. The secondary model is scikit-learn's
  gradient boosting, not LightGBM, and it uses one-quarter of the training hours.
- **Discrete intervals.** Central 80% ranges for counts with a mean near one are conservative (section 5.2).
- **Drivers.** The only outside drivers are weather and federal holidays. School calendars,
  events and station-level maintenance are not included.
- **Summer only.** The locked test window is July to September 2025. Winter behaviour is not tested.
- **Return rate.** The queueing model uses a baseline (training average) return rate, not a fitted
  one. Capacity is the 2026-10-29 value, not the value in 2025.
- **Steady state.** The queueing formula assumes constant rates within each hour (section 6).
- **Calendar handling.** Trip files give clock times with no time zone. The spring-forward
  hour is excluded and the fall-back hour is combined. A UTC-based treatment is not possible
  from these files.
- **Level error.** The NB average is 13% high on validation and 18% high on test. Section 5.3 gives
  the decline by year. Why demand fell was not tested.
- **Multiplicity.** Several looks at the test window (section 5.5). No adjustment.
- **Weather.** The weather point in the saved file (41.862915, -87.64877) differs slightly from the
  point the script requests (41.8781, -87.6298) and from DESIGN.md section 2. The difference is logged
  in section 12.
- **Divvy licence.** The reading used in section 2 has not been re-checked against the current terms.

## 9. What did not work

- **The primary demand model did not beat the test-selected baseline on MAE.** On test MAE, NB lost to
  B2 (1.330) and to B3 (1.433), and beat B1 (1.600). On Poisson deviance, NB beat B1 (4.115) and B3
  (2.047) and was essentially tied with B2 (1.778). It beat B2 and B1 on validation. The claim that a
  station-by-hour-of-week average forecasts demand as well as the NB model is not supported on test.
- **The secondary model did not change the conclusion.** It was the best model on validation,
  but on test it was also worse than B2 on MAE.
- **The MAE comparison depends on the baseline chosen.** Against B2 the rule fails. Against B1, which
  was the validation winner among the baselines, the MAE leg would pass. The coverage leg fails either
  way.
- **Weather features did not add skill on test, and helped on validation.** The sign of the effect
  changes between the two windows (section 5.5).
- **The interval rule failed.** The 80% ranges were too wide across the whole reliability curve.
  Discreteness explains part of it, and the rest is spread and level. The conformal step could not
  narrow them: its correction was zero because most scores tie at zero.
- **The queueing results are model-based only.** The first run mixed seasons and was wrong. The
  corrected run is balanced, but its probabilities have not been checked against observed inventory,
  and the top-50 list is driven by near-zero return rates.
- **The first full secondary-model fit was too slow under memory pressure** and was redone on a subsample.

## 10. How to reproduce

Run from the repository root, in this order. Python 3.9.6 with the versions in `requirements.txt` was
used for the results (DESIGN.md mentions 3.11; the results are from 3.9.6).

```
python3 data/download_divvy_trips.py          # trip zips into data/raw/divvy/ (default 202101 to 202510)
python3 data/download_weather.py              # weather JSON into data/raw/weather/
python3 src/station_set.py                    # 300-station set; also fetches the live GBFS station list
                                              #   (for the pinned capacities, the 2026-10-29 file must be present:
                                              #    data/raw/gbfs/station_information_2026-10-29.json)
python3 src/holidays_flags.py                 # holiday flags into data/interim/
python3 src/data_checks.py                    # trip-file checks (results/data_checks_*.csv)
python3 src/data_inventory.py                 # trip-file inventory (results/data_inventory_*.csv)
python3 src/weather_summary.py                # weather summary (results/weather_summary.csv)
python3 src/c1_pipeline.py                    # crosswalk, monthly counts, ID check, hourly counts
python3 src/c1_crosswalk_gap.py               # July to September 2025 starts under the name and ID rules (check)
python3 src/station_map.py                    # GBFS match and hand-check flags (results/station_map_300.csv)
python3 src/c2_demand.py build                # station-hour arrays
python3 src/c2_demand.py fit --variant main   # fit and freeze validation settings (about 3.5 minutes on the 2026-10-30 re-run; peak memory footprint 6.8 GB)
python3 src/c2_demand.py score --variant main # test window (run once; this rewrites the frozen test files)
python3 src/c2_frozen_checks.py               # bootstrap for every metric, mean checks, reliability (no refit)
python3 src/c2_demand.py fit --variant R1     # robustness refits (R2, R3, R4 likewise)
python3 src/c2_demand.py score --variant R1   # robustness scores (R2, R3, R4, R7, R8 likewise)
python3 src/c2_posthoc_checks.py              # paired comparisons and diagnostics (post hoc, no refit)
python3 src/c4_queueing.py                    # queueing ranking (model-based, not validated)
Rscript figures/R/fig_data_monthly.R          # data figure
Rscript figures/R/fig_c2_test.R               # test figure
Rscript figures/R/fig_c2_reliability.R        # reliability figure
```

**Memory and time.** The original run was on an 8 GB machine, and its arrays and fit were written
between 00:56 and 01:25 on 2026-10-30, under load from other jobs. A fresh clone re-run on 2026-10-30
(steps above, run in order, with the raw files copied in and checked against their manifests) took
about 3.5 minutes (206 s) for `fit --variant main`. From macOS `/usr/bin/time -l`, the maximum resident set size was 1.6 GB and the peak memory footprint was 6.8 GB. The footprint is the figure to plan for, because it includes compressed and swapped pages. Its predictions file
(`data/interim/c2_preds_main.npz`, gitignored) is byte-identical to the original, with sha256
`db3f0b005fc1b8588e8a88a6f3addeea4d8448fafd3708aef4466b439d0b87f7` as listed in
`results/c2_posthoc_provenance.csv`. The rest of the chain also reproduced byte for byte: `score`, the frozen
checks, the R1 to R4 fits and scores, R7, R8, the post-hoc checks, the C4 queueing run and the three R figures.
The only differences were the `gbfs_retrieval_date` field in `results/station_gbfs_match.csv` (see below) and
the `mtime` values in `results/c2_posthoc_provenance.csv`. Two steps need the network: the Divvy and weather
downloads, and the GBFS station list in `src/station_set.py`.

**Known reproduction caveats.**
- `src/station_set.py` fetches the GBFS station list for the day it runs and saves it under that date. Its
  counts were the same on 2026-10-30 as on 2026-10-29, but the `gbfs_retrieval_date` field changes.
- `data/download_weather.py` always downloads again and overwrites the file. A new download has the same hourly
  values, but a different file hash, because the API adds a `generationtime_ms` field. The pinned file above
  is the reference for the checksum.
- The Divvy download script skips files whose size matches the manifest. The re-download path for changed files
  was not exercised in the re-run.

## 11. Figures

- `figures/c2_test_mae.png`: MAE by model on the test window, with bootstrap intervals for NB and B2.
- `figures/c2_coverage_by_hour.png`: share of test outcomes inside the 80% range, by hour of day.
- `figures/c2_reliability.png`: nominal interval level against the share of outcomes inside it, on the
  test and validation windows, with bootstrap intervals.
- `figures/data_monthly_rides.png`: rides per monthly file and the blank-station share (data check).

## 12. Status summary and open items

| Phase | Status |
|---|---|
| C1 data pipeline and crosswalk | done |
| C2 demand (Phase A) | done; locked test window scored once; rules fail; bootstrap for all metrics, validation table, reliability, paired comparisons and diagnostics added from frozen predictions |
| C3 event models (Phase B) | not started; collection started 2026-12-14 (pre-registered 2026-11-02), window to 2027-03-14 |
| C4 queueing | rebuilt after a second look (July to September arrival rate, crosswalk capacity); model-based only; pass rule not run |
| C5 robustness R1 to R8 | run (R5 not applicable to this window); R3 did not converge; R8 is post hoc |
| C6 truck workload | model-based counts only; observed comparison not run |
| C7 failure report | this section and section 7 |

**Open items for Jessie (not changed in this pass):**

1. **Repository name.** Renamed to `bikeshare-capacity-forecasting` before publishing (2026-10-31).
2. **Spring-forward lag defect.** Fixing it changes the lag feature, so the main model and R1 to R4 need a
   refit and a logged amendment to DESIGN.md. The effect is small. Not done.
3. **Divvy licence** re-checked 2026-10-31 (see section 2). **ThemeParks.wiki statements** in DESIGN.md were not re-checked against the live terms.
4. **Commit attribution.** Earlier commits carry a `Co-Authored-By: Claude Haiku 5.5` line; later commits use Sonnet 5.5.
5. **Crosswalk count difference.** Closed for the name rule: it matches the frozen arrays exactly. The ID rule
   captures more July to September 2025 starts (section 2) and was not used. Whether the 28,833 ID-only starts
   are real rides at the same stations was not checked.
6. **24 hand checks.** The station-map flags have not been checked by hand against the live feed.
7. **Capacity method for 16 stations.** The two capacity matches disagree; the primary uses the crosswalk ID.
   A hand check would settle it.
8. **Phase B.** Collection started on 2026-12-14, six weeks late (DESIGN.md section 12). Keep the poller
   running to 2027-03-14 23:59 and check `results/phaseb_poll_coverage.csv`, then run C3 and the observed
   parts of C4 and C6.
