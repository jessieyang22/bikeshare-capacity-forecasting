# Design: themepark-wait-time-forecasting

Status: design v1, written 2026-10-29. All data-access checks below were run on 2026-10-29 or 2026-10-30 (UTC). No forecasting results exist yet. Any change to the protocol in section 5 after the first result is produced must be logged in section 12 with the date and reason.

## 0. Operator choice: a bike-share system, not a theme park

The project was scoped as a theme-park wait-time study. The theme-park sources were checked and do not qualify today:

- **Queue-Times (queue-times.com).** The real-time API is free and documented (`https://queue-times.com/parks/{id}/queue_times.json`, updated every 5 minutes, attribution required). The About page says the database goes back to 2014, but no public history endpoint exists. Guessed paths (`/parks/1/history.json`, `/parks/1/calendar.json`, `/pages/api/history`) returned 404 or 406. No terms-of-service page was found (`/pages/terms`, `/pages/tos`, `/pages/terms-of-service` all 404). Redistribution rights are therefore unknown. The privacy page exists but says nothing about data licensing.
- **ThemeParks.wiki (api.themeparks.wiki/v1).** Live data is free. Its terms (`https://themeparks.wiki/terms`, read in full on 2026-10-29) say the historical archive is a paid product, that the free tier does not include deep history, and that persistent standalone copies or mirrors of the dataset may not be redistributed. Forward-recording from the live feed is allowed only for "your own product," and the terms say derived analysis is fine if no feed-like part of the data can be extracted from what is published. A public repository that holds recorded wait times would be redistribution under these terms. Free live polling would also start today, so there would be only days of history at the evaluation date.

Result: no theme-park source gives both long public history and clear permission to publish a derived study in a public repo. The fallback the task allows is a smaller operator with public operational data. **The chosen operator is Divvy (Chicago bike share, operated by Lyft Bikes and Scooters, LLC).** Its trip history goes back to 2013, its live station feed is public, and its license permits use as source material in non-commercial analyses. The bike-share setting is close to the Disney-style problem: demand arrives in peaks, each station has a fixed capacity, and an operator decides where to add staff or trucks. Here, "wait" becomes "a rider finds no bike" or "a rider finds no free dock."

The repo slug was specified as `themepark-wait-time-forecasting`. The data is not theme-park data. The slug should be renamed (for example `bikeshare-capacity-forecasting`) before the repo is published, or kept with a clear note in the README. This is a decision for Jessie.

## 1. Research questions

Primary:

1. **Demand:** How well can a probabilistic model forecast the number of bike rides that start at each high-volume Divvy station in each hour, using past rides, weather, and holiday calendars? Does the model's 80% interval contain about 80% of held-out outcomes?
2. **Capacity:** For each station, how often is the station empty (no bike available) or full (no free dock), and can a forecast of "empty or full within the next 2 hours" beat simple baselines when it is scored on real inventory data?
3. **Where capacity binds:** Using a queueing model fed by the demand forecasts, which stations and hours have the highest predicted chance of an empty or full station, and does that prediction match what the live feed later records?

Secondary (implications for staffing):

4. How many station-hours per day would need a rebalancing truck visit if a station is flagged when its predicted chance of being empty or full exceeds a stated threshold? This is a model-based count and is labelled as such in the results.

Null results are acceptable. The write-up must say so plainly if any primary question fails.

## 2. Data

| Source | What it is | URL | Size | Access check (run) | License / terms |
|---|---|---|---|---|---|
| Divvy trip history (monthly CSV zips) | One row per ride: start and end time, start and end station ID, rideable type, member or casual | `https://divvy-tripdata.s3.amazonaws.com/` (index: `https://divvybikes.com/system-data`) | 97 files listed, about 1.91 GB total zipped. The 202509 zip is 26.2 MB and holds a 142.7 MB CSV. | Bucket listing returned all 97 keys (not truncated). Sept 2025 zip downloaded, CSV header read. Files go back to 2013 (`Divvy_Stations_Trips_2013.zip`); monthly files run 202004 to 202609. | Divvy Data License Agreement (`https://divvybikes.com/data-license-agreement`): royalty-free, non-exclusive use, analysis and modification allowed. Hosting or selling the data as a stand-alone dataset is prohibited. Use as source material in non-commercial analyses or reports is allowed. Use of "data mining or other extraction methods in connection with Bikeshare's website" is prohibited. Trip files are therefore downloaded by script and never committed. |
| Divvy live station feed (GBFS) | Station status: bikes available, docks available, disabled counts, renting and returning flags. Station information: capacity, location. | `https://gbfs.divvybikes.com/gbfs/en/station_status.json`, `.../station_information.json`, index at `.../gbfs/gbfs.json` | Status response about 0.76 MB, 2,077 stations at the first check (last_updated 1793328811). | Both endpoints returned 200. `capacity` field is present in station_information. | Same license. The GBFS feed is the interface Divvy names for live data ("You can get live station info on our station GBFS JSON feed"). The project polls it at most every 5 minutes. No website scraping. |
| Open-Meteo historical weather | Hourly temperature, precipitation, wind, for Chicago (41.88, -87.63) | `https://archive-api.open-meteo.com/v1/archive` | Not measured yet (hourly values for one point; the download script records the size) | Query for 2024-07-01 to 2024-07-02 returned hourly values. A 2013-04-01 query also returned 200. | Free for non-commercial use, CC BY 4.0 data license, rate limits 10,000 calls per day. Attribution goes in the README. Non-commercial research use fits. |
| US federal holidays | Holiday flags | Computed in code with the `holidays` Python package (MIT license) | Not applicable | No network needed | Open source. Chicago school calendars are not used (see limits). |

