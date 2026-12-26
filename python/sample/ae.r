# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# ae.r - SDTM Adverse Events (AE)
# Input:  dm.csv
# Output: ae.csv

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

set.seed(102)
dm <- read.csv("dm.csv", stringsAsFactors = FALSE)

terms <- data.frame(
  AEDECOD  = c("Headache", "Nausea", "Fatigue", "Dizziness", "Rash", "Diarrhoea"),
  AEBODSYS = c("Nervous system disorders", "Gastrointestinal disorders",
               "General disorders and administration site conditions",
               "Nervous system disorders", "Skin and subcutaneous tissue disorders",
               "Gastrointestinal disorders"),
  stringsAsFactors = FALSE
)

rows <- list()
for (i in seq_len(nrow(dm))) {
  k <- sample(0:3, 1)
  if (k == 0) next
  pick <- terms[sample(nrow(terms), k), , drop = FALSE]
  start <- as.Date(dm$RFSTDTC[i]) + sort(sample(1:80, k))
  rows[[length(rows) + 1]] <- data.frame(
    STUDYID  = dm$STUDYID[i],
    DOMAIN   = "AE",
    USUBJID  = dm$USUBJID[i],
    AETERM   = toupper(pick$AEDECOD),
    AEDECOD  = pick$AEDECOD,
    AEBODSYS = pick$AEBODSYS,
    AESEV    = sample(c("MILD", "MODERATE", "SEVERE"), k, replace = TRUE, prob = c(.6, .3, .1)),
    AESER    = sample(c("N", "Y"), k, replace = TRUE, prob = c(.9, .1)),
    AESTDTC  = format(start, "%Y-%m-%d"),
    stringsAsFactors = FALSE
  )
}
ae <- do.call(rbind, rows)
ae <- ae[order(ae$USUBJID, ae$AESTDTC), ]
ae$AESEQ <- ave(seq_len(nrow(ae)), ae$USUBJID, FUN = seq_along)

write.csv(ae, "ae.csv", row.names = FALSE)
cat("ae.r: wrote ae.csv with", nrow(ae), "records\n")
