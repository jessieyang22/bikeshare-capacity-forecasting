# Reliability plot for C2 (Phase A demand intervals), main variant.
#
# Plain-English summary
# ---------------------
# For each nominal level (for example 80%), the negative binomial interval is built for every
# station-hour. The share of real outcomes that fall inside that interval is the empirical
# coverage. A calibrated model sits on the dashed diagonal. Points above the diagonal mean the
# intervals are too wide. Bars are 95% day-block bootstrap intervals.
# The left panel is the test window (2025-07-01 to 2025-09-30). The right panel is the
# validation window (2025-01-01 to 2025-06-30), shown for comparison. The test result is
# already scored and is unchanged; this plot only displays it.
#
# Inputs:  results/c2_reliability_main.csv   (written by src/c2_frozen_checks.py)
# Outputs: figures/c2_reliability.png
# Run from the repository root:  Rscript figures/R/fig_c2_reliability.R

library(ggplot2)
library(readr)

rel <- read_csv("results/c2_reliability_main.csv", col_types = cols())
rel$window <- factor(rel$window, levels = c("test", "val"),
                     labels = c("Test 2025-07-01 to 2025-09-30", "Validation 2025-01-01 to 2025-06-30"))

p <- ggplot(rel, aes(x = nominal, y = empirical)) +
  geom_abline(slope = 1, intercept = 0, linetype = "dashed", colour = "#C2502E") +
  geom_errorbar(aes(ymin = ci95_low, ymax = ci95_high), width = 0.012, colour = "#222222") +
  geom_line(colour = "#4C6A92", linewidth = 0.7) +
  geom_point(colour = "#4C6A92", size = 1.8) +
  facet_wrap(~window) +
  scale_x_continuous(limits = c(0.05, 1), labels = function(x) paste0(round(100 * x), "%")) +
  scale_y_continuous(limits = c(0.5, 1), labels = function(x) paste0(round(100 * x), "%")) +
  coord_equal() +
  labs(
    title = "Reliability of the negative binomial demand intervals",
    subtitle = "Nominal interval level against share of outcomes inside it. Dashed line: perfect calibration.",
    x = "Nominal interval level", y = "Share of outcomes inside the interval",
    caption = "Source: Divvy trip history; Open-Meteo archive weather. 297 stations, uncorrected negative binomial intervals (the conformal correction was zero)."
  ) +
  theme_minimal(base_size = 11) +
  theme(plot.title.position = "plot", panel.grid.minor = element_blank(),
        strip.text = element_text(face = "bold"))

ggsave("figures/c2_reliability.png", p, width = 9, height = 4.6, dpi = 150, bg = "white")
cat("Wrote figures/c2_reliability.png\n")
