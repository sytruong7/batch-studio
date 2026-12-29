# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Run engine: test_runner.py case for case, through detached R workers and
# fake_sas.R, plus the R edition's lock file, cancel file and worker death.

run_study <- function(fake = "sleep=0.3 exit=0", env = parent.frame()) {
  ctx <- bs_test_ctx(env = env)
  root <- bs_temp_study(fake = fake, env = env)
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")), .local_envir = env)
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  list(ctx = ctx, root = root)
}

start_run <- function(s, mode = "waves", policy = "skip-dependents", workers = 4L, order = BS_ORDER, ...) {
  body <- list(root = s$root, programs = bs_arr(order),
               options = list(executionMode = mode, failurePolicy = policy, maxWorkers = workers))
  extra <- list(...)
  for (k in names(extra)) body[[k]] <- extra[[k]]
  bs_call(s$ctx, "POST", "/api/runs", body)
}

rows_of <- function(record) {
  rows <- record$programs
  names(rows) <- vapply(rows, `[[`, character(1), "name")
  rows
}

ts <- function(value) bs_dt_parse(value)$epoch

test_that("an existing executable path with spaces is a single command token", {
  executable <- file.path(withr::local_tempdir(pattern = "SAS home "), "sas.exe")
  file.create(executable)

  expect_identical(bs_split_command(executable), executable)
  expect_identical(bs_split_command(paste0('  "', executable, '"  ')), executable)
  with_options <- bs_split_command(paste0('"', executable, '" -memsize 4G'))
  expect_identical(sub('^"(.*)"$', "\\1", with_options), c(executable, "-memsize", "4G"))
  expect_identical(bs_split_command("sas -nosplash"), c("sas", "-nosplash"))
})

test_that("an invalid stored timeout is ignored", {
  bs_test_ctx()
  bs_write_json(file.path(bs_data_dir(), "settings.json"), list(timeoutMinutes = "soon"))
  expect_equal(bs_normalize_options(list(), bs_load_settings())$timeoutMinutes, 0)
})

test_that("waves never start a consumer before its producer", {
  s <- run_study()
  r <- start_run(s)
  expect_identical(r$status, 201L)
  record <- bs_wait_run(r$body$runId, 90)
  rows <- rows_of(record)
  expect_identical(unique(vapply(rows, `[[`, character(1), "status")), "Ran")
  expect_gte(ts(rows$adae.sas$startedAt), ts(rows$adsl.sas$endedAt))
  expect_gte(ts(rows$adtte.sas$startedAt), ts(rows$adae.sas$endedAt))
  expect_identical(unlist(rows$adae.sas$dependsOn), c("ae.sas", "adsl.sas"))
  expect_identical(record$status, "finished")
  saved <- bs_read_json(bs_run_file(s$root, record$runId), NULL)
  for (k in c("runId", "studyRoot", "options", "orderMode", "programs", "summary", "status")) expect_true(k %in% names(saved))
  expect_false(file.exists(bs_lock_path(s$root)))
  expect_null(bs_active_run(s$root))
})

test_that("change states", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  scan_changes <- function() {
    reply <- bs_call(s$ctx, "POST", "/api/scan", list(root = s$root))
    expect_identical(reply$status, 200L)
    setNames(lapply(reply$body$programs, function(p) p$change),
             vapply(reply$body$programs, `[[`, character(1), "name"))
  }
  fresh <- scan_changes()
  expect_true(all(vapply(fresh, identical, logical(1), "")))
  record <- bs_wait_run(start_run(s)$body$runId, 90)
  for (row in record$programs) expect_true(nzchar(bs_or(row$programModifiedAt, "")))
  after <- scan_changes()
  expect_true(all(vapply(after, identical, logical(1), "")))
  Sys.setFileTime(file.path(s$root, "pgm", "adam", "adsl.sas"), Sys.time() + 120)
  bs_write_text(file.path(s$root, "pgm", "zz.sas"), "data work.x; run;\n")
  changed <- scan_changes()
  expect_identical(changed$adsl.sas, "modified")
  expect_identical(changed$zz.sas, "new")
  expect_identical(changed$dm.sas, "")
})

