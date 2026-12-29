# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Scheduler: test_scheduler.py case for case (injected clock), plus the
# R edition's firing lock, later re-arming and OS / Connect commands.

at <- function(text) bs_dt_parse(paste0(text, "-04:00"))

sched_payload <- function(...) {
  base <- list(type = "daily", time = "02:00", startDate = "2026-10-20", endDate = "2026-12-31")
  rec <- utils::modifyList(base, list(...))
  list(name = "Nightly", studyRoot = "/studies/xyz101", recurrence = rec,
       selection = list(mode = "classes", classes = list("sdtm")))
}

recorder <- function() {
  e <- new.env()
  e$started <- character(0)
  e$fn <- function(rec) {
    e$started <- c(e$started, rec$id)
    paste0("r-", length(e$started))
  }
  e
}

test_that("fires once across the minute gap", {
  ctx <- bs_test_ctx()
  rec <- bs_sched_save(sched_payload(), at("2026-10-19T12:00:00"))
  expect_identical(rec$nextRunAt, "2026-10-20T02:00:00-04:00")
  runs <- recorder()
  ctx$clock <- function() at("2026-10-20T01:59:59.900000")
  expect_length(bs_scheduler_tick(ctx, runs$fn), 0L)
  ctx$clock <- function() at("2026-10-20T02:01:00.200000")
  expect_length(bs_scheduler_tick(ctx, runs$fn), 1L)
  expect_length(bs_scheduler_tick(ctx, runs$fn), 0L)
  expect_identical(runs$started, rec$id)
  saved <- bs_sched_get(rec$id)
  expect_identical(saved$nextRunAt, "2026-10-21T02:00:00-04:00")
  expect_identical(saved$history[[1]]$result, "started")
  expect_identical(saved$lastRunId, "r-1")
})

test_that("weekly Mon and Thu", {
  rec <- bs_sched_normalize(sched_payload(type = "weekly", daysOfWeek = list("Thu", "Mon")), at("2026-10-19T12:00:00"))
  cursor <- at("2026-10-19T12:00:00")
  fires <- character(0)
  for (i in 1:6) {
    cursor <- bs_sched_next_fire(rec, cursor)
    fires <- c(fires, format(bs_dt_date(cursor)))
  }
  expect_identical(fires, c("2026-10-22", "2026-10-26", "2026-10-29", "2026-11-02", "2026-11-05", "2026-11-09"))
  expect_identical(rec$summaryText, "Runs every Monday and Thursday at 2:00 AM, from October 20, 2026 to December 31, 2026.")
})

test_that("monthly day 31 is clamped to 28 and fires in February", {
  rec <- bs_sched_normalize(sched_payload(type = "monthly", dayOfMonth = 31L, endDate = "2027-03-31"), at("2026-10-19T12:00:00"))
  expect_identical(rec$recurrence$dayOfMonth, 28L)
  expect_identical(format(bs_dt_date(bs_sched_next_fire(rec, at("2027-02-01T00:00:00")))), "2027-02-28")
})

test_that("interval and weekdays", {
  rec <- bs_sched_normalize(sched_payload(interval = 3L), at("2026-10-19T12:00:00"))
  expect_identical(format(bs_dt_date(bs_sched_next_fire(rec, at("2026-10-20T03:00:00")))), "2026-10-23")
  rec <- bs_sched_normalize(sched_payload(weekdaysOnly = TRUE), at("2026-10-19T12:00:00"))
  expect_identical(format(bs_dt_date(bs_sched_next_fire(rec, at("2026-10-23T03:00:00")))), "2026-10-26")
})

test_that("an overlap is recorded as skipped-overlap", {
  ctx <- bs_test_ctx()
  rec <- bs_sched_save(sched_payload(), at("2026-10-19T12:00:00"))
  ctx$clock <- function() at("2026-10-20T02:00:05")
  busy <- function(r) bs_run_conflict("r-active")
  bs_scheduler_tick(ctx, busy)
  h <- bs_sched_get(rec$id)$history[[1]]
  expect_identical(h$result, "skipped-overlap")
  expect_identical(h$runId, "r-active")
  expect_identical(h$detail, "a run is already active for this study: r-active")
})

