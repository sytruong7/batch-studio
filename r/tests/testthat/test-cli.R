# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Headless CLI: test_launcher.py's CLI cases and exit codes.

cli <- function(args, env = character(0)) {
  processx::run(bs_rscript(), c(file.path(bs_test_app_dir, "bs_cli.R"), args), error_on_status = FALSE,
                env = c("current", env), timeout = 180)
}

test_that("run exit codes 0 and 2 with the Python wording", {
  root <- bs_temp_study(fake = "sleep=0.05 exit=0")
  data <- file.path(bs_tmpdir(), "data")
  env <- c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r"), LC_ALL = "C.UTF-8")
  ok <- cli(c("--data-dir", data, "run", "--root", root, "--classes", "sdtm", "--mode", "waves", "--workers", "4"), env)
  expect_identical(ok$status, 0L, info = paste(ok$stdout, ok$stderr))
  expect_match(ok$stdout, "Done: 4 ran, 0 error(s), 0 skipped", fixed = TRUE)
  expect_match(ok$stdout, "^Run r-[0-9]{8}-[0-9]{6}-[0-9a-f]{4} started for ")
  xyz101_set_fake(root, "dm.sas", "sleep=0.05 exit=2 error=1")
  bad <- cli(c("--data-dir", data, "run", "--root", root), env)
  expect_identical(bad$status, 2L, info = paste(bad$stdout, bad$stderr))
  expect_match(bad$stdout, "Skipped    adsl.sas (upstream failed: dm.sas)", fixed = TRUE)
})

test_that("run needs --root or --schedule (exit 3); usage errors exit 2", {
  data <- file.path(bs_tmpdir(), "data")
  out <- cli(c("--data-dir", data, "run"))
  expect_identical(out$status, 3L)
  expect_match(out$stderr, "run needs --root or --schedule", fixed = TRUE)
  out <- cli(c("--data-dir", data, "run", "--mode", "fast"))
  expect_identical(out$status, 2L)
  out <- cli(c("--data-dir", data, "run", "--schedule", "s-00000000"))
  expect_identical(out$status, 3L)
  expect_match(out$stderr, "schedule s-00000000 not found", fixed = TRUE)
})

test_that("a held lock makes run exit 3", {
  root <- bs_temp_study(fake = "sleep=0.05 exit=0")
  data <- file.path(bs_tmpdir(), "data")
  bs_configure(data)
  bs_write_json(bs_lock_path(bs_norm_root(root)), list(runId = "r-held", pid = Sys.getpid(), host = bs_host(), startedAt = bs_now_iso()))
  bs_write_json(bs_run_file(bs_norm_root(root), "r-held"), list(runId = "r-held", status = "running", programs = list()))
  out <- cli(c("--data-dir", data, "run", "--root", root), c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")))
  expect_identical(out$status, 3L)
  expect_match(out$stderr, "a run is already active for this study: r-held", fixed = TRUE)
})

test_that("check and plan", {
  root <- bs_temp_study()
  data <- file.path(bs_tmpdir(), "data")
  out <- cli(c("--data-dir", data, "check"))
  expect_identical(out$status, 0L, info = out$stderr)
  expect_match(out$stdout, "App files: all present", fixed = TRUE)
  out <- cli(c("--data-dir", data, "plan", "--root", root))
  expect_identical(out$status, 0L, info = out$stderr)
  expect_match(out$stdout, "wave 1: adsl.sas [adam]", fixed = TRUE)
  out <- cli(c("--data-dir", data, "plan", "--root", root, "--json"))
  expect_identical(bs_from_json(out$stdout)$order[[5]], "adsl.sas")
})

test_that("plan on a missing folder reports the path and exits 3", {
  root <- bs_norm_root(file.path(bs_tmpdir(), "missing"))
  data <- file.path(bs_tmpdir(), "data")
  for (mode in list(character(0), "--json")) {
    out <- cli(c("--data-dir", data, "plan", "--root", root, mode))
    expect_identical(out$status, 3L)
    expect_identical(out$stdout, "")
    expect_identical(trimws(out$stderr), paste0("ERROR: study folder not found: ", root))
  }
})

test_that("the launcher rejects invalid ports before serving", {
  for (port in c("abc", "0", "70000")) {
    args <- c(file.path(bs_test_app_dir, "run_batch_studio.R"), "--no-open", "--no-scheduler",
              "--data-dir", bs_tmpdir(), "--port", port)
    out <- processx::run(bs_rscript(), args, error_on_status = FALSE, timeout = 20)
    expect_identical(out$status, 2L, info = paste(out$stdout, out$stderr))
    expect_match(out$stdout, "usage: run_batch_studio.R", fixed = TRUE)
    expect_match(out$stderr, paste0("error: argument --port: invalid int value: '", port, "'"), fixed = TRUE)
  }
})

test_that("check and plan use the study language", {
  root <- bs_tmpdir()
  data <- file.path(bs_tmpdir(), "data")
  bs_write_text(file.path(root, "a.R"), 'saveRDS(1, "a.rds")')
  bs_write_text(file.path(root, "b.R"), 'x <- readRDS("a.rds")')
  bs_save_study_language(root, "r")
  out <- cli(c("--data-dir", data, "check", "--root", root))
  expect_identical(out$status, 0L, info = out$stderr)
  expect_match(out$stdout, ": 2 programs, 0 with logs", fixed = TRUE)
  out <- cli(c("--data-dir", data, "plan", "--root", root))
  expect_identical(out$status, 0L, info = out$stderr)
  expect_match(out$stdout, "wave 0: a.R [", fixed = TRUE)
  expect_match(out$stdout, "wave 1: b.R [", fixed = TRUE)
  py_root <- bs_tmpdir()
  bs_write_text(file.path(py_root, "x.py"), 'x = 1')
  bs_save_study_language(py_root, "python")
  out <- cli(c("--data-dir", data, "check", "--root", py_root))
  expect_identical(out$status, 0L, info = out$stderr)
  expect_match(out$stdout, ": 1 programs", fixed = TRUE)
})

test_that("run --schedule fires that schedule now, once per minute", {
  root <- bs_temp_study(fake = "sleep=0.05 exit=0")
  data <- file.path(bs_tmpdir(), "data")
  ctx <- bs_test_ctx(data_dir = data)
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  body <- list(name = "Nightly SDTM", studyRoot = root,
               recurrence = list(type = "daily", time = "02:00", startDate = "2099-01-01", endDate = "2099-12-31"),
               selection = list(mode = "classes", classes = list("sdtm")))
  id <- bs_call(ctx, "POST", "/api/schedules", body)$body$id
  env <- c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r"))
  out <- cli(c("--data-dir", data, "run", "--schedule", id), env)
  expect_identical(out$status, 0L, info = paste(out$stdout, out$stderr))
  expect_match(out$stdout, "Done: 4 ran", fixed = TRUE)
  again <- cli(c("--data-dir", data, "run", "--schedule", id), env)
  if (again$status == 3L) {
    expect_match(again$stderr, "already fired this minute", fixed = TRUE)
  } else {
    expect_identical(again$status, 0L)            # the minute rolled over between the two calls
  }
})

test_that("selftest answers", {
  out <- cli("selftest")
  expect_identical(out$status, 0L)
  expect_match(out$stdout, "selftest ok")
})