test_that("change states use the last executed row, second precision and legacy times", {
  root <- bs_tmpdir()
  path <- file.path(root, "a.sas")
  bs_write_text(path, "data work.x; run;\n")
  fixed <- as.POSIXct("2026-01-01 00:00:00", tz = "UTC")
  Sys.setFileTime(path, fixed + 0.9)
  programs <- list(list(name = "a.sas", path = path))
  save_row <- function(id, row) bs_write_json(file.path(bs_runs_dir(root), paste0(id, ".json")), list(programs = list(row)))
  save_row("r-20260101-000001-abcd", list(name = "a.sas", status = "Error", programModifiedAt = "2026-01-01T02:00:00+0200"))
  save_row("r-20260101-000002-abcd", list(name = "a.sas", status = "Skipped", programModifiedAt = "2025-01-01T00:00:00+0000"))
  expect_identical(bs_change_states(root, programs)[["a.sas"]], "")
  Sys.setFileTime(path, fixed - 1)
  expect_identical(bs_change_states(root, programs)[["a.sas"]], "modified")
  save_row("r-20260101-000003-abcd", list(name = "a.sas", status = "Ran", startedAt = "2026-01-01T00:00:00+0000"))
  expect_identical(bs_change_states(root, programs)[["a.sas"]], "")
  Sys.setFileTime(path, fixed + 1)
  expect_identical(bs_change_states(root, programs)[["a.sas"]], "modified")
})

test_that("runs keep the server user", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  body <- list(root = s$root, programs = list("ts.sas"), user = list(id = "mallory"))
  first <- bs_call(s$ctx, "POST", "/api/runs", body, session = fake_session("jdoe"))
  expect_identical(first$status, 201L)
  saved <- bs_wait_run(first$body$runId, 90)
  expect_identical(saved$user$id, "jdoe")
  second <- bs_call(s$ctx, "POST", "/api/runs", body, session = fake_session("asmith"))
  expect_identical(second$status, 201L)
  bs_wait_run(second$body$runId, 90)
  all <- bs_call(s$ctx, "GET", "/api/runs", query = list(root = s$root))$body$runs
  expect_length(all, 2L)
  expect_setequal(vapply(all, function(r) r$user$id, character(1)), c("jdoe", "asmith"))
  anonymous <- saved
  anonymous$runId <- "r-20990101-000000-abcd"
  anonymous$user <- NULL
  bs_write_json(bs_run_file(s$root, anonymous$runId), anonymous)
  filtered <- bs_call(s$ctx, "GET", "/api/runs", query = list(root = s$root, user = "jdoe", limit = "1"))$body$runs
  expect_length(filtered, 1L)
  expect_identical(filtered[[1]]$runId, first$body$runId)
  expect_length(bs_call(s$ctx, "GET", "/api/runs", query = list(root = s$root, user = "JDOE"))$body$runs, 0L)
})

test_that("schedule routes use the server user and scheduled starts keep the saved owner", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  body <- list(studyRoot = s$root, name = "Nightly", type = "daily", time = "23:59", enabled = FALSE,
               startDate = format(Sys.Date() + 2, "%Y-%m-%d"), endDate = format(Sys.Date() + 3, "%Y-%m-%d"),
               selection = list(mode = "programs", programs = list("ts.sas")), user = list(id = "mallory"))
  schedule <- bs_call(s$ctx, "POST", "/api/schedules", body, session = fake_session("jdoe"))
  expect_identical(schedule$status, 200L)
  expect_identical(schedule$body$user$id, "jdoe")
  id <- bs_scheduled_start(s$ctx, schedule$body)
  record <- bs_wait_run(id, 90)
  expect_identical(record$user$id, "jdoe")
})

test_that("skip dependents only", {
  s <- run_study()
  xyz101_set_fake(s$root, "adsl.sas", "sleep=0.1 exit=2 error=1")
  rows <- rows_of(bs_wait_run(start_run(s)$body$runId, 90))
  for (name in c("adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas")) expect_identical(rows[[name]]$status, "Skipped", info = name)
  expect_identical(rows$adtte.sas$skipReason, "upstream failed: adsl.sas")
  for (name in c("ts.sas", "dm.sas", "ex.sas", "ae.sas")) expect_identical(rows[[name]]$status, "Ran", info = name)
  expect_identical(rows$adsl.sas$status, "Error")
  expect_identical(rows$adsl.sas$issues$errors, 1L)
  expect_identical(rows$ts.sas$issues$notes, as.integer(bs_log_summarize(rows$ts.sas$logPath)$counts$notes))
  expect_gte(rows$ts.sas$issues$notes, 1L)
  expect_identical(rows$adsl.sas$exitCode, 2L)
})

test_that("errors in the log fail the program even when it exits 0", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  xyz101_set_fake(s$root, "adsl.sas", "sleep=0.1 exit=0 error=1")
  rec <- bs_wait_run(start_run(s)$body$runId, 90)
  rows <- rows_of(rec)
  expect_identical(rows$adsl.sas$status, "Error")
  expect_identical(rows$adsl.sas$exitCode, 0L)
  expect_identical(rows$adsl.sas$skipReason, "errors in the log")
  expect_identical(rows$adae.sas$skipReason, "upstream failed: adsl.sas")
  expect_identical(rec$summary$errors, 1L)
})

