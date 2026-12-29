# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# SAS log viewer parsing: test_saslog.py case for case.

MIXED <- file.path(BS_FIXTURES, "logs", "mixed.log")

local_log <- function(env = parent.frame()) {
  bs_log_clear_cache()
  bs_tmpdir(env)
}

rows_by_n <- function(payload) {
  rows <- bs_rows_as_list(payload$lines)
  names(rows) <- vapply(rows, function(r) as.character(r$n), character(1))
  rows
}

test_that("counts and actionable", {
  bs_log_clear_cache()
  payload <- bs_log_load(MIXED)
  expect_identical(payload$counts$errors, 1L)
  expect_identical(payload$counts$warnings, 2L)
  expect_identical(payload$counts$notable, 1L)
  expect_identical(payload$actionable, list(errors = 2L, warnings = 1L))
  expect_identical(payload$realTime, "0.04 seconds")
  expect_true(any(vapply(payload$exempted, function(e) grepl("SASUSER", e$reason), logical(1))))
})

test_that("continuation lines take the error level", {
  bs_log_clear_cache()
  rows <- rows_by_n(bs_log_load(MIXED))
  head <- as.integer(names(rows)[vapply(rows, function(r) startsWith(r$t, "ERROR:"), logical(1))][1])
  expect_identical(vapply(as.character(head + 0:2), function(n) rows[[n]]$l, character(1), USE.NAMES = FALSE), rep("error", 3))
  expect_identical(rows[["1"]]$l, "sas_system")
})

test_that("the notable span covers 'uninit'", {
  bs_log_clear_cache()
  rows <- bs_rows_as_list(bs_log_load(MIXED)$lines)
  row <- Filter(function(r) grepl("uninitialized", r$t, fixed = TRUE), rows)[[1]]
  span <- row$spans[[1]]
  expect_identical(tolower(substr(row$t, span[[1]] + 1L, span[[2]])), "uninit")
  expect_identical(span[[3]], "SAS-01")
  expect_identical(row$l, "note_flagged")
})

test_that("issue context starts at the echoed step", {
  bs_log_clear_cache()
  issue <- Filter(function(i) i$kind == "error", bs_log_load(MIXED)$issues)[[1]]
  expect_identical(issue$continuation[[1]], "The variable may be misspelled")
  expect_lt(as.integer(issue$context[1]), issue$line)
})

test_that("truncation keeps head and tail", {
  tmp <- local_log()
  path <- file.path(tmp, "big.log")
  bs_write_text(path, paste0(paste("line", 1:60000, collapse = "\n"), "\n"))
  payload <- bs_log_load(path)
  expect_true(payload$truncated)
  rows <- unclass(payload$lines)
  expect_length(rows$n, 50000L)
  expect_identical(rows$n[1], 1L)
  expect_identical(rows$n[50000], 60000L)
})

test_that("an append is read incrementally", {
  tmp <- local_log()
  path <- file.path(tmp, "run.log")
  file.copy(MIXED, path)
  bs_log_load(path)
  full <- .bs_log_cache$counter[["full"]]
  inc <- .bs_log_cache$counter[["incremental"]]
  Sys.sleep(0.01)
  cat(paste0("NOTE: extra ", 0:9, "\n", collapse = ""), file = path, append = TRUE)
  payload <- bs_log_load(path)
  expect_identical(.bs_log_cache$counter[["full"]], full)
  expect_identical(.bs_log_cache$counter[["incremental"]], inc + 1L)
  rows <- unclass(payload$lines)
  expect_identical(rows$t[length(rows$t)], "NOTE: extra 9")
  tail <- bs_log_load(path, tail = 5L)
  expect_length(unclass(tail$lines)$n, 5L)
  expect_identical(tail$counts$errors, 1L)
})

test_that("a rewritten, larger log is read in full", {
  tmp <- local_log()
  path <- file.path(tmp, "run.log")
  bs_write_text(path, "NOTE: old run line 1\nNOTE: old run line 2\n")
  bs_log_load(path)
  Sys.sleep(0.01)
  bs_write_text(path, paste0("NOTE: new run line ", 1:5, "\n", collapse = ""))
  payload <- bs_log_load(path)
  expect_identical(unclass(payload$lines)$t, paste0("NOTE: new run line ", 1:5))
})

