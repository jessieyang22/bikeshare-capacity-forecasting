# Figures for C2 (Phase A demand forecasts), locked test window 2025-07-01 to 2025-09-30.
#
# Plain-English summary
# ---------------------
# Figure A: mean absolute error (MAE) of each model on the test window, with the 95% block
#           bootstrap interval for the two models that have one (primary NB and best baseline).
#           Lower is better. A model passes the MAE rule only if it is at least 5% below the
#           best baseline.
# Figure B: share of test outcomes that fall inside the 80% interval, by hour of day, after the
#           conformal correction (CQR). A calibrated 80% interval should sit near the dashed line.
#
# Inputs:  results/c2_test_metrics_main.csv, results/c2_bootstrap_main.csv,
#          results/c2_coverage_by_hour_main.csv   (all written by src/c2_demand.py score)
# Outputs: figures/c2_test_mae.png, figures/c2_coverage_by_hour.png
# Run from the repository root:  Rscript figures/R/fig_c2_test.R

library(ggplot2)
library(readr)

met <- read_csv("results/c2_test_metrics_main.csv", col_types = cols())
met$model <- factor(met$model, levels = met$model[order(met$MAE)])

boot <- read_csv("results/c2_bootstrap_main.csv", col_types = cols())
ci <- subset(boot, metric %in% c("NB", "BEST"))
ci$model <- ifelse(ci$metric == "NB", "NB (primary)", "B2 station x hour-of-week mean")
met <- merge(met, ci[, c("model", "ci95_low", "ci95_high")], by = "model", all.x = TRUE)

pA <- ggplot(met, aes(x = MAE, y = model)) +
  geom_col(fill = "#4C6A92", width = 0.6) +
  geom_errorbarh(aes(xmin = ci95_low, xmax = ci95_high), height = 0.2, colour = "#222222", na.rm = TRUE) +
  geom_text(aes(label = sprintf("%.3f", MAE)), hjust = -0.15, size = 3.3) +
  scale_x_continuous(limits = c(0, max(met$MAE) * 1.18), expand = c(0, 0)) +
  labs(
    title = "Test-window MAE by model (lower is better)",
    subtitle = "Rides per station-hour, 297 stations, 2025-07-01 to 2025-09-30. Bars for NB and B2 show 95% day-block bootstrap intervals.",
    x = "Mean absolute error (rides per station-hour)", y = NULL,
    caption = "Source: Divvy trip history; Open-Meteo archive weather. Files in results/."
  ) +
  theme_minimal(base_size = 11) +
  theme(plot.title.position = "plot", panel.grid.minor = element_blank())
ggsave("figures/c2_test_mae.png", pA, width = 9, height = 4.2, dpi = 150, bg = "white")

cov <- read_csv("results/c2_coverage_by_hour_main.csv", col_types = cols())
pB <- ggplot(cov, aes(x = hour, y = cqr_cov80)) +
  geom_hline(yintercept = 0.8, linetype = "dashed", colour = "#C2502E") +
  geom_line(colour = "#4C6A92", linewidth = 0.7) +
  geom_point(colour = "#4C6A92", size = 1.6) +
  scale_y_continuous(limits = c(0, 1), labels = function(x) paste0(round(100 * x), "%")) +
  scale_x_continuous(breaks = seq(0, 23, 3)) +
  labs(
    title = "Share of test outcomes inside the 80% interval, by hour of day",
    subtitle = "Dashed line: nominal 80%. Values near 97% mean the intervals are too wide.",
    x = "Hour of day (Chicago wall clock)", y = "Share inside 80% interval",
    caption = "Negative binomial intervals after conformal (CQR) correction. Test window only."
  ) +
  theme_minimal(base_size = 11) +
  theme(plot.title.position = "plot", panel.grid.minor = element_blank())
ggsave("figures/c2_coverage_by_hour.png", pB, width = 9, height = 4.2, dpi = 150, bg = "white")
cat("Wrote figures/c2_test_mae.png and figures/c2_coverage_by_hour.png\n")