Fallback sources if Divvy fails a check during the build: Capital Bikeshare (Washington, DC). Its GBFS station status (`https://gbfs.capitalbikeshare.com/gbfs/en/station_status.json`) returned 200 and listed 873 stations. Its trip history is under the same type of license. Its S3 index was not confirmed, so it is a fallback only.

Data handling rules:

- `data/raw/` and `data/interim/` are listed in `.gitignore`. Nothing in them is committed. The raw trip CSVs and the GBFS snapshot archive stay on Jessie's machine.
- Only derived tables and results go in `results/`. Each committed file must be under 5 MB. Any file over 5 MB stays out of git.
- Each download script saves a checksum and the server's `Last-Modified` value next to the file, so the data version can be stated in the write-up.

## 3. Time frame and timezone

- All timestamps are converted to `America/Chicago`. Hours are built on local time. DST days (23-hour and 25-hour days) are handled explicitly, and a robustness check counts hours on those days.
- Trips that start in one hour and end in another are counted at the start hour for demand.
- Trips shorter than 60 seconds are dropped. Divvy's own processing already removes these, so they are checked for, not assumed away.

## 4. Two phases

**Phase A (historical, runnable as soon as the download is done).** Uses trip history to forecast demand. This phase can give a real out-of-sample demand result. It cannot measure empty or full stations, because the trip files do not record inventory.

**Phase B (prospective, requires time to pass).** Records GBFS station status every 5 minutes from a fixed start date. This is the only source of real inventory outcomes (empty and full). The result cannot be produced until enough snapshots exist. It is the step that cannot be finished in one day.

## 5. Evaluation protocol (fixed before any result)

### 5.1 Station set

The high-volume set is fixed now and is computed from training data only: the 300 stations with the most ride starts from 2021-01-01 to 2024-12-31. The same 300 stations are used in every later phase and check. Phase B uses stations in this set that are present in the GBFS feed.

### 5.2 Phase A time splits

| Split | Dates (Chicago time) | Use |
|---|---|---|
| Train | 2021-01-01 to 2024-12-31 | Fit models |
| Validation | 2025-01-01 to 2025-06-30 | Choose the one allowed setting for each model (listed in 5.4) and set the interval calibration |
| Test (locked) | 2025-07-01 to 2025-09-30 | Scored once, for the headline result |

2020 is excluded from training because of pandemic-era disruption to ridership.

The test period is locked. It is opened once. Any second look at the test period is reported as a second look.

### 5.3 Phase B time splits

| Split | Dates (Chicago time) | Use |
|---|---|---|
| Collection | 2026-11-02 00:00 to 2027-01-31 23:59 | Poll GBFS every 5 minutes |
| Train | 2026-11-02 to 2027-01-03 | Fit the event models |
| Test (locked) | 2027-01-04 to 2027-01-31 | Scored once |

The test window is in winter, when demand is low. Empty or full events may be rare in winter. If the number of test events is too small to score, Phase B reports that and gives the count. It does not widen the window without logging a change in section 12.

If fewer than 80% of expected 5-minute polls are recorded in a day, the day is marked missing. If more than 20% of days in the test window are missing, Phase B is reported as incomplete.

Amended 2026-12-14: collection started late, so every date in the table above moved by 42 days. The new dates are in section 12.

### 5.4 Models (fixed)

Demand (Phase A), primary model: **negative binomial regression** of hourly ride starts per station. Predictors: station fixed effect, hour-of-day by day-of-week, a month term, holiday flag, temperature (linear and squared), precipitation, wind speed, and lagged demand from the same hour one week earlier. The dispersion parameter is estimated on training data.

Demand, secondary model: **LightGBM with a Poisson objective** on the same predictors. It is included to test whether a more flexible model changes the conclusion.

