# Figure 1: rides per monthly file, and the share of rides with no start station ID.
#
# Plain-English summary
# ---------------------
# Each bar is one monthly Divvy trip file (2021-01 to 2025-10). The line shows the share of
# rides in that file whose start station ID is blank. Blank IDs are almost all electric
# bike rides that did not start at a station, so the line is a missingness measure for the
# station-level demand panel. The figure is a data check, not a forecasting result.
#
# Inputs:  results/data_inventory_by_month.csv (from src/data_inventory.py)
# Output:  figures/data_monthly_rides.png
# Run from the repository root:  Rscript figures/R/fig_data_monthly.R

library(ggplot2)
library(readr)

inv <- read_csv("results/data_inventory_by_month.csv", col_types = cols(.default = col_character()))
inv$month_date <- as.Date(paste0(inv$month, "01"), format = "%Y%m%d")
inv$rides <- as.numeric(inv$rides)
inv$blank_pct <- as.numeric(inv$blank_start_station_id_pct)

# Scale factor so the percent line sits on the same axis as the ride counts.
scale_factor <- max(inv$rides) / max(inv$blank_pct)

p <- ggplot(inv, aes(x = month_date)) +
  geom_col(aes(y = rides), fill = "#4C6A92", width = 25) +
  geom_line(aes(y = blank_pct * scale_factor), colour = "#C2502E", linewidth = 0.6) +
  geom_point(aes(y = blank_pct * scale_factor), colour = "#C2502E", size = 1.2) +
  scale_y_continuous(
    name = "Rides in monthly file",
    labels = function(x) format(x, big.mark = ",", scientific = FALSE),
    sec.axis = sec_axis(~ . / scale_factor, name = "Share of rides with blank start station ID (%)")
  ) +
  scale_x_date(date_breaks = "1 year", date_labels = "%Y") +
  labs(
    title = "Divvy monthly trip files: volume and missing start stations",
    subtitle = "Bars: rides per file. Line: percent of rides with no start station ID.",
    x = NULL,
    caption = "Source: Divvy trip-history files (divvybikes.com/system-data). Counts are per file, before de-duplication."
  ) +
  theme_minimal(base_size = 11) +
  theme(
    plot.title.position = "plot",
    panel.grid.minor = element_blank(),
    axis.title.y.right = element_text(colour = "#C2502E"),
    axis.title.y.left = element_text(colour = "#4C6A92")
  )

ggsave("figures/data_monthly_rides.png", p, width = 9, height = 4.8, dpi = 150, bg = "white")
cat("Wrote figures/data_monthly_rides.png\n")
