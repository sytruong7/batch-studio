# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# The Python engine through reticulate, with Python run workers.
# Skipped when reticulate or Python 3.9+ is unavailable (the documented guard).

py_study <- function(fake = "sleep=0.3 exit=0", env = parent.frame()) {
  skip_if_not(bs_py_ok(), "reticulate or Python 3.9+ is not available")
  ctx <- bs_test_ctx(engine = "python", env = env)
  root <- bs_temp_study(fake = fake, env = env)
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("python")), .local_envir = env)
  r <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(r$status, 200L)
  list(ctx = ctx, root = root)
}

test_that("version reports the python engine", {
  s <- py_study()
  v <- bs_call(s$ctx, "GET", "/api/version")$body
  expect_identical(v$engine, "python")
  expect_match(v$python, "^3\\.")
})

test_that("run lifecycle: 201, 409 while running, finished with 9 rows, lock released", {
  s <- py_study()
  body <- list(root = s$root, programs = bs_arr(BS_ORDER), options = list(executionMode = "waves", maxWorkers = 4L))
  r <- bs_call(s$ctx, "POST", "/api/runs", body)
  expect_identical(r$status, 201L)
  run_id <- r$body$runId
  conflict <- bs_call(s$ctx, "POST", "/api/runs", list(root = s$root, programs = list("ts.sas")))
  expect_identical(conflict$status, 409L)
  expect_identical(conflict$body$activeRunId, run_id)
  record <- bs_wait_run(run_id, 60)
  expect_identical(record$status, "finished")
  expect_identical(record$summary$ran, 9L)
  expect_false(file.exists(bs_lock_path(s$root)))
  listed <- bs_call(s$ctx, "GET", "/api/runs", query = list(root = s$root))$body
  expect_identical(listed$runs[[1]]$runId, run_id)
  expect_null(listed$active)
})

test_that("cancel mid-run: Cancelled within 8 s", {
  s <- py_study()
  s$ctx$cfg$cancel_backstop <- FALSE
  xyz101_set_fake(s$root, "ts.sas", "sleep=30 exit=0")
  r <- bs_call(s$ctx, "POST", "/api/runs", list(root = s$root, programs = bs_arr(BS_ORDER),
                                                 options = list(executionMode = "sequential")))
  run_id <- r$body$runId
  deadline <- Sys.time() + 20
  repeat {
    rec <- bs_run_get(run_id)
    if (identical(rec$programs[[1]]$status, "Running") || Sys.time() > deadline) break
    Sys.sleep(0.1)
  }
  t0 <- Sys.time()
  expect_identical(bs_call(s$ctx, "POST", paste0("/api/runs/", run_id, "/cancel"))$status, 200L)
  record <- bs_wait_run(run_id, 15)
  expect_lt(as.numeric(Sys.time() - t0, units = "secs"), 8)
  expect_identical(record$status, "cancelled")
  expect_false(file.exists(bs_lock_path(s$root)))
})

test_that("a violation is a 400 from the Python router", {
  s <- py_study(fake = "sleep=0.05 exit=0")
  bad <- c("adae.sas", setdiff(BS_ORDER, "adae.sas"))
  r <- bs_call(s$ctx, "POST", "/api/runs", list(root = s$root, programs = bs_arr(bad), orderMode = "manual"))
  expect_identical(r$status, 400L)
  expect_identical(r$body$error, "order violations")
})

test_that("os-command keeps the Python command; connect is answered in R", {
  s <- py_study(fake = "")
  body <- list(name = "Nightly", studyRoot = s$root,
               recurrence = list(type = "daily", time = "02:00", startDate = "2099-01-01", endDate = "2099-12-31"),
               selection = list(mode = "classes", classes = list("sdtm")))
  id <- bs_call(s$ctx, "POST", "/api/schedules", body)$body$id
  cmd <- bs_call(s$ctx, "GET", paste0("/api/schedules/", id, "/os-command"), query = list(os = "linux"))$body
  expect_match(cmd$command, "batch_studio.py run --schedule", fixed = TRUE)
  connect <- bs_call(s$ctx, "GET", paste0("/api/schedules/", id, "/os-command"), query = list(os = "connect"))$body
  expect_match(connect$command, "bs_cli_main", fixed = TRUE)
})