Demand intervals: from the negative binomial predictive distribution (80% and 95% central intervals). Coverage is also checked after conformal correction on the validation period.

Event probabilities (Phase B): **logistic regression** for the probability that a station is empty or full in the next 2 hours. Predictors: current bikes and docks available, time-of-day, day-of-week, holiday flag, weather forecast values from Open-Meteo, and station capacity. A gradient-boosted classifier is the secondary model.

Queueing model (Component C4): described in section 6.

### 5.5 Baselines (fixed)

- **Demand:** (i) same hour last week; (ii) station-by-hour-of-week mean over training; (iii) a single citywide hourly profile scaled by station share.
- **Events:** (i) climatology: the station's historical event rate for the same hour of week; (ii) persistence: "the event happens in the next 2 hours if the station is already empty or full now."

### 5.6 Metrics (fixed)

- Demand: mean absolute error (MAE), Poisson deviance, mean interval score for the 80% interval, and empirical coverage of the 80% and 95% intervals.
- Events: Brier score, log loss, area under the ROC curve, expected calibration error with 10 equal-width bins, and a reliability diagram.
- All metrics are reported with a 95% block-bootstrap interval, resampling whole days, 2,000 resamples.

### 5.7 Decision rules (fixed)

- **Demand model passes** if its MAE on the Phase A test period is at least 5% lower than the best baseline, and the 80% interval covers between 75% and 85% of test outcomes.
- **Event model passes** if its Brier score is lower than both baselines in the Phase B test window, and its calibration error is below 0.05.
- **Queueing model passes** if, across the top 50 flagged stations, the predicted probability of an empty or full station is positively correlated with the observed frequency (Spearman rho above 0.3) and the median ratio of predicted to observed frequency is between 0.5 and 2.0.

A result that does not meet a rule is reported as a failure, with the number.

## 6. Analysis components

Each component produces its own result file in `results/`, with a plain-English note.

**C1. Data pipeline and reconciliation.** Parse trip CSVs. Map station IDs to GBFS station IDs (the two feeds use different ID schemes, so a mapping table is built from station names and coordinates and checked by hand for the top 300 stations). Clean GBFS snapshots (missing polls, duplicated timestamps, stations with `is_installed = 0`). Build the hourly demand panel and the 5-minute inventory panel. Output: row counts and missing-data rates per month. Checks: row counts per month, share of rows with blank station IDs, and a count of rides under 60 seconds.

**C2. Probabilistic demand forecasting (Phase A).** Fit the negative binomial and LightGBM models on the training period. Choose the validation-period setting for each. Score on the locked test period against the baselines. Output: MAE table, coverage table, reliability plot.

**C3. Empty and full event forecasting (Phase B).** Using the prospective GBFS data, label each station-5-minute row as empty, full, or neither. Fit the logistic and gradient-boosted models on the training window. Score on the test window with the decision rules in 5.7. Output: Brier, log loss, AUC, calibration, reliability plot per model and per station group.

**C4. Queueing model for where capacity binds.** Each station is modeled as a finite-capacity birth-death process on the number of bikes at the station, from 0 to the station capacity `C`. Rides out of the station are deaths at rate `lambda_out(t)`. Returns are births at rate `lambda_in(t)`. The forecast rates come from C2 (demand) and from the return forecast in C2.

Two calculations are run:

- **Steady-state version (Phase A).** Rates are held constant within each hour. The stationary distribution is solved for each station-hour. The predicted probability of "no bike" is the stationary probability of state 0. The predicted probability of "no dock" is the stationary probability of state `C`. Because the inventory is unknown in Phase A, this is an approximation, and the write-up says so.
- **Transient version (Phase B).** The starting state is the observed bike count at the forecast origin. The transient distribution over the next 2 hours is computed with the matrix exponential of the generator. This is compared against the event outcomes in C3.

Output: a ranked list of station-hours by predicted empty-or-full probability, with the test in 5.7. A sensitivity table shows how the predicted rates change when `C` is increased by 10% or 20% (a model-based counterfactual, labelled as such).

Labelling: anything in C4 that uses the queueing model on real data is an analysis method layered on real data. It is not a simulation of new data. A Monte Carlo check (simulate the birth-death chain and compare with the matrix exponential) is included to test the code. Its outputs are labelled "simulation check" and are never reported as a result.

**C5. Robustness checks.** Each check reruns C2 and C3 with one change, and is reported next to the main result.

- R1: training starts 2022-01-01 instead of 2021-01-01.
- R2: weather features removed.
- R3: placebo weather (weather shifted by 7 days). If this performs about as well as the real weather, the weather features are not carrying real signal.
- R4: only the bottom half of stations by volume.
- R5: DST days handled by dropping the transition hour, compared with keeping it.
- R6: the LightGBM secondary model in place of the negative binomial primary model.
- R7: block bootstrap over weeks, not days, for the intervals.

