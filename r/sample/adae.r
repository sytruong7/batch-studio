# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# adae.r - ADaM Adverse Events Analysis Dataset (ADAE)
# Input:  adsl.csv
# Output: adae.csv  (read by t_ae.r)
#
# Per the requested flow, ADAE takes only ADSL as input, so the adverse
# events are generated here for the ADSL safety population.

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

set.seed(104)
adsl <- read.csv("adsl.csv", stringsAsFactors = FALSE)
adsl <- adsl[adsl$SAFFL == "Y", ]

terms <- data.frame(
  AEDECOD  = c("Headache", "Nausea", "Fatigue", "Dizziness", "Rash", "Diarrhoea"),
  AEBODSYS = c("Nervous system disorders", "Gastrointestinal disorders",
               "General disorders and administration site conditions",
               "Nervous system disorders", "Skin and subcutaneous tissue disorders",
               "Gastrointestinal disorders"),
  stringsAsFactors = FALSE
)

rows <- list()
for (i in seq_len(nrow(adsl))) {
  k <- sample(0:3, 1)
  if (k == 0) next
  pick <- terms[sample(nrow(terms), k), , drop = FALSE]
  start <- as.Date(adsl$TRTSDT[i]) + sort(sample(1:80, k))
  rows[[length(rows) + 1]] <- data.frame(
    STUDYID  = adsl$STUDYID[i],
    USUBJID  = adsl$USUBJID[i],
    TRT01A   = adsl$TRT01A[i],
    TRT01AN  = adsl$TRT01AN[i],
    AGEGR1   = adsl$AGEGR1[i],
    SEX      = adsl$SEX[i],
    SAFFL    = adsl$SAFFL[i],
    AEDECOD  = pick$AEDECOD,
    AEBODSYS = pick$AEBODSYS,
    AESEV    = sample(c("MILD", "MODERATE", "SEVERE"), k, replace = TRUE, prob = c(.6, .3, .1)),
    ASTDT    = format(start, "%Y-%m-%d"),
    TRTSDT   = adsl$TRTSDT[i],
    stringsAsFactors = FALSE
  )
}
adae <- do.call(rbind, rows)
adae$ASTDY  <- as.integer(as.Date(adae$ASTDT) - as.Date(adae$TRTSDT)) + 1L
adae$TRTEMFL <- ifelse(adae$ASTDY >= 1, "Y", "")

# Big N per treatment arm from ADSL, carried so t_ae.r needs only adae.csv
bign <- table(adsl$TRT01A)
adae$BIGN <- as.integer(bign[adae$TRT01A])

adae <- adae[order(adae$USUBJID, adae$ASTDT), ]
write.csv(adae, "adae.csv", row.names = FALSE)
cat("adae.r: wrote adae.csv with", nrow(adae), "records\n")
