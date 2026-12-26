# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# t_ae.r - Table: Treatment-Emergent Adverse Events by SOC and Preferred Term
# Input:  adae.csv
# Output: t_ae.rtf

# Pause so the run status is visible in Batch Studio
Sys.sleep(2)

adae <- read.csv("adae.csv", stringsAsFactors = FALSE)
adae <- adae[adae$SAFFL == "Y" & adae$TRTEMFL == "Y", ]

arms <- unique(adae[order(adae$TRT01AN), c("TRT01A", "BIGN")])

# Subjects (not events) with at least one event, per arm
count_subj <- function(rows) {
  sapply(arms$TRT01A, function(a) length(unique(rows$USUBJID[rows$TRT01A == a])))
}
cell <- function(n) sprintf("%d (%.1f%%)", n, 100 * n / arms$BIGN)

body <- list(c("Any TEAE", cell(count_subj(adae))))
for (soc in sort(unique(adae$AEBODSYS))) {
  s <- adae[adae$AEBODSYS == soc, ]
  body[[length(body) + 1]] <- c(soc, cell(count_subj(s)))
  for (pt in sort(unique(s$AEDECOD))) {
    body[[length(body) + 1]] <- c(paste0("\\li360 ", pt), cell(count_subj(s[s$AEDECOD == pt, ])))
  }
}

rtf_row <- function(cells, bold = FALSE) {
  widths <- c(5000, 7500, 10000)[seq_along(cells)]
  defs <- paste0("\\clbrdrb\\brdrs\\cellx", widths, collapse = "")
  txt  <- paste0("\\pard\\intbl", ifelse(seq_along(cells) == 1, "\\ql ", "\\qc "),
                 if (bold) "\\b " else "", cells, if (bold) "\\b0" else "", "\\cell", collapse = "")
  paste0("\\trowd\\trgaph108", defs, txt, "\\row")
}

header <- c("System Organ Class\\line   Preferred Term",
            sprintf("%s\\line (N=%d)", arms$TRT01A, arms$BIGN))
rtf <- c(
  "{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Courier New;}}\\fs18",
  "\\pard\\qc\\b Table 14.3.1 Treatment-Emergent Adverse Events by System Organ Class and Preferred Term\\b0\\par",
  "\\pard\\qc Safety Population\\par\\par",
  rtf_row(header, bold = TRUE),
  vapply(body, rtf_row, character(1)),
  "\\pard\\par\\ql n (%) = number (percent) of subjects with at least one event.\\par",
  sprintf("\\ql Source: adae.csv. Program: t_ae.r. Run: %s\\par", format(Sys.time(), "%Y-%m-%d %H:%M")),
  "}"
)
writeLines(rtf, "t_ae.rtf")

# Batch Studio picks up RTF outputs from this log line
message("Created: ", normalizePath("t_ae.rtf", winslash = "/"))
cat("t_ae.r: wrote t_ae.rtf with", length(body), "rows\n")

# Example messages: they show how Batch Studio reports warnings and errors.
# try() lets the program carry on after each error, and the table is already written.
options(warn = 1)
warning("Example: 2 subjects have a missing AE severity", call. = FALSE)
warning("Example: 1 adverse event starts before the first dose", call. = FALSE)
try(stop("Example: the MedDRA version is not recorded in ADAE", call. = FALSE))
try(stop("Example: Big N does not match ADSL for one treatment arm", call. = FALSE))