test_that("a missed run fires once at startup when asked", {
  ctx <- bs_test_ctx()
  body <- sched_payload()
  body$missedRunPolicy <- "run-once"
  rec <- bs_sched_save(body, at("2026-10-19T12:00:00"))
  runs <- recorder()
  ctx$clock <- function() at("2026-10-22T09:00:00")
  changed <- bs_scheduler_startup(ctx, runs$fn)
  expect_length(changed, 1L)
  history <- vapply(bs_sched_get(rec$id)$history, `[[`, character(1), "result")
  expect_identical(history, c("started", "missed"))
  expect_length(runs$started, 1L)
})

test_that("validation messages", {
  now <- at("2026-10-19T12:00:00")
  expect_error(bs_sched_normalize(sched_payload(startDate = "2026-11-20", endDate = "2026-11-10"), now), "End Date must be after Start Date")
  expect_error(bs_sched_normalize(sched_payload(startDate = "2026-10-01"), now), "Start Date and Time must be after")
  expect_error(bs_sched_normalize(sched_payload(type = "weekly", daysOfWeek = list()), now), "At least one day of week")
})

test_that("a schedule with no end runs past ninety days", {
  rec <- bs_sched_normalize(sched_payload(endDate = ""), at("2026-10-19T12:00:00"))
  expect_identical(rec$recurrence$endDate, "")
  expect_identical(rec$summaryText, "Runs every day at 2:00 AM, from October 20, 2026.")
  next_run <- bs_sched_next_fire(rec, at("2027-02-01T03:00:00"))
  expect_identical(format(bs_dt_date(next_run)), "2027-02-02")
})

test_that("an open-ended Windows command quotes the sanitized name", {
  raw <- sched_payload(endDate = "")
  raw$name <- 'a"b & sample'
  rec <- bs_sched_normalize(raw, at("2026-10-19T12:00:00"))
  run <- list(exe = "C:/R/bin/Rscript.exe", script = "C:/bs/bs_cli.R")
  command <- bs_sched_os_command(rec, "windows", run)$command
  expect_match(command, '/TN "Batch Studio\\a-b & sample" /TR ', fixed = TRUE)
  expect_false(grepl(" /ED ", command, fixed = TRUE))
  expect_identical(rec$name, raw$name)
})

test_that("OS commands for the R edition", {
  ctx <- bs_test_ctx()
  rec <- bs_sched_normalize(sched_payload(type = "weekly", daysOfWeek = list("Mon", "Thu")), at("2026-10-19T12:00:00"))
  run <- list(exe = "/usr/lib/R/bin/Rscript", script = "/opt/bs/bs_cli.R", extra = character(0))
  cron <- bs_sched_os_command(rec, "linux", run)
  expect_true(startsWith(cron$command, "0 2 * * 1,4 /usr/lib/R/bin/Rscript /opt/bs/bs_cli.R run --schedule s-"))
  win <- bs_sched_os_command(rec, "windows", list(exe = "C:/R/bin/Rscript.exe", script = "C:/bs/bs_cli.R", extra = character(0)))
  expect_match(win$command, "/SC WEEKLY /D MON,THU /ST 02:00", fixed = TRUE)
  expect_match(win$command, "/TR \"\\\"C:/R/bin/Rscript.exe\\\" \\\"C:/bs/bs_cli.R\\\" run --schedule", fixed = TRUE)
  connect <- bs_sched_os_command(rec, "connect", NULL, ctx$cfg)
  expect_match(connect$command, "bs_cli_main(c(\"run\", \"--schedule\", ", fixed = TRUE)
  expect_match(connect$command, "BATCH_STUDIO_DATA_DIR", fixed = TRUE)
})

test_that("two processes firing the same due time start one run", {
  ctx <- bs_test_ctx()
  rec <- bs_sched_save(sched_payload(), at("2026-10-19T12:00:00"))
  runs <- recorder()
  now <- at("2026-10-20T02:00:01")
  first <- bs_sched_fire(ctx, rec, now, runs$fn)
  second <- bs_sched_fire(ctx, rec, now, runs$fn)
  expect_false(is.null(first))
  expect_null(second)
  expect_length(runs$started, 1L)
})