test_that("continue runs everything", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  xyz101_set_fake(s$root, "adsl.sas", "sleep=0.1 exit=2 error=1")
  rows <- rows_of(bs_wait_run(start_run(s, mode = "sequential", policy = "continue")$body$runId, 90))
  expect_false(any(vapply(rows, `[[`, character(1), "status") == "Skipped"))
  expect_identical(rows$adae.sas$status, "Ran")
})

test_that("stop cancels the rest", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  xyz101_set_fake(s$root, "dm.sas", "sleep=0.1 exit=2 error=1")
  rows <- rows_of(bs_wait_run(start_run(s, mode = "sequential", policy = "stop")$body$runId, 90))
  expect_identical(rows$ts.sas$status, "Ran")
  expect_identical(rows$ex.sas$status, "Cancelled")
  expect_identical(rows$ex.sas$skipReason, "stopped after a failure")
})

test_that("cancel stops the run within 6 s and leaves no SAS process", {
  s <- run_study()
  s$ctx$cfg$cancel_backstop <- FALSE
  xyz101_set_fake(s$root, "ts.sas", "sleep=30 exit=0")
  pid_file <- file.path(s$root, "fake-sas.pid")
  withr::local_envvar(c(BATCH_STUDIO_TEST_FAKE_SAS_PID_FILE = pid_file))
  run_id <- start_run(s, mode = "sequential")$body$runId
  deadline <- Sys.time() + 20
  while (Sys.time() < deadline && !file.exists(pid_file)) Sys.sleep(0.1)
  expect_true(file.exists(pid_file))
  sas_process <- ps::ps_handle(scan(pid_file, what = integer(), nmax = 1L, quiet = TRUE))
  expect_true(ps::ps_is_running(sas_process))
  t0 <- Sys.time()
  r <- bs_call(s$ctx, "POST", paste0("/api/runs/", run_id, "/cancel"))
  expect_identical(r$status, 200L)
  expect_true(r$body$ok)
  record <- bs_wait_run(run_id, 15)
  expect_lt(as.numeric(Sys.time() - t0, units = "secs"), 6)
  expect_identical(record$status, "cancelled")
  expect_true(all(vapply(record$programs, `[[`, character(1), "status") %in% c("Cancelled", "Error")))
  expect_identical(rows_of(record)$ts.sas$skipReason, "cancelled")
  Sys.sleep(0.5)
  expect_false(ps::ps_is_running(sas_process))
  expect_false(file.exists(bs_lock_path(s$root)))
})

test_that("a second start conflicts with 409 and names the active run", {
  s <- run_study()
  xyz101_set_fake(s$root, "ts.sas", "sleep=3 exit=0")
  run_id <- start_run(s, mode = "sequential")$body$runId
  r <- start_run(s)
  expect_identical(r$status, 409L)
  expect_identical(r$body$activeRunId, run_id)
  listed <- bs_call(s$ctx, "GET", "/api/runs", query = list(root = s$root))$body
  expect_identical(listed$active, run_id)
  bs_call(s$ctx, "POST", paste0("/api/runs/", run_id, "/cancel"))
  bs_wait_run(run_id, 15)
})

test_that("a manual order that breaks dependencies needs confirmation", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  bad <- c("adae.sas", setdiff(BS_ORDER, "adae.sas"))
  r <- start_run(s, order = bad, orderMode = "manual")
  expect_identical(r$status, 400L)
  expect_identical(r$body$error, "order violations")
  expect_true(length(r$body$violations) > 0)
  r <- start_run(s, order = bad, orderMode = "manual", confirmViolations = TRUE)
  record <- bs_wait_run(r$body$runId, 90)
  expect_true(any(vapply(record$orderOverrides, function(o) identical(o, list(consumer = "adae.sas", producer = "adsl.sas")), logical(1))))
})

test_that("production only runs Production programs", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  dir.create(file.path(s$root, ".batchstudio"))
  bs_write_text(file.path(s$root, ".batchstudio", "status.json"), "{\"ts.sas\": \"Production\"}")
  r <- bs_call(s$ctx, "POST", "/api/runs", list(root = s$root, programs = bs_arr(BS_ORDER),
                                                 options = list(executionMode = "sequential", productionOnly = TRUE)))
  record <- bs_wait_run(r$body$runId, 60)
  expect_identical(vapply(record$programs, `[[`, character(1), "name"), "ts.sas")
  expect_length(record$excludedPrograms, 8L)
})

