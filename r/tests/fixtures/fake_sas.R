# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Fake SAS for tests and demos (the R twin of fake_sas.py). Never needs a SAS licence.
#
#   Rscript fake_sas.R -sysin prog.sas -log prog.log [-print prog.lst] [other options ignored]
#
# Reads an optional header in the program:   /* fake: sleep=0.3 exit=0 error=0 warn=2 */
# and writes the same SAS-like log as fake_sas.py, byte for byte: Libref
# blocks (setup.sas in a parent folder, then the program's own LIBNAMEs), the
# program echoed with line numbers, NOTE lines for each permanent dataset read
# and written, an ERROR when error=1, WARNING lines when warn > 0, and a real time line. The first half is
# written, then it sleeps, then the rest. Exits with exit=<n> (default 0, or 2
# when error=1).

fake_arg <- function(argv, name, default = "") {
  lowered <- tolower(argv)
  i <- match(name, lowered)
  if (!is.na(i) && i < length(argv)) argv[i + 1L] else default
}

fake_read <- function(path) {
  raw <- readBin(path, "raw", n = file.info(path)$size + 1)
  text <- rawToChar(raw)
  Encoding(text) <- "UTF-8"
  if (!validUTF8(text)) text <- iconv(text, "UTF-8", "UTF-8", sub = "�")
  text <- gsub("\r\n", "\n", text, fixed = TRUE)
  gsub("\r", "\n", text, fixed = TRUE)
}

fake_write <- function(path, text, append = FALSE) {
  con <- file(path, open = if (append) "ab" else "wb")
  on.exit(close(con))
  writeBin(charToRaw(enc2utf8(text)), con)
}

fake_header <- function(text) {
  m <- regmatches(text, regexec("/\\*\\s*fake:([^*]*)\\*/", text, perl = TRUE))[[1]]
  values <- list()
  if (length(m)) {
    for (part in strsplit(trimws(m[2]), "\\s+", perl = TRUE)[[1]]) {
      if (grepl("=", part, fixed = TRUE)) {
        eq <- regexpr("=", part, fixed = TRUE)
        values[[trimws(substring(part, 1, eq - 1))]] <- trimws(substring(part, eq + 1))
      }
    }
  }
  values
}

fake_findall2 <- function(pattern, text) {
  m <- gregexpr(pattern, text, perl = TRUE)[[1]]
  if (m[1] < 0) return(matrix(character(0), 0, 2))
  cs <- attr(m, "capture.start"); cl <- attr(m, "capture.length")
  cbind(substring(text, cs[, 1], cs[, 1] + cl[, 1] - 1), substring(text, cs[, 2], cs[, 2] + cl[, 2] - 1))
}

fake_librefs <- function(program, text) {
  found <- character(0)
  dir <- dirname(normalizePath(program, mustWork = FALSE))
  repeat {
    setup <- file.path(dir, "setup.sas")
    if (file.exists(setup)) {
      pairs <- fake_findall2("(?i)libname\\s+(\\w+)\\s+[\"']([^\"']+)[\"']", fake_read(setup))
      for (k in seq_len(nrow(pairs))) {
        lib <- toupper(pairs[k, 1])
        if (!lib %in% names(found)) found[[lib]] <- pairs[k, 2]
      }
      break
    }
    parent <- dirname(dir)
    if (identical(parent, dir)) break
    dir <- parent
  }
  pairs <- fake_findall2("(?i)libname\\s+(\\w+)\\s+[\"']([^\"']+)[\"']", text)
  for (k in seq_len(nrow(pairs))) found[[toupper(pairs[k, 1])]] <- pairs[k, 2]
  found
}

fake_main <- function(argv) {
  program <- fake_arg(argv, "-sysin")
  log <- fake_arg(argv, "-log", sub("\\.[^./\\\\]*$", ".log", program))
  listing <- fake_arg(argv, "-print")
  text <- fake_read(program)
  opts <- fake_header(text)
  sleep <- as.numeric(if (is.null(opts$sleep) || !nzchar(opts$sleep)) "0" else opts$sleep)
  error <- identical(opts$error, "1")
  code <- as.integer(if (is.null(opts[["exit"]])) (if (error) "2" else "0") else opts[["exit"]])
  body <- gsub("(?s)/\\*.*?\\*/", "", text, perl = TRUE)

  first <- c("1                                    The SAS System", "", "NOTE: Fake SAS 9.4 for Batch Studio tests.", "")
  libs <- fake_librefs(program, text)
  for (lib in names(libs)) {
    first <- c(first, sprintf("NOTE: Libref %s was successfully assigned as follows:", lib),
               "      Engine:        V9", sprintf("      Physical Name: %s", libs[[lib]]))
  }
  src <- strsplit(text, "\n", fixed = TRUE)[[1]]
  num <- as.character(seq_along(src))
  first <- c(first, paste0(num, strrep(" ", pmax(0L, 10L - nchar(num))), " ", src))
  fake_write(log, paste0(paste(first, collapse = "\n"), "\n"))
  pid_file <- Sys.getenv("BATCH_STUDIO_TEST_FAKE_SAS_PID_FILE")
  if (nzchar(pid_file)) {
    pending <- paste0(pid_file, ".tmp")
    writeLines(as.character(Sys.getpid()), pending)
    if (!file.rename(pending, pid_file)) stop("Could not record the fake SAS process ID")
  }
  Sys.sleep(sleep)

  ds <- "[A-Za-z_]\\w*\\.[A-Za-z_]\\w*"
  grab <- function(pattern, x) {
    m <- gregexpr(pattern, x, perl = TRUE)[[1]]
    if (m[1] < 0) return(character(0))
    cs <- attr(m, "capture.start"); cl <- attr(m, "capture.length")
    substring(x, cs[, 1], cs[, 1] + cl[, 1] - 1)
  }
  rest <- character(0)
  for (d in grab(paste0("(?i)\\b(?:set|merge|from|join|data\\s*=)\\s*(", ds, ")"), body)) {
    rest <- c(rest, sprintf("NOTE: There were 10 observations read from the data set %s.", toupper(d)))
  }
  for (d in grab(paste0("(?im)^\\s*data\\s+(", ds, ")"), body)) {
    rest <- c(rest, sprintf("NOTE: The data set %s has 10 observations and 5 variables.", toupper(d)))
  }
  for (d in grab(paste0("(?i)create\\s+table\\s+(", ds, ")"), body)) {
    rest <- c(rest, sprintf("NOTE: Table %s created, with 10 rows and 5 columns.", toupper(d)))
  }
  if (error) {
    rest <- c(rest, "ERROR: Fake failure requested by the program header.",
              "NOTE: The SAS System stopped processing this step because of errors.")
  }
  warnings <- max(0L, if (is.null(opts$warn)) 0L else as.integer(opts$warn))
  for (i in seq_len(warnings)) {
    rest <- c(rest, sprintf("WARNING: Fake warning %d requested by the program header.", i))
  }
  rest <- c(rest, "NOTE: DATA statement used (Total process time):",
            sprintf("      real time           %.2f seconds", sleep),
            "      cpu time            0.01 seconds")
  fake_write(log, paste0(paste(rest, collapse = "\n"), "\n"), append = TRUE)
  if (nzchar(listing)) fake_write(listing, sprintf("Fake listing for %s\n", basename(program)))
  code
}

if (sys.nframe() == 0L) quit(save = "no", status = fake_main(commandArgs(TRUE)))