**C6. Rebalancing workload (model-based).** For each day in the Phase A test period, count the station-hours where the C4 predicted empty-or-full probability exceeds 0.5. Compare this with the count of station-hours where the Phase B observed event rate in the same hours was high. Report the number of truck visits implied by the threshold, with the assumption stated (one visit per flagged station-hour, no route optimization). This component is a planning estimate, not a measured result.

**C7. Failure report.** A section of the write-up lists every decision rule in 5.7, whether it passed, the number, and what would have to change for it to pass. It also lists any run that was stopped, any station excluded, and any data gap.

## 7. Failure criteria

The project is reported as a failure, and the README says so, if any of these happen:

1. The Divvy trip files or GBFS feed cannot be read by the download scripts on the final run date.
2. Phase B has fewer than 80% of expected snapshots (see 5.3). Phase B is then reported as incomplete, and no event-model result is claimed.
3. The demand model fails its rule in 5.7 on the locked test period.
4. The event model fails its rule in 5.7 on the Phase B test window.
5. The queueing model fails its rule in 5.7.
6. Placebo weather (R3) matches real weather within a small margin. The write-up then says the weather features add no measurable skill.

Any of these is an acceptable outcome. None is hidden.

## 8. Why this is hard to reproduce in a day

- **Time that cannot be compressed.** Phase B needs real inventory snapshots. The GBFS feed only records what it shows now. Polling every 5 minutes for 13 weeks cannot be done faster by better code. The first Phase B result is at least 13 weeks after the start date.
- **Messy inputs that need checks.** Trip files have rows with blank station IDs (for example, the 202509 sample has rides with empty start and end station names and IDs). Station IDs differ between the trip files and the GBFS feed, so a mapping has to be built and checked by hand. Ride counts change when stations are added or removed.
- **Honest interval calibration needs held-out time.** Interval coverage cannot be checked on the data used to fit the model. The validation split is needed to set calibration, and the test split is needed to score it, with both kept apart over several months.
- **A queueing analysis needs inventory that the trip data does not contain.** The trip files show movement only, not the bikes present at each station. That is why Phase B exists. Phase A only gives a steady-state approximation, and the write-up has to keep the two apart.
- **Robustness and failure reporting add real work.** Seven robustness checks, a placebo weather test, block bootstraps, DST handling, and a station-level breakdown each take separate code and separate reruns.
- **The license constrains the output.** The repo cannot publish the raw data. Every result has to be reproducible from scripts that download the data again, not from committed copies.

## 9. Repo layout

```
themepark-wait-time-forecasting/      (rename recommended, see section 0)
  DESIGN.md                           this file
  README.md                           write-up: question, data, method, results, limits, failures
  .gitignore                          data/raw, data/interim, any file over 5 MB
  data/
    download_divvy_trips.py           downloads monthly zips listed in the bucket index
    download_gbfs_snapshots.py        polls station_status every 5 minutes (cron or loop), writes snapshots
    download_weather.py               Open-Meteo archive for Chicago
    README_data.md                    what each file is, checksums, retrieval dates
  src/
    c1_pipeline.py                    parsing, station mapping, cleaning
    c2_demand.py                      negative binomial and LightGBM demand models
    c3_events.py                      empty or full event models (Phase B)
    c4_queueing.py                    birth-death queueing model, steady-state and transient
    c5_robustness.py                  R1 to R7
    c6_rebalancing.py                 model-based truck workload
    holidays_flags.py                 federal holiday flags
  results/
    *.csv, *.json                     derived tables only, each under 5 MB
    figures/                          R figures (see below)
  figures/R/                          R scripts for the final figures
```

Figures: final figures are made in R, following the repo's plotting preference. Python does the modeling. R reads the CSVs in `results/` and writes PNGs.

Dependencies: Python 3.11 with pandas, numpy, statsmodels, lightgbm, scikit-learn, scipy, holidays, requests. R 4.x with ggplot2 and readr.

## 10. Plain-English explanation of each step (for the write-up)

The README must explain each step in plain English, with no analogies or metaphors. The steps:

1. Download the trip files. Each file is one month of rides.
2. Read every ride and count how many rides start at each station in each hour.
3. Download the weather for the same hours.
4. Train a model that predicts the number of rides for each station and hour, using the past. The model also gives a range of likely values, not one number.
5. Check whether the ranges are honest: over many hours, about 80% of real outcomes should fall inside the 80% range.
6. Record the live bike counts at each station every 5 minutes for several months. This is the only way to measure empty and full stations.
7. Train a model that predicts the chance a station will be empty or full in the next 2 hours.
8. Use the ride forecasts as inputs to a queue model. The queue model treats each station as having a fixed dock count, from 0 to a set capacity. Bikes leave at the forecast rate and return at the observed-average rate. It works out the chance that the station is empty or full at each hour.
9. Compare those chances with what the live data later shows.
10. Estimate how many truck visits would be needed if the rule were applied across the city. This last number is a planning estimate.