test_that("script export", {
  bs_test_ctx()
  root <- bs_temp_study()
  programs <- bs_scan_study(root)
  script <- bs_export_script(root, programs, BS_ORDER, "linux", "sas")
  lines <- strsplit(script, "\n", fixed = TRUE)[[1]]
  markers <- grep("^# PROGRAM:", lines)
  expect_identical(sub("^# PROGRAM: ", "", lines[markers]), BS_ORDER)
  expect_lt(max(markers), grep("^cd ", lines)[1])
  expect_identical(lengths(regmatches(script, gregexpr("-sysin", script, fixed = TRUE))), 9L)
  expect_lt(regexpr("dm.sas", script, fixed = TRUE), regexpr("adsl.sas", script, fixed = TRUE))
  bat <- bs_export_script(root, programs, BS_ORDER, "windows", "sas")
  expect_match(bat, "REM PROGRAM: dm.sas", fixed = TRUE)
  expect_match(bat, "cd /d", fixed = TRUE)
  expect_match(script, "|start|", fixed = TRUE)
  expect_match(script, "|end|", fixed = TRUE)
  expect_match(script, "progress.log", fixed = TRUE)
  expect_match(bat, "^|start^|", fixed = TRUE)
  expect_match(bat, "^|end^|", fixed = TRUE)
  expect_match(bat, "progress.log", fixed = TRUE)
})

test_that("export/script replies with text/plain", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  r <- bs_call(ctx, "POST", "/api/export/script", list(root = root, order = bs_arr(BS_ORDER), os = "linux"))
  expect_identical(r$status, 200L)
  expect_identical(r$contentType, "text/plain; charset=utf-8")
  expect_match(r$body, "^#!/bin/sh\nset -u\n")
})

test_that("study run scripts save and read back for both engines using the server OS", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  order <- BS_ORDER[1:3]
  for (engine in c("r", "python")) {
    ctx$engine <- engine
    v <- bs_call(ctx, "GET", "/api/version")
    expect_true(v$body$os %in% c("windows", "linux"))
    r <- bs_call(ctx, "POST", "/api/run-script", list(root = root, order = bs_arr(order), os = if (bs_is_windows()) "linux" else "windows"))
    expect_identical(r$status, 200L)
    if (r$status != 200L) next
    name <- if (bs_is_windows()) "batchsubmit.bat" else "batchsubmit.sh"
    path <- file.path(root, name)
    expect_identical(bs_same_path(r$body$path), bs_same_path(path))
    expect_identical(r$body$name, name)
    expect_identical(r$body$os, bs_default_os())
    expect_identical(unlist(r$body$programs), order)
    expect_true(file.exists(path))
    if (bs_is_windows()) {
      bytes <- readBin(path, "raw", n = file.info(path)$size)
      expect_match(rawToChar(bytes), "\r\n", fixed = TRUE)
    } else expect_true(bitwAnd(as.integer(file.info(path)$mode), 73L) != 0L)
    read <- bs_call(ctx, "GET", "/api/run-script", query = list(root = root))
    expect_true(read$body$found)
    expect_identical(unlist(read$body$programs), order)
    expect_length(read$body$missing, 0L)
    expect_identical(read$body$modifiedAt, bs_strftime_local(file.info(path)$mtime))
    bs_write_text(path, paste0(bs_read_text(path), "# PROGRAM: gone.sas\n"))
    read <- bs_call(ctx, "GET", "/api/run-script", query = list(root = root))
    expect_identical(unlist(read$body$missing), "gone.sas")
    unlink(path)
    expect_false(bs_call(ctx, "GET", "/api/run-script", query = list(root = root))$body$found)
    expect_identical(bs_call(ctx, "POST", "/api/run-script", list(root = dirname(root), order = list()))$status, 403L)
    expect_identical(bs_call(ctx, "GET", "/api/run-script", query = list(root = dirname(root)))$status, 403L)
  }
})

test_that("run script program markers parse in order with CRLF and escaped Windows percents", {
  expect_identical(bs_parse_run_script("@echo off\r\n REM PROGRAM: a.sas\r\n# program: b.py \r\nrem PROGRAM: tax%%.sas\r\n"), c("a.sas", "b.py", "tax%.sas"))
  expect_identical(bs_parse_run_script("#!/bin/sh\n# PROGRAM: tax%%.sas\n"), "tax%%.sas")
  expect_identical(bs_parse_run_script(""), character(0))
  bs_test_ctx()
  root <- bs_temp_study()
  programs <- bs_scan_study(root)
  expect_identical(bs_parse_run_script(bs_export_script(root, programs, character(0), "linux", "sas")), character(0))
  percent <- programs[[1]]
  percent$name <- "tax%.sas"
  bat <- bs_export_script(root, list(percent), percent$name, "windows", "sas")
  expect_match(bat, "REM PROGRAM: tax%%.sas", fixed = TRUE)
  expect_identical(bs_parse_run_script(bat), percent$name)
})

