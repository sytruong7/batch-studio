#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Run the R test suite: Rscript tools/run_r_tests.R [filter]
# Skips: test-python-engine.R and the python parity cases without reticulate;
# test-performance.R unless BATCH_STUDIO_PERF=1.
args <- commandArgs(TRUE)
file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
app <- if (length(file_arg)) dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1])))) else getwd()
res <- testthat::test_dir(file.path(app, "tests", "testthat"), filter = if (length(args)) args[1] else NULL,
                          reporter = testthat::ProgressReporter$new(show_praise = FALSE), stop_on_failure = FALSE)
df <- as.data.frame(res)
failed <- sum(df$failed) + sum(df$error)
cat(sprintf("\n%d tests, %d expectations, %d failed, %d skipped\n", nrow(df), sum(df$nb), failed, sum(df$skipped)))
quit(save = "no", status = if (failed) 1 else 0)