test_that("poke re-arms the later loop and the tick fires a due schedule", {
  ctx <- bs_test_ctx()
  bs_sched_save(sched_payload(), at("2026-10-19T12:00:00"))
  runs <- recorder()
  ctx$clock <- function() at("2026-10-20T02:00:30")
  local_fire <- function(ctx, rec, now, start_fn = NULL) {
    stop("unused")
  }
  ctx$scheduler_on <- TRUE
  withr::defer(bs_scheduler_stop(ctx))
  env <- environment(bs_scheduler_arm)
  original <- env$bs_scheduled_start
  assign("bs_scheduled_start", function(ctx, rec) runs$fn(rec), envir = env)
  withr::defer(assign("bs_scheduled_start", original, envir = env))
  bs_scheduler_poke(ctx)
  expect_false(is.null(ctx$later))
  later::run_now(1)
  expect_length(runs$started, 1L)
  expect_false(is.null(ctx$later))           # re-armed for the next due time
})

test_that("the schedule API: save, list, enable, os-command, delete, and the Connect tab", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  body <- list(name = "Nightly SDTM", studyRoot = root,
               recurrence = list(type = "daily", time = "02:00", startDate = "2099-01-01", endDate = "2099-12-31"),
               selection = list(mode = "classes", classes = list("sdtm")))
  r <- bs_call(ctx, "POST", "/api/schedules", body, session = fake_session("jdoe"))
  expect_identical(r$status, 200L)
  id <- r$body$id
  expect_identical(r$body$user$id, "jdoe")
  expect_identical(substr(r$body$nextRunAt, 1, 16), "2099-01-01T02:00")
  expect_length(bs_call(ctx, "GET", "/api/schedules", query = list(root = root))$body$schedules, 1L)
  r <- bs_call(ctx, "POST", paste0("/api/schedules/", id, "/enable"), list(enabled = FALSE))
  expect_false(r$body$enabled)
  expect_identical(r$body$nextRunAt, "")
  cmd <- bs_call(ctx, "GET", paste0("/api/schedules/", id, "/os-command"), query = list(os = "linux"))$body
  expect_match(cmd$command, paste0(" run --schedule ", id), fixed = TRUE)
  expect_match(cmd$command, "bs_cli.R", fixed = TRUE)
  expect_match(cmd$command, "--data-dir", fixed = TRUE)
  connect <- bs_call(ctx, "GET", paste0("/api/schedules/", id, "/os-command"), query = list(os = "connect"))$body
  expect_identical(connect$os, "connect")
  expect_identical(bs_call(ctx, "DELETE", paste0("/api/schedules/", id))$status, 200L)
  expect_identical(bs_call(ctx, "GET", paste0("/api/schedules/", id))$status, 404L)
})

test_that("run-now starts the schedule's programs through a worker", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study(fake = "sleep=0.05 exit=0")
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")))
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  body <- list(name = "Nightly SDTM", studyRoot = root,
               recurrence = list(type = "daily", time = "02:00", startDate = "2099-01-01", endDate = "2099-12-31"),
               selection = list(mode = "classes", classes = list("sdtm")))
  id <- bs_call(ctx, "POST", "/api/schedules", body)$body$id
  r <- bs_call(ctx, "POST", paste0("/api/schedules/", id, "/run-now"))
  expect_identical(r$status, 201L)
  record <- bs_wait_run(r$body$runId, 60)
  expect_identical(vapply(record$programs, `[[`, character(1), "name"), c("ts.sas", "dm.sas", "ex.sas", "ae.sas"))
  expect_identical(record$source, paste0("schedule:", id))
})

test_that("weekdays only stays off weekends in both OS commands", {
  rec <- bs_sched_normalize(sched_payload(weekdaysOnly = TRUE), at("2026-10-19T12:00:00"))
  run <- list(exe = "Rscript", script = "bs_cli.R")
  expect_match(bs_sched_os_command(rec, "windows", run)$command, " /SC WEEKLY /D MON,TUE,WED,THU,FRI ", fixed = TRUE)
  expect_match(bs_sched_os_command(rec, "linux", run)$command, " * * 1-5 ", fixed = TRUE)
})