test_that("Windows run script saving uses CRLF even with a non-Windows requested OS", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  env <- environment(bs_default_os)
  original <- bs_default_os
  withr::defer(assign("bs_default_os", original, envir = env))
  assign("bs_default_os", function() "windows", envir = env)
  r <- bs_call(ctx, "POST", "/api/run-script", list(root = root, order = bs_arr(BS_ORDER), os = "linux"))
  expect_identical(r$status, 200L)
  expect_identical(r$body$name, "batchsubmit.bat")
  path <- file.path(root, "batchsubmit.bat")
  bytes <- rawToChar(readBin(path, "raw", n = file.info(path)$size))
  expect_match(bytes, "\r\n", fixed = TRUE)
  expect_false(grepl("(?<!\\r)\\n", bytes, perl = TRUE))
  read <- bs_call(ctx, "GET", "/api/run-script", query = list(root = root))
  expect_identical(unlist(read$body$programs), BS_ORDER)
})

test_that("a stale lock with a dead worker is reclaimed and its run marked", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  old <- bs_build_record(list(root = s$root, programs = list("ts.sas")), programs = bs_study(s$ctx, s$root)$programs)
  old$status <- "running"
  bs_write_json(bs_run_file(s$root, old$runId), old)
  dead <- processx::process$new(bs_rscript(), c("-e", "invisible(0)"))
  dead$wait()
  bs_write_json(bs_lock_path(s$root), list(runId = old$runId, pid = dead$get_pid(), host = bs_host(), startedAt = bs_now_iso()))
  r <- start_run(s, mode = "sequential", order = "ts.sas")
  expect_identical(r$status, 201L)
  marked <- bs_read_json(bs_run_file(s$root, old$runId), NULL)
  expect_identical(marked$status, "finished")
  expect_identical(marked$programs[[1]]$status, "Error")
  expect_identical(marked$programs[[1]]$skipReason, "worker stopped")
  bs_wait_run(r$body$runId, 60)
})

test_that("an R-written record loads through the Python edition's runner.get", {
  skip_if_not(nzchar(bs_find_python("")), "Python is not available")
  s <- run_study(fake = "sleep=0.05 exit=0")
  record <- bs_wait_run(start_run(s, mode = "sequential", order = c("ts.sas", "dm.sas"))$body$runId, 60)
  code <- sprintf(paste0("import sys; sys.path.insert(0, %s); import store, runner; store.configure(%s); ",
                         "r = runner.get(%s); print(r['status'], r['summary']['ran'], len(r['programs']))"),
                  deparse(file.path(bs_test_app_dir, "python")), deparse(bs_data_dir()), deparse(record$runId))
  out <- processx::run(bs_find_python(""), c("-c", code))
  expect_identical(trimws(out$stdout), "finished 2 2")
})

test_that("R studies run with Rscript, preserve logs and skip failed dependents", {
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")))
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_save_study_language(root, "r")
  bs_save_settings(list(rExecutable = bs_quote_path(bs_rscript()), rOptions = "--vanilla"))
  bs_write_text(file.path(root, "ok.R"), 'cat("hi\\n")\n')
  bs_write_text(file.path(root, "bad.R"), 'saveRDS(1, "result.rds"); stop("boom")\n')
  bs_write_text(file.path(root, "dependent.R"), 'readRDS("result.rds"); cat("should not run\\n")\n')
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  reply <- bs_call(ctx, "POST", "/api/runs", list(root = root, programs = bs_arr(c("ok.R", "bad.R", "dependent.R"))))
  expect_identical(reply$status, 201L)
  record <- bs_wait_run(reply$body$runId, 60)
  rows <- rows_of(record)
  expect_identical(record$language, "r")
  expect_identical(rows$ok.R$status, "Ran")
  expect_identical(rows$ok.R$exitCode, 0L)
  expect_match(bs_read_text(file.path(root, "ok.log")), "hi", fixed = TRUE)
  expect_identical(rows$bad.R$status, "Error")
  expect_gte(rows$bad.R$issues$errors, 1L)
  expect_match(bs_read_text(file.path(root, "bad.log")), "Error", fixed = TRUE)
  expect_identical(rows$dependent.R$status, "Skipped")
  log <- bs_call(ctx, "GET", "/api/log", query = list(path = file.path(root, "bad.log")))
  expect_gte(log$body$counts$errors, 1L)
  scan <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  bad <- Filter(function(p) p$name == "bad.R", scan$body$programs)[[1]]
  expect_gte(bad$log$counts$errors, 1L)
})

test_that("code commands and exports use interpreter flags without SAS options", {
  expect_identical(bs_build_command(c("python3"), "x.py", "x.log", "x.lst", "-O", language = "python"),
                   c("python3", "-O", "x.py"))
  expect_identical(bs_build_command(c("Rscript"), "x.R", "x.log", "x.lst", "--vanilla", language = "r"),
                   c("Rscript", "--vanilla", "x.R"))
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_save_study_language(root, "python")
  bs_write_text(file.path(root, "x.py"), "print('hello')\n")
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  bs_save_settings(list(pythonOptions = "-O"))
  for (os in c("linux", "windows")) {
    exported <- bs_call(ctx, "POST", "/api/export/script", list(root = root, order = list("x.py"), os = os))
    expect_identical(exported$status, 200L)
    expect_match(exported$body, " -O ", fixed = TRUE)
    expect_false(grepl(" -u ", exported$body, fixed = TRUE))
    expect_false(grepl("-sysin", exported$body, fixed = TRUE))
    expect_match(exported$body, "x.log", fixed = TRUE)
  }
})