## 11. Limits

- The operator is a bike share, not a theme park. The results say nothing about theme-park crowds.
- Trip files do not record inventory. Phase A cannot test empty or full stations.
- Phase B covers winter. Winter results may not carry over to summer.
- Divvy's trip data includes only rides, not the reasons for them. Weather is the only external driver, plus holidays. School calendars are not used.
- The queue model assumes arrivals and returns are independent and that rates are constant within an hour. Both assumptions are violated to some degree. The reliability and calibration checks show how much.
- Station-level results rest on 300 stations. They do not cover the whole network.
- Phase B uses weather from the Open-Meteo archive (observed values) for both training and test hours. Real-time forecast values were not checked for availability, so the design does not claim that the model can run on forecasts only. If the forecast-only version is needed, it is a separate check and is logged in section 12.

## 12. Change log

| Date | Change | Reason |
|---|---|---|
| 2026-10-29 | Design v1 written. Operator set to Divvy after theme-park sources were checked. | Theme-park sources lack public history and their terms bar redistribution. |
| 2026-10-30 | Divvy changed station IDs in June 2025 (numeric IDs such as 13022 became CHI-format IDs such as CHI00285). The 2025-06 to 2025-10 files use CHI IDs only. | Found while running C1. Without a crosswalk the locked test window would have zero rides for most of the 300 stations. Crosswalk built from station name (292 exact), then nearest station within 150 m (5), 3 unmatched and dropped. Final analysis set is 297 stations, not 300. Logged here before any test result. Crosswalk: results/c1_crosswalk_300.csv. |
| 2026-10-30 | Trip rows with a blank station ID or name are dropped (about 22% of rides in 2025). Rides under 60 seconds dropped (621,358 rows across all months). | Design section 3. The blank-station share is high and is reported as a limit. |
| 2026-10-30 | Hours are Chicago wall-clock hours from the trip files (naive). The nonexistent spring-forward hour (5 hours, 02:00) is excluded from fitting and scoring. The fall-back repeated 01:00 hour (4 hours) is kept as one combined bin. R5 (dropping the transition bin) is not run on the test window because no DST change falls between 2025-07-01 and 2025-09-30. | Trip files carry local time with no zone, so UTC conversion is not possible for them. The spring-forward hour would otherwise be a false zero. |
| 2026-10-30 | NB primary model: the mean is fit as a Poisson regression on a sparse one-hot design (scipy/sklearn), and the NB size parameter alpha is estimated by the method of moments on training residuals. A joint NB maximum likelihood fit on about 10 million rows was not run (memory). | Design 5.4 says NB regression. Dense statsmodels GLM needs far more memory than the machine has (8.6 GB, under load). |
| 2026-10-30 | Secondary model: sklearn HistGradientBoostingRegressor with a Poisson loss, trained on every 4th training hour (about 2.6 million rows), in place of LightGBM. Rounds chosen on validation from {100, 300}. | LightGBM is not installed. The first full-data run did not finish in memory. Logged before any test scoring. |
| 2026-10-30 | Interval calibration: split-conformal (CQR-style) correction of the NB 80% and 95% intervals, with the correction quantile computed on the validation window only. | Design 5.4 names a conformal correction. The method is recorded here. |
| 2026-10-30 | C4 return rate lambda_in is the training-period mean of ride ENDS by station and hour of week (a baseline), not a fitted return model. Capacity is taken from the 2026-10-29 GBFS snapshot. | A fitted return model was not built in this pass. The capacity is not the 2025 value; this is a stated limit. |
| 2026-10-30 | Phase B (GBFS status polling) has not started. Collection starts 2026-11-02 (design 5.3). C3, the transient part of C4, and the observed part of C6 are not run. | Date is before the collection start. No snapshots exist yet. |
| 2026-10-30 | Locked test window (2025-07-01 to 2025-09-30) scored once for the main variant after the freeze commit 1f51ea7. Result: demand MAE rule fails (NB 1.485 vs best baseline B2 1.330, ratio 1.116); 80% coverage rule fails (0.968). | Pre-registered protocol section 5.7. |
| 2026-10-30 | Robustness refits R1, R2, R3, R4 and score-only checks R7 (week bootstrap), R8 (excluding 5 coordinate-matched stations) run after the main score. R4 uses the bottom 148 stations (floor of 297 / 2), not 150. R5 not applicable: no clock change in the test window. R6 is the GBM result from the main run. | Design 6-C5 lists the checks; R4 rounding was not specified in the design. |
| 2026-10-30 | Post-hoc second look (not run): an alpha-scaling interval calibration tuned on validation was considered and not run. The frozen CQR result (correction 0.000) is the only interval result reported. | Recorded so that any later calibration fix is shown as a second look. |
| 2026-10-30 | C4 queueing (steady state) run. Arrival rates (training mean of ends) and departure rates (NB forecast of starts) differ by a ratio of 1.60 across the network, so predicted empty or full probabilities are not usable. Pass rule not run (needs Phase B). | Recorded as a limit. The output is not a result. |
| 2026-10-30 | Training window for the main variant is 2021-01-08 to 2024-12-31, not 2021-01-01 as section 5.2 states. The first week (2021-01-01 to 2021-01-07) is used only to build the one-week lag. | The window was set in the freeze commit 1f51ea7 (results/c2_frozen_settings.json) before any test scoring. This row records it; it was not logged at the time. |
| 2026-10-30 | Completing protocol outputs from the frozen predictions, with no model, setting or decision changed: day-block bootstrap intervals for MAE and mean Poisson deviance of every model, and for the 80% and 95% interval scores (section 5.6); coverage-versus-nominal table and reliability figure (section 6-C2); validation summary table with all five models; mean checks; validation coverage and conformal-score ties. Script: src/c2_frozen_checks.py. Results: results/c2_bootstrap_all_metrics_main.csv, c2_mean_checks_main.csv, c2_validation_checks_main.csv, c2_reliability_main.csv. Figure: figures/c2_reliability.png (R script figures/R/fig_c2_reliability.R). | Section 5.6 and 6-C2 required these outputs. The baseline predictions were rebuilt from the arrays and match the saved predictions, and the NB MAE interval is reproduced exactly from the existing bootstrap file. The reliability table is descriptive and was produced after the test window was scored; it is not a new test of the rules. |
| 2026-10-30 | Code comment and docstring for R4 corrected from 150 to 148 stations. | The computed subset was always S // 2 = 148 (see the row above on R4 rounding). No computed result changes. |
| 2026-10-30 | Plain-English wording in section 10 step 8 changed to remove a metaphor ("holding area"). | Jessie's no-analogies rule for the write-up. No protocol content changed. |
| 2026-10-30 | Explanation of the zero conformal correction: src/c2_demand.py conformal_q does not floor the value. On validation, 65% of the 80% conformal scores and 60% of the 95% scores are exactly 0, so the 80% and 95% quantiles fall at 0. The correction was not forced to zero. | Written up after the check in src/c2_frozen_checks.py. The frozen result (correction 0.000) stands. |
| 2026-10-30 | Explanation of the queueing mismatch (C4): arrival rate is the 2021-2024 all-season average of ends; departure rate is the NB forecast for July to September 2025. Observed starts average 2.116 in the test window against 1.574 in training. The arrival and training-start averages were checked to be different values (1.567, 1.564, 1.574), not one shared number. Decomposition (all 297 stations, exact product): season factor 1.612 (July to September 2021 to 2024 starts 2.521 over the all-months ends average 1.564), 2025 level factor 0.839, NB over-prediction factor 1.184. Rows are in results/c2_mean_checks_main.csv. | Recorded in the README (section 6). The C4 result stays not usable. |
| 2026-10-30 | Review fixes, no frozen result changed. Added src/c2_posthoc_checks.py, which reads only the saved predictions and writes results/c2_posthoc_*.csv: paired day-block bootstrap of MAE differences, interval diagnostics, post-hoc integer-median and scaled-mean checks, trend, validation hour bias, spring-forward lag count, weather lag correlation, ID drift summary, and file hashes. Frozen files (results/c2_test_metrics_main.csv, c2_rule_check_main.json, c2_bootstrap_main.csv, c2_frozen_settings.json, data/interim/c2_preds_*.npz) were not rewritten. | Post-hoc second look requested in review. Every output is labelled post-hoc in the README and none is a rule pass. |
| 2026-10-30 | Timeline of the freeze, from file timestamps and git (local time, UTC-4). results/c2_frozen_settings.json was written 01:25:24 and data/interim/c2_preds_main.npz 01:25:27, both before the freeze commit 1f51ea7 at 01:26:10. The npz already holds the test-window arrays (test_y, test_mu_nb, test_b1, test_b2, test_b3); the fit log prints validation only. results/c2_test_metrics_main.csv and c2_rule_check_main.json were written 01:26:18, eight seconds after the freeze. The R1 to R4 predictions were written after the freeze (01:30 to 01:42). The C1 crosswalk (2025-06 to 2025-10 station names and coordinates) was built before the freeze. The change-log entry dated 2026-10-29 cannot be checked from git. | Stated so that the pre-registration claim is read at its real strength: fixed before any test metric was printed or scored, not before any test-window array existed. |
| 2026-10-30 | 'Best baseline' in DESIGN.md 5.7 is not defined. src/c2_demand.py score() chose the baseline with the lowest test-window MAE, which is B2. On the validation window the lowest MAE is B1 (0.972, against B2 1.159). Post-hoc comparison against B1 on test: NB MAE / B1 MAE = 0.928 (95% day-block interval 0.914 to 0.941), which would pass the 5% MAE leg. The 80% coverage leg (0.968) fails under either comparator, so the overall demand rule still fails. Recorded in results/c2_posthoc_paired_bootstrap.csv. | The frozen rule file does not say how the best baseline is chosen. The selection used the test window, so the MAE leg depends on the choice and is reported with both comparators. |
| 2026-10-30 | Known model defect, not corrected (no refit). A spring-forward hour (02:00, 5 days) is excluded from fitting and scoring, but the one-week lag of the hour 168 hours later is set to log1p(0) rather than to missing. Counted in results/c2_posthoc_spring_forward_lag.csv: 4 training hours (1,188 station-hours), 1 validation hour (297 station-hours, 2025-03-16 02:00), and 0 test hours. | Found in review after test scoring. Fixing it changes the lag feature, so it needs a refit of the main model and of R1 to R4, which took about 30 minutes for the main fit on this machine (file times) and more than 50 minutes in a later clean-clone run under swapping. A protocol change after test scoring must be a logged amendment with a refit. Not done here. Effect on the test window: none directly. Effect on training: small. |
| 2026-10-30 | Known model limits, not corrected (no refit): (a) the NB mean has no year or trend term, while July to September starts per station-hour fell from 2.79 (2021) to 2.12 (2025) (results/c2_posthoc_trend.csv); (b) the NB has no station x hour-of-week interaction, while B2 does, and the NB over-predicts most at 00:00 to 03:00 on validation (results/c2_posthoc_validation_hour_bias.csv). | Recorded as measured reasons for the level error and the MAE gap. Not tested as causes, and a refit to fix them would be a new protocol. |
| 2026-10-30 | Weather point: data/download_weather.py uses 41.8781, -87.6298 (its LAT, LON). DESIGN.md section 2 says (41.88, -87.63). The archive file records the grid point it used as 41.862915, -87.64877 (elevation 241 m), read from the saved JSON. Weather inputs are the observed same-hour archive values, not forecasts. | The coordinate difference is small and was not logged at the time. The no-forecast fact is a limit for any live use of the demand model. |
| 2026-10-30 | Robustness check R8 (excluding the 5 coordinate-matched stations) was run after the test window was scored. It is not in the 6-C5 list (R1 to R7). It is post hoc. | Logged so that R8 is read as an extra look at the test window. |
| 2026-10-30 | Deviation from 6-C1: the design asks for a hand check of the station map for the top 300 stations. The 24 stations flagged in results/station_map_300.csv (needs_hand_check = 1) were not hand-checked. They are kept in the demand models and flagged in C4. | Not done in this pass. Open item for Jessie. |
| 2026-10-30 | C4 rebuilt after review (C4 is not a rule). Previous run used the all-months ends average as the return rate against a July to September departure forecast, a construction error that gave a network ratio of 1.60. New primary: July to September ends average (2021 to 2024) as the return rate, and capacity from the crosswalk's 2025 trip ID matched to the GBFS short name (2026-10-29 snapshot), which is the same station identity the demand model used. Sensitivity runs kept: all-months return rate, and the station-map capacity. The previous headlines (mean P(empty or full) 0.44, 39% of station-hours above 0.5) are withdrawn. New primary: arrival over departure 0.999, mean P(empty or full) 0.359, 25.3% of station-hours above 0.5 (results/c4_variant_comparison.csv). Capacity methods disagree for 16 analysis stations (results/c4_capacity_source_check.csv). | The first C4 comparison mixed seasons, so its headline was an artefact. The change is in C4 only and does not touch the frozen demand result. Model-based ranking only; no observed inventory yet. |
| 2026-10-30 | src/station_map.py now reads the pinned snapshot data/raw/gbfs/station_information_2026-10-29.json (GBFS_SNAPSHOT) instead of the latest file in the folder. Re-run on 2026-10-30: results/station_map_300.csv and station_map_summary.csv identical to the committed versions. | A later run could otherwise switch capacities to a later snapshot without a change in any committed file. |
| 2026-10-30 | Housekeeping: results/c2_robust_done.flag removed (no script read it). DATA.md references in comments replaced by data/README_data.md (the file that exists). requirements.txt added with the installed versions. | Review items. |
| 2026-10-30 | Scope statement: Phase A (demand, C1, C2, C4 steady state) is complete. Phase B (GBFS polling from 2026-11-02, C3, observed C4 and C6) has no data. The one-day requirement in the project rules therefore rests on Phase B, not Phase A. Phase A commits span about 70 minutes (01:26 to 02:35 on 2026-10-30). | Stated in the README so that the repository is not read as meeting the one-day requirement yet. |
| 2026-10-30 | Open items left for Jessie: (1) the repository name (themepark-wait-time-forecasting) does not match the Divvy data; (2) the Divvy licence reading (non-commercial, no redistribution) and the ThemeParks.wiki statements in section 0 were not checked against the live terms; (3) commit trailers say Claude Haiku 5.5 while the project rule for this review says Claude Sonnet 5.5, so the trailer must be decided before the next commit; (4) closed: the name rule matches the frozen arrays exactly for July to September 2025 (1,387,525), and the ID rule captures 1,408,836 and is not used (results/c1_crosswalk_gap_2025Q3.csv, src/c1_crosswalk_gap.py). Whether the 28,833 ID-only starts are real rides at the same stations is not checked; (5) the 24 hand checks above. | Need the owner's decision or data that is not in the repo. |
| 2026-10-30 | Check added: src/c1_crosswalk_gap.py counts July to September 2025 starts under the name rule and the ID rule (results/c1_crosswalk_gap_2025Q3.csv). The name rule matches the frozen arrays exactly (1,387,525). The ID rule captures 1,408,836 and is not used. | Review item on the crosswalk count difference. No frozen result changed. |
| 2026-10-30 | Station-level flags added to src/c2_posthoc_checks.py (part 10): no analysis station has zero test-window starts; eight stations have July to September 2025 starts below half of their 2024 starts (results/c2_posthoc_station_flags.csv). Post hoc, not tested. | Review item. No frozen result changed. |
| 2026-10-31 | Repository renamed to `bikeshare-capacity-forecasting` before publishing. Divvy licence re-read (README section 2). History rewritten once before publication to use a GitHub noreply author and remove local paths. | Owner decision; no analysis change. |
| 2026-12-14 | Phase B started late. The pre-registered collection window (2026-11-02 00:00 to 2027-01-31 23:59, Chicago time) was missed: no poll ran in it. The first successful poll was at 2026-12-14 15:33:14 CST (21:33:14 UTC), run by hand with `data/download_gbfs_snapshots.py --once`. It recorded 2,088 stations with feed last_updated 1797283960. Two tries a few seconds earlier failed inside the agent's network sandbox and are kept in the poll log. Every Phase B date moves by 42 days (6 weeks). This keeps the 13-week length, the Monday start, and the 9-week train and 4-week test split of 5.3. New collection window: 2026-12-14 00:00 to 2027-03-14 23:59. New train window: 2026-12-14 to 2027-02-14. New test window (locked): 2027-02-15 to 2027-03-14. The first day is partial (about 101 of 288 polls were possible after 15:33), so the 80% rule marks it missing. It is in the train window. 2027-03-14 is the spring-forward day, with 23 hours and 276 expected polls. The first test day, 2027-02-15, is Presidents' Day. The window is still winter, so the season caveat in 5.3 and section 11 stands. The test window now ends in mid-March, not late January. | Polling was not started on 2026-11-02. The feed keeps no history, so each day without polls is lost. Moving only the dates, with the same length and proportions, is the smallest change to the pre-registered protocol. No Phase B data existed before this change, so no result informed it. |
| 2026-12-14 | Poller updated before collection: a 20-second timeout, at most 3 tries per request, no new try after 120 seconds into a poll, a plain User-Agent with no personal details, and a fallback that reads the gbfs.json index if the station_status URL fails. It also saves the first full status response of each day as raw JSON, and it rewrites `results/phaseb_poll_coverage.csv` (one row per Chicago day) after every poll. Coverage counting: expected polls are one per 5 minutes of elapsed time (288 on a normal day, 276 on the spring-forward day, 300 on the fall-back day); two successful polls less than 150 seconds apart count once; the 80% rule is applied against the full day. The script stays at `data/download_gbfs_snapshots.py` (section 9). It runs every 300 seconds from a launchd job through `data/run_gbfs_poll.sh`. Test: `tests/test_gbfs_snapshots.py`, which parses a 6-station excerpt of a real 2026-12-14 response. | Section 5.3 did not say how expected polls are counted on clock-change days or how a hand-run poll next to a scheduled one is counted. Both are fixed here, before any Phase B result. |
