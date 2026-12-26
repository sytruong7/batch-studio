# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# dm.r - SDTM Demographics (DM)
# Output: dm.csv  (read by ae.r, lb.r, adsl.r)

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

set.seed(101)
n <- 30

dm <- data.frame(
  STUDYID = "XYZ101",
  DOMAIN  = "DM",
  USUBJID = sprintf("XYZ101-%03d", seq_len(n)),
  SUBJID  = sprintf("%03d", seq_len(n)),
  SITEID  = sample(c("101", "102", "103"), n, replace = TRUE),
  AGE     = sample(25:75, n, replace = TRUE),
  AGEU    = "YEARS",
  SEX     = sample(c("M", "F"), n, replace = TRUE),
  ARMCD   = rep(c("PBO", "TRTA"), length.out = n),
  ARM     = rep(c("Placebo", "Treatment A"), length.out = n),
  RFSTDTC = format(as.Date("2026-01-05") + sample(0:60, n, replace = TRUE), "%Y-%m-%d"),
  stringsAsFactors = FALSE
)
dm$RFENDTC <- format(as.Date(dm$RFSTDTC) + 84, "%Y-%m-%d")

write.csv(dm, "dm.csv", row.names = FALSE)
cat("dm.r: wrote dm.csv with", nrow(dm), "subjects\n")