test_that("Python exit one is an error and console output is retained in its log", {
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd("r")))
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_save_study_language(root, "python")
  bs_save_settings(list(pythonExecutable = bs_quote_path(bs_find_python(""))))
  bs_write_text(file.path(root, "ok.py"), "print('hello python')\n")
  bs_write_text(file.path(root, "bad.py"), "raise ValueError('boom')\n")
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  r <- bs_call(ctx, "POST", "/api/runs", list(root = root, programs = list("ok.py", "bad.py")))
  expect_identical(r$status, 201L)
  rows <- rows_of(bs_wait_run(r$body$runId, 60))
  expect_identical(rows$ok.py$status, "Ran")
  expect_identical(rows$bad.py$status, "Error")
  expect_identical(rows$bad.py$exitCode, 1L)
  expect_identical(rows$bad.py$issues$errors, 1L)
  expect_match(rows$bad.py$console, "ValueError: boom", fixed = TRUE)
  log <- bs_read_text(file.path(root, "bad.log"))
  expect_match(log, "Command:", fixed = TRUE)
  expect_match(log, "-u -X dev -W always -X tracemalloc=25", fixed = TRUE)
  expect_identical(lengths(regmatches(log, gregexpr(" -u ", log, fixed = TRUE))), 1L)
})

test_that("run records count log notes per program", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_save_study_language(root, "python")
  bs_save_settings(list(pythonExecutable = bs_quote_path(bs_find_python(""))))
  bs_write_text(file.path(root, "ok.py"), "print('Created: a.csv')\nprint('Created: b.csv')\n")
  bs_write_text(file.path(root, "plain.py"), "print('hi')\n")
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  r <- bs_call(ctx, "POST", "/api/runs", list(root = root, programs = list("ok.py", "plain.py")))
  expect_identical(r$status, 201L)
  rows <- rows_of(bs_wait_run(r$body$runId, 60))
  expect_identical(rows$ok.py$issues$notes, 2L)
  expect_identical(rows$plain.py$issues$notes, 0L)
})

test_that("sequential workers append ordered progress events and the API tails complete lines", {
  s <- run_study(fake = "sleep=0.05 exit=0")
  id <- start_run(s, mode = "sequential", order = BS_ORDER[1:3])$body$runId
  bs_wait_run(id, 60)
  file <- file.path(bs_runs_dir(s$root), paste0(id, ".progress.log"))
  expect_true(file.exists(file))
  lines <- readLines(file, warn = FALSE)
  fields <- strsplit(lines, "|", fixed = TRUE)
  expect_identical(vapply(fields, `[[`, character(1), 2L),
                   c("run-start", "start", "end", "start", "end", "start", "end", "run-end"))
  expect_identical(vapply(fields, `[[`, character(1), 3L), c("0", "0", "1", "1", "2", "2", "3", "3"))
  url <- paste0("/api/runs/", id, "/progress")
  reply <- bs_call(s$ctx, "GET", url, query = list(offset = 0))
  expect_identical(reply$status, 200L)
  expect_true(reply$body$exists)
  expect_identical(unlist(reply$body$lines), lines)
  again <- bs_call(s$ctx, "GET", url, query = list(offset = reply$body$offset))
  expect_identical(again$body$lines, list())
  expect_identical(again$body$offset, reply$body$offset)
  cat("partial", file = file, append = TRUE)
  partial <- bs_call(s$ctx, "GET", url, query = list(offset = reply$body$offset))
  expect_identical(partial$body$lines, list())
  expect_identical(partial$body$offset, reply$body$offset)
  cat(" line\n", file = file, append = TRUE)
  completed <- bs_call(s$ctx, "GET", url, query = list(offset = reply$body$offset))
  expect_identical(completed$body$lines, list("partial line"))
  expect_identical(bs_call(s$ctx, "GET", url, query = list(offset = -1))$status, 400L)
  unlink(file)
  expect_false(bs_call(s$ctx, "GET", url)$body$exists)
})