test_that("a rewritten, smaller then larger log equals the new file", {
  tmp <- local_log()
  path <- file.path(tmp, "run.log")
  bs_write_text(path, paste0("NOTE: first ", 1:6, "\n", collapse = ""))
  bs_log_load(path)
  bs_write_text(path, "WARNING: short\n")
  expect_identical(unclass(bs_log_load(path)$lines)$t, "WARNING: short")
  bs_write_text(path, paste0("NOTE: third ", 1:9, "\n", collapse = ""))
  expect_identical(unclass(bs_log_load(path)$lines)$t, paste0("NOTE: third ", 1:9))
})

test_that("an append that continues an error matches a full parse", {
  tmp <- local_log()
  path <- file.path(tmp, "grow.log")
  bs_write_text(path, "NOTE: start\nERROR: broken step\n")
  bs_log_load(path)
  Sys.sleep(0.01)
  cat("       continued detail\nNOTE: after\n", file = path, append = TRUE)
  incremental <- bs_log_load(path)
  bs_log_clear_cache()
  full <- bs_log_load(path)
  expect_identical(unclass(incremental$lines)$l, c("note", "error", "error", "note"))
  expect_identical(bs_to_json(incremental$lines), bs_to_json(full$lines))
  expect_identical(bs_to_json(incremental$issues), bs_to_json(full$issues))
})

test_that("a CRLF log gives the same result as LF", {
  tmp <- local_log()
  lf <- file.path(tmp, "lf.log")
  crlf <- file.path(tmp, "crlf.log")
  text <- paste(readLines(MIXED, warn = FALSE), collapse = "\n")
  bs_write_text(lf, paste0(text, "\n"))
  bs_write_text(crlf, paste0(gsub("\n", "\r\n", text, fixed = TRUE), "\r\n"))
  a <- bs_log_load(lf)
  b <- bs_log_load(crlf)
  a$logPath <- b$logPath <- a$modifiedAt <- b$modifiedAt <- ""
  expect_identical(bs_to_json(a), bs_to_json(b))
})

test_that("a missing log", {
  payload <- bs_log_load("/no/such/file.log")
  expect_false(payload$found)
  expect_null(bs_log_summarize("/no/such/file.log"))
})

test_that("code logs group Python tracebacks and recognise R warnings", {
  tmp <- local_log()
  py <- file.path(tmp, "python.log")
  bs_write_text(py, 'Traceback (most recent call last):\n  File "x.py", line 1\nValueError: boom\n')
  log <- bs_log_load(py, language = "python")
  expect_identical(log$counts$errors, 1L)
  expect_identical(as.integer(unlist(log$lineNumbers$error)), 1L)
  expect_true(all(unclass(log$lines)$l == "error"))
  r <- file.path(tmp, "r.log")
  bs_write_text(r, "Warning message:\ncareful\nError: boom\nExecution halted\n")
  log <- bs_log_load(r, language = "r")
  expect_identical(log$counts$warnings, 1L)
  expect_identical(log$counts$errors, 1L)
  expect_identical(log$actionable, list(errors = 1L, warnings = 1L))
  expect_identical(bs_code_log_summary(r, "r")$counts, log$counts)
})

test_that("R and Python log summaries report unique RTF outputs with existence", {
  root <- local_log()
  output <- file.path(root, "t.rtf"); missing <- file.path(root, "gone.rtf")
  bs_write_text(output, "{\\rtf1 test}\n")
  log <- file.path(root, "r.log")
  bs_write_text(log, paste0("Created: ", output, " \nCreated: ", output, "\nCreated: ", missing,
    "\nRead: ", root, "/read.rtf\nCreated: ", root, "/ignore.txt\n"))
  for (language in c("r", "python")) {
    outputs <- lapply(bs_code_log_summary(log, language)$outputs, function(x) {
      x$path <- bs_same_path(x$path)
      x
    })
    expect_identical(outputs, list(
      list(kind = "rtf", path = bs_same_path(output), exists = TRUE),
      list(kind = "rtf", path = bs_same_path(missing), exists = FALSE)))
  }
})

