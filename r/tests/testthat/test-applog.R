# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# App logging through real detached R workers, using fake SAS only.
applog_study <- function(log_file, env = parent.frame()) {
  ctx <- bs_test_ctx(log_file = log_file, env = env)
  root <- bs_temp_study(fake = "sleep=0.05 exit=0", env = env)
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")), .local_envir = env)
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  list(ctx = ctx, root = root)
}

applog_run <- function(s, policy = "skip-dependents") {
  reply <- bs_call(s$ctx, "POST", "/api/runs", list(root = s$root, programs = bs_arr(BS_ORDER),
    options = list(executionMode = "sequential", failurePolicy = policy, maxWorkers = 1L)))
  expect_identical(reply$status, 201L)
  record <- bs_wait_run(reply$body$runId, 60)
  s$ctx$workers[[record$runId]]$wait(10000)
  record
}

test_that("detached workers log commands, failures, skips and the run summary", {
  f <- file.path(bs_tmpdir(), "app.log")
  s <- applog_study(f)
  xyz101_set_fake(s$root, "adsl.sas", "sleep=0.1 exit=2 error=1")
  record <- applog_run(s)
  expect_identical(record$summary$errors, 1L)
  expect_true(file.exists(f))
  text <- if (file.exists(f)) paste(readLines(f, warn = FALSE), collapse = "\n") else ""
  expect_match(text, paste0("[run ", record$runId, "] started:"), fixed = TRUE)
  expect_match(text, "adsl.sas: command:.*-sysin.*adsl[.]sas")
  expect_match(text, "adsl.sas: Error exit=2", fixed = TRUE)
  expect_match(text, "\n    ERROR")
  expect_match(text, "adae.sas: Skipped.*upstream failed: adsl[.]sas")
  expect_match(text, "finished: 4 ran, 1 error, 4 skipped, 0 cancelled", fixed = TRUE)
})

test_that("a SAS spawn failure is explained in app.log", {
  f <- file.path(bs_tmpdir(), "app.log")
  s <- applog_study(f)
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = "/nonexistent/sas"))
  applog_run(s)
  text <- if (file.exists(f)) paste(readLines(f, warn = FALSE), collapse = "\n") else ""
  expect_match(text, "could not start SAS", fixed = TRUE)
})

test_that("bs_log without a context uses the configured log file", {
  f <- file.path(bs_tmpdir(), "app.log")
  withr::local_options(batch_studio.log_file = f)
  bs_log("x")
  expect_true(file.exists(f))
  text <- if (file.exists(f)) paste(readLines(f), collapse = "\n") else ""
  expect_match(text, "\\] x$")
})

test_that("stop policy logs cancelled rows with their reason", {
  f <- file.path(bs_tmpdir(), "app.log")
  s <- applog_study(f)
  xyz101_set_fake(s$root, "dm.sas", "sleep=0.1 exit=2 error=1")
  applog_run(s, policy = "stop")
  text <- paste(readLines(f, warn = FALSE), collapse = "\n")
  expect_match(text, "ex.sas: Cancelled reason=stopped after a failure", fixed = TRUE)
  expect_match(text, "finished: 1 ran, 1 error, 0 skipped, 7 cancelled", fixed = TRUE)
})

test_that("error diagnostics limit excerpts and ignore a stale SAS log", {
  f <- file.path(bs_tmpdir(), "app.log")
  s <- applog_study(f)
  withr::local_options(batch_studio.log_file = f)
  w <- new.env(parent = emptyenv())
  w$record <- bs_build_record(list(root = s$root, programs = list("ts.sas")),
                              programs = bs_study(s$ctx, s$root)$programs)
  w$root <- s$root
  w$run_id <- w$record$runId
  w$runfile <- bs_run_file(w$root, w$run_id)
  w$cancel <- FALSE
  log <- bs_with_suffix(w$record$programs[[1]]$path, ".log")
  bs_write_text(log, paste0(paste0("ERROR: diagnostic ", 1:8, collapse = "\n"), "\n"))
  console <- tempfile(tmpdir = dirname(f))
  bs_write_text(console, paste0(paste0("console line ", 1:30, collapse = "\n"), "\n"))
  job <- list(proc = list(wait = function(...) NULL, get_exit_status = function() 2L),
              name = "ts.sas", console = console, log = log, lst = bs_with_suffix(log, ".lst"),
              started = as.numeric(Sys.time()), timed_out = FALSE)
  expect_identical(bs_finish_one(w, job), "Error")
  lines <- readLines(f, warn = FALSE)
  expect_identical(lines[grepl("^    ERROR", lines, perl = TRUE)], paste0("    ERROR: diagnostic ", 1:5))
  expect_identical(lines[grepl("^    console line", lines, perl = TRUE)], paste0("    console line ", 11:30))
  unlink(f)
  bs_write_text(console, "")
  Sys.setFileTime(log, Sys.time() - 60)
  expect_identical(bs_finish_one(w, job), "Error")
  text <- paste(readLines(f, warn = FALSE), collapse = "\n")
  expect_match(text, "reason=log was not written", fixed = TRUE)
  expect_false(grepl("ERROR: diagnostic", text, fixed = TRUE))
})

test_that("logging remains optional and a write error does not escape", {
  withr::local_options(batch_studio.log_file = NULL)
  withr::local_envvar(c(BATCH_STUDIO_LOG_FILE = NA))
  expect_message(line <- bs_log("logging disabled"), "logging disabled")
  expect_match(line, "logging disabled$", perl = TRUE)
  f <- bs_tmpdir()
  withr::local_options(batch_studio.log_file = f)
  # Opening a directory as a file warns, but the subsequent write error is handled.
  expect_warning(expect_message(bs_log("write failure"), "write failure"))
})