test_that("Windows commands and scripts drop the quotes of a SAS path with spaces", {
  env <- environment(bs_build_command)
  original <- env$bs_is_windows
  withr::defer(assign("bs_is_windows", original, envir = env))
  assign("bs_is_windows", function() TRUE, envir = env)
  sas <- bs_split_command("\"C:\\Program Files\\SAS\\sas.exe\"")
  command <- bs_build_command(sas, "C:\\s\\a.sas", "C:\\s\\a.log", "C:\\s\\a.lst", "-set \"a b\"")
  expect_identical(command[1], "C:\\Program Files\\SAS\\sas.exe")
  expect_identical(command[8:11], c("-set", "a b", "-nosplash", "-icon"))
  expect_match(bs_list2cmdline(command), "^\"C:\\\\Program Files\\\\SAS\\\\sas.exe\" -sysin ", perl = TRUE)
})

test_that("exported shell scripts append progress with the command exit code", {
  skip_on_os("windows")
  s <- run_study(fake = "sleep=0.01 exit=0")
  xyz101_set_fake(s$root, "dm.sas", "sleep=0.01 exit=2 error=1")
  script <- bs_export_script(s$root, bs_study(s$ctx, s$root)$programs, BS_ORDER[1:3], "linux",
                             bs_split_command(bs_fake_sas_cmd("r")))
  file <- file.path(s$root, "run.sh")
  bs_write_text(file, script)
  result <- processx::run("/bin/sh", file, error_on_status = FALSE)
  expect_identical(result$status, 0L)
  events <- strsplit(readLines(bs_study_file(s$root, "progress.log")), "|", fixed = TRUE)
  expect_identical(vapply(events, `[[`, character(1), 2L),
                   c("run-start", "start", "end", "start", "end", "start", "end", "run-end"))
  expect_identical(events[[5]][6:7], c("Error", "2"))
  expect_identical(events[[7]][6:7], c("Ran", "0"))
})

test_that("progress files are pruned along with old run records", {
  bs_test_ctx()
  root <- bs_tmpdir()
  env <- environment(bs_prune_runs)
  original <- env$BS_KEEP_RUNS
  assign("BS_KEEP_RUNS", 1L, envir = env)
  withr::defer(assign("BS_KEEP_RUNS", original, envir = env))
  ids <- c("r-20000101-000000-a", "r-20000101-000001-b")
  for (id in ids) {
    bs_write_json(bs_run_file(root, id), list(runId = id))
    bs_write_text(bs_progress_path(root, id), "progress\n")
  }
  bs_prune_runs(root)
  expect_false(file.exists(bs_progress_path(root, ids[1])))
  expect_true(file.exists(bs_progress_path(root, ids[2])))
})

test_that("R dataset tracing logs reads and writes and can be disabled", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_save_study_language(root, "r")
  bs_save_settings(list(rExecutable = bs_quote_path(bs_rscript()), rOptions = "--verbose --no-echo", rTrace = TRUE))
  bs_write_text(file.path(root, "io.R"), 'saveRDS(data.frame(a = 1:3), "x.rds"); invisible(readRDS("x.rds"))\n')
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  run <- function() {
    reply <- bs_call(ctx, "POST", "/api/runs", list(root = root, programs = list("io.R")))
    expect_identical(reply$status, 201L)
    bs_wait_run(reply$body$runId, 60)
  }
  record <- run()
  expect_identical(record$programs[[1]]$status, "Ran")
  expect_true(record$trace)
  expect_identical(record$traceDir, file.path(ctx$cfg$app_dir, "trace"))
  log <- bs_read_text(file.path(root, "io.log"))
  expect_match(log, paste0("Created: ", bs_same_path(root), "/x.rds (3 rows, 1 variables)"), fixed = TRUE)
  expect_match(log, paste0("Read: ", bs_same_path(root), "/x.rds (3 rows, 1 variables)"), fixed = TRUE)
  bs_save_settings(list(rTrace = FALSE))
  record <- run()
  expect_false(record$trace)
  expect_false(grepl("Created:", bs_read_text(file.path(root, "io.log")), fixed = TRUE))
})

test_that("Python dataset tracing logs file writes and disabling flags are diagnosed", {
  skip_if_not(nzchar(bs_find_python("")), "Python is not available")
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  app_log <- file.path(root, "app.log")
  ctx$cfg$log_file <- app_log
  bs_save_study_language(root, "python")
  bs_save_settings(list(pythonExecutable = bs_quote_path(bs_find_python("")), pythonOptions = "-u", pythonTrace = TRUE))
  bs_write_text(file.path(root, "io.py"), 'with open("out.csv", "w") as f: f.write("a\\n1\\n")\n')
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  run <- function() {
    reply <- bs_call(ctx, "POST", "/api/runs", list(root = root, programs = list("io.py")))
    expect_identical(reply$status, 201L)
    bs_wait_run(reply$body$runId, 60)
  }
  record <- run()
  expect_identical(record$programs[[1]]$status, "Ran")
  expect_match(bs_read_text(file.path(root, "io.log")), paste0("Created: ", if (bs_is_windows()) gsub("/", "\\", root, fixed = TRUE) else root, if (bs_is_windows()) "\\out.csv" else "/out.csv"), fixed = TRUE)
  bs_save_settings(list(pythonOptions = "-I"))
  record <- run()
  expect_identical(record$programs[[1]]$status, "Ran")
  expect_false(grepl("Created:", bs_read_text(file.path(root, "io.log")), fixed = TRUE))
  expect_match(bs_read_text(app_log), "dataset trace off: option -I", fixed = TRUE)
})

