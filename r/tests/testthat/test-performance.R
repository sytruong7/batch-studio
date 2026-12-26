# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Performance budgets. Skipped unless BATCH_STUDIO_PERF=1.

skip_unless_perf <- function() {
  skip_if_not(identical(Sys.getenv("BATCH_STUDIO_PERF"), "1"), "set BATCH_STUDIO_PERF=1 to run the performance budgets")
}

secs <- function(expr) {
  t0 <- Sys.time()
  force(expr)
  as.numeric(Sys.time() - t0, units = "secs")
}

synthetic_log <- function(path, target_mb = 50) {
  block <- c(
    "1                                                          The SAS System",
    "12         data adam.adsl;",
    "13           merge sdtm.dm(in=a) sdtm.ex;",
    "NOTE: There were 120 observations read from the data set SDTM.DM.",
    "NOTE: Variable X is uninitialized.",
    "WARNING: The variable AGEU in the DROP, KEEP, or RENAME list has never been referenced.",
    "ERROR: Variable TRT01A not found.",
    "       The variable may be misspelled",
    "NOTE: The data set ADAM.ADSL has 120 observations and 58 variables.",
    "NOTE: DATA statement used (Total process time):",
    "      real time           0.04 seconds",
    "      cpu time            0.01 seconds",
    "")
  text <- paste0(paste(block, collapse = "\n"), "\n")
  reps <- ceiling(target_mb * 1024 * 1024 / nchar(text, type = "bytes"))
  con <- file(path, open = "wb")
  on.exit(close(con))
  chunk <- paste(rep(text, 2000), collapse = "")
  for (i in seq_len(ceiling(reps / 2000))) writeBin(charToRaw(chunk), con)
  invisible(path)
}

test_that("saslog: cold 50 MB <= 3 s, append of 10 lines <= 0.2 s", {
  skip_unless_perf()
  path <- file.path(bs_tmpdir(), "big.log")
  synthetic_log(path)
  bs_log_clear_cache()
  cold <- secs(bs_log_load(path))
  Sys.sleep(0.05)
  cat(paste0("NOTE: extra ", 1:10, "\n", collapse = ""), file = path, append = TRUE)
  append <- secs(bs_log_load(path, tail = 400L))
  message(sprintf("saslog: %.1f MB cold %.2f s, append %.3f s", file.info(path)$size / 2^20, cold, append))
  expect_lte(cold, 3)
  expect_lte(append, 0.2)
})

test_that("a 5,000-line program splits in under 50 ms", {
  skip_unless_perf()
  block <- c("data adam.xN(keep=a b) work.t;", "  set sdtm.dm(in=a) sdtm.ex end=eof;", "  if a then x = 'a;b';",
             "run;", "/* comment; */ proc sort data=adam.xN out=adam.yN; by usubjid; run;")
  lines <- rep(block, 1000)
  src <- paste(vapply(seq_along(lines), function(i) gsub("N", i, lines[i], fixed = TRUE), character(1)), collapse = "\n")
  invisible(bs_split_statements(src))
  elapsed <- secs(bs_split_statements(src))
  message(sprintf("split: %.3f s", elapsed))
  expect_lt(elapsed, 0.05)
})

test_that("scan of 1,500 programs: cold <= 60 s, warm <= 10 s; plan <= 2 s", {
  skip_unless_perf()
  root <- file.path(bs_tmpdir(), "big")
  for (i in seq_len(1500)) {
    dir <- file.path(root, "pgm", c("sdtm", "adam", "tlf")[(i %% 3) + 1])
    dir.create(dir, recursive = TRUE, showWarnings = FALSE)
    bs_write_text(file.path(dir, sprintf("p%04d.sas", i)),
                  sprintf("data lib.d%d; set lib.d%d; run;\nproc sql; create table lib.s%d as select * from lib.d%d; quit;\n",
                          i, max(1, i - 1), i, i))
  }
  bs_clear_deps_cache()
  cold <- secs(programs <- bs_scan_study(root))
  warm <- secs(bs_scan_study(root))
  plan <- secs(bs_plan_run(programs))
  message(sprintf("scan cold %.1f s, warm %.1f s, plan %.2f s", cold, warm, plan))
  expect_lte(cold, 60)
  expect_lte(warm, 10)
  expect_lte(plan, 2)
})
