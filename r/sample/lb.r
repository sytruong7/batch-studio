# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# lb.r - SDTM Laboratory (LB)
# Input:  dm.csv
# Output: lb.csv

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

set.seed(103)
dm <- read.csv("dm.csv", stringsAsFactors = FALSE)

tests <- data.frame(
  LBTESTCD = c("ALT", "AST", "HGB", "GLUC"),
  LBTEST   = c("Alanine Aminotransferase", "Aspartate Aminotransferase", "Hemoglobin", "Glucose"),
  LBORRESU = c("U/L", "U/L", "g/dL", "mg/dL"),
  MEAN     = c(25, 24, 14, 95),
  SD       = c(8, 7, 1.5, 12),
  LO       = c(7, 10, 12, 70),
  HI       = c(56, 40, 17.5, 110),
  stringsAsFactors = FALSE
)
visits <- data.frame(VISIT = c("BASELINE", "WEEK 4", "WEEK 12"), DAY = c(1, 29, 85))

grid <- expand.grid(s = seq_len(nrow(dm)), v = seq_len(nrow(visits)), t = seq_len(nrow(tests)))
lb <- data.frame(
  STUDYID  = dm$STUDYID[grid$s],
  DOMAIN   = "LB",
  USUBJID  = dm$USUBJID[grid$s],
  LBTESTCD = tests$LBTESTCD[grid$t],
  LBTEST   = tests$LBTEST[grid$t],
  LBORRES  = round(rnorm(nrow(grid), tests$MEAN[grid$t], tests$SD[grid$t]), 1),
  LBORRESU = tests$LBORRESU[grid$t],
  LBORNRLO = tests$LO[grid$t],
  LBORNRHI = tests$HI[grid$t],
  VISIT    = visits$VISIT[grid$v],
  LBDTC    = format(as.Date(dm$RFSTDTC[grid$s]) + visits$DAY[grid$v] - 1, "%Y-%m-%d"),
  stringsAsFactors = FALSE
)
lb$LBNRIND <- ifelse(lb$LBORRES < lb$LBORNRLO, "LOW", ifelse(lb$LBORRES > lb$LBORNRHI, "HIGH", "NORMAL"))
lb <- lb[order(lb$USUBJID, lb$LBTESTCD, lb$LBDTC), ]
lb$LBSEQ <- ave(seq_len(nrow(lb)), lb$USUBJID, FUN = seq_along)

write.csv(lb, "lb.csv", row.names = FALSE)
cat("lb.r: wrote lb.csv with", nrow(lb), "records\n")