test_that("trace environment and exports preserve interpreter commands and Python paths", {
  bs_test_ctx()
  trace <- file.path(bs_test_app_dir, "trace")
  withr::local_envvar(c(PYTHONPATH = "/existing/python", R_PROFILE_USER = "/user/custom.Rprofile"))
  env <- bs_dataset_trace_env("python", TRUE, trace, c("-u"))
  expect_identical(unname(env["PYTHONPATH"]), paste(trace, "/existing/python", sep = .Platform$path.sep))
  expect_identical(unname(bs_dataset_trace_env("r", TRUE, trace, "--verbose")["R_PROFILE_USER"]), file.path(trace, "batchstudio-trace.R"))
  for (flag in c("-I", "-E", "-S", "-uI")) expect_length(bs_dataset_trace_env("python", TRUE, trace, flag), 0L)
  for (flag in c("--vanilla", "--no-init-file")) expect_length(bs_dataset_trace_env("r", TRUE, trace, flag), 0L)
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "io.py"), "print('ok')\n")
  programs <- bs_scan_study(root, language = "python")
  for (os in c("linux", "windows")) {
    script <- bs_export_script(root, programs, "io.py", os, "python3", "-u", language = "python")
    expect_match(script, "PYTHONPATH=", fixed = TRUE)
  }
})

test_that("child env inherits or is cleaned", {
  bs_test_ctx()
  expect_null(bs_child_env())
  expect_null(bs_child_env(character(0)))
  expect_message(env <- bs_child_env(c(A = "1"), current = c(PATH = "p", "C:=C:\\x"), windows = TRUE),
                 "1 invalid environment")
  expect_identical(names(env), c("PATH", "A"))
  expect_false(any(names(env) %in% c("", "current")))
  expect_identical(bs_child_env(c(PATH = "b"), current = c(Path = "a", X = "1"), windows = TRUE), c(X = "1", PATH = "b"))
  expect_identical(bs_child_env(c(PATH = "b"), current = c(Path = "a", X = "1"), windows = FALSE), c(Path = "a", X = "1", PATH = "b"))
  messages <- character(0)
  withCallingHandlers({
    cleaned <- bs_child_env(c(EXTRA = "ok"), current = setNames(c("secret-value", NA_character_, "safe"), c("bad=name", "MISSING", "KEEP")))
  }, message = function(m) { messages <<- c(messages, conditionMessage(m)) })
  expect_identical(cleaned, c(KEEP = "safe", EXTRA = "ok"))
  expect_length(messages, 1L)
  expect_match(messages, "2 invalid environment", fixed = TRUE)
  expect_match(messages, "bad=name", fixed = TRUE)
  expect_match(messages, "MISSING", fixed = TRUE)
  expect_false(grepl("secret-value", messages, fixed = TRUE))
  expect_identical(processx::run(bs_rscript(), c("-e", "cat(Sys.getenv('BS_T'))"),
                               env = bs_child_env(c(BS_T = "ok")))$stdout, "ok")
})

test_that("programs other than R do not inherit R's library folders", {
  prefix <- "/r/lib:/usr/lib/x"
  expect_identical(bs_library_env("/r/lib:/usr/lib/x:/r/lib:/usr/lib/x:/my/python/lib", prefix),
                   c(LD_LIBRARY_PATH = "/my/python/lib"))
  expect_identical(bs_library_env("/r/lib:/usr/lib/x", prefix), c(LD_LIBRARY_PATH = ""))
  expect_identical(bs_library_env("/r/lib:/usr/lib/xyz", prefix), character(0))
  expect_identical(bs_library_env("/my/python/lib", prefix), character(0))
  expect_identical(bs_library_env("", prefix), character(0))
  expect_identical(bs_library_env("/my/python/lib", ""), character(0))
  skip_on_os("windows")
  ldpaths <- file.path(bs_tmpdir(), "ldpaths")
  bs_write_text(ldpaths, 'LD_LIBRARY_PATH="/r/lib:/usr/lib/x"\nexport LD_LIBRARY_PATH\n')
  expect_identical(bs_r_library_prefix(ldpaths), "/r/lib:/usr/lib/x")
  expect_identical(bs_r_library_prefix(file.path(bs_tmpdir(), "missing")), "")
})