test_that("R and Python Created: lines use the note level", {
  root <- local_log()
  path <- file.path(root, "created.log")
  bs_write_text(path, paste(c("Created: /home/analyst/R/study/DM.csv",
    "Created: /home/analyst/R/study/MH.sas7bdat (13 rows, 10 variables)",
    "Read: /x/dm.rds", "Warning message:"), collapse = "\n"))
  log <- bs_log_load(path, language = "r")
  expect_identical(unclass(log$lines)$l, c("note", "note", "plain", "warning"))
  expect_identical(log$counts$notes, 2L)
  expect_identical(as.integer(unlist(log$lineNumbers$note)), 1:2)
  expect_identical(log$actionable, list(errors = 0L, warnings = 1L))
  expect_identical(length(log$issues), 1L)
  expect_identical(bs_code_log_summary(path, "r")$counts$notes, 2L)
  py <- bs_log_load(path, language = "python")
  expect_identical(unclass(py$lines)$l[1:3], c("note", "note", "plain"))
  expect_identical(py$counts$notes, 2L)
  expect_identical(py$actionable, list(errors = 0L, warnings = 0L))
  expect_length(py$issues, 0L)
  bs_write_text(path, paste(c("Traceback (most recent call last):", "  Created: x", "ValueError: boom",
    "  Created: /x/report.rtf", "Created: ", "Created:", "Created: /x/Warning: report.csv"), collapse = "\n"))
  py <- bs_log_load(path, language = "python")
  expect_identical(unclass(py$lines)$l, c("error", "error", "error", "note", "plain", "plain", "warning"))
  expect_identical(py$counts$notes, 1L)
  expect_identical(as.integer(unlist(py$lineNumbers$note)), 4L)
  expect_identical(py$actionable, list(errors = 1L, warnings = 1L))
  expect_length(py$issues, 2L)
})

test_that("summary cache avoids re-reading more than 64 unchanged logs", {
  root <- local_log()
  paths <- file.path(root, paste0("p", seq_len(70), ".log"))
  for (path in paths) bs_write_text(path, "NOTE: first run\n")
  for (path in paths) bs_log_summarize(path)
  before <- .bs_log_cache$counter[["full"]]
  for (path in paths) bs_log_summarize(path)
  expect_identical(.bs_log_cache$counter[["full"]], before)
  bs_write_text(paths[1], "ERROR: rewritten log with a new error\n")
  summary <- bs_log_summarize(paths[1])
  expect_identical(.bs_log_cache$counter[["full"]], before + 1L)
  expect_identical(summary$counts$errors, 1L)
})

test_that("R and Python summaries also survive full-line cache eviction", {
  root <- local_log()
  paths <- file.path(root, paste0("code", seq_len(70), ".log"))
  for (path in paths) bs_write_text(path, "Created: /tmp/output.csv\n")
  for (language in c("r", "python")) {
    for (path in paths) bs_code_log_summary(path, language)
    before <- .bs_log_cache$counter[["full"]]
    for (path in paths) expect_identical(bs_code_log_summary(path, language)$counts$notes, 1L)
    expect_identical(.bs_log_cache$counter[["full"]], before)
  }
  bs_log_clear_cache()
  expect_length(.bs_log_summary_cache$order, 0L)
})

test_that("summary cache evicts oldest entries and invalidates modified logs", {
  root <- local_log()
  env <- environment(bs_log_summarize)
  original <- env$BS_LOG_SUMMARY_CACHE_MAX
  withr::defer(assign("BS_LOG_SUMMARY_CACHE_MAX", original, envir = env))
  assign("BS_LOG_SUMMARY_CACHE_MAX", 2L, envir = env)
  paths <- file.path(root, paste0("small", 1:3, ".log"))
  for (path in paths) { bs_write_text(path, "NOTE: hello\n"); bs_log_summarize(path) }
  expect_identical(.bs_log_summary_cache$order, paths[2:3])
  expect_null(.bs_log_summary_cache$entries[[paths[1]]])
  bs_write_text(paths[3], "ERROR: boom\n")
  Sys.setFileTime(paths[3], Sys.time() + 2)
  expect_identical(bs_log_summarize(paths[3])$counts$errors, 1L)
})

test_that("R log lines that only begin with the word Error are not errors", {
  path <- file.path(bs_tmpdir(), "words.log")
  cases <- c("Error bars drawn" = 0L, "Error rate: 5%" = 0L, "Errors: 0" = 0L, "Error: boom" = 1L,
             "Error : boom" = 1L, "Error in f(x) : boom" = 1L, "Error in `f()`:" = 1L)
  for (text in names(cases)) {
    bs_write_text(path, paste0(text, "\n"))
    expect_identical(bs_code_log_summary(path, "r")$actionable$errors, cases[[text]], info = text)
  }
})
