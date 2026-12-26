# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# adsl.r - ADaM Subject-Level Analysis Dataset (ADSL)
# Input:  dm.csv
# Output: adsl.csv  (read by adae.r)

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

dm <- read.csv("dm.csv", stringsAsFactors = FALSE)

adsl <- dm[, c("STUDYID", "USUBJID", "SUBJID", "SITEID", "AGE", "AGEU", "SEX", "ARM", "RFSTDTC", "RFENDTC")]
adsl$TRT01P  <- dm$ARM
adsl$TRT01PN <- ifelse(dm$ARMCD == "PBO", 0, 1)
adsl$TRT01A  <- adsl$TRT01P
adsl$TRT01AN <- adsl$TRT01PN
adsl$TRTSDT  <- adsl$RFSTDTC
adsl$TRTEDT  <- adsl$RFENDTC
adsl$AGEGR1  <- cut(adsl$AGE, c(-Inf, 64, Inf), labels = c("<65", ">=65"))
adsl$SAFFL   <- "Y"
adsl$ITTFL   <- "Y"

write.csv(adsl, "adsl.csv", row.names = FALSE)
cat("adsl.r: wrote adsl.csv with", nrow(adsl), "subjects\n")
