# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Status-code paths and the shared-server controls.

test_that("400: missing root, bad class, bad JSON shape, domain order without a root", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  expect_identical(bs_call(ctx, "POST", "/api/scan", list())$status, 400L)
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  r <- bs_call(ctx, "POST", "/api/config/classes", list(root = root, program = "l_ae.sas", class = "nope"))
  expect_identical(r$status, 400L)
  expect_identical(r$body$error, "class must be one of sdtm, adam, tlf, other")
  r <- bs_call(ctx, "POST", "/api/config/domain-order", list(adam_datasets = list("ADSL")))
  expect_identical(r$status, 400L)
  expect_identical(r$body$error, "root is required to save a study domain order")
})

test_that("403: paths outside scanned roots", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(bs_call(ctx, "GET", "/api/program", query = list(path = "/etc/passwd"))$status, 403L)
  expect_identical(bs_call(ctx, "GET", "/api/log", query = list(path = "/etc/hosts"))$status, 403L)
  expect_identical(bs_call(ctx, "POST", "/api/plan", list(root = "/somewhere/else"))$status, 403L)
  expect_identical(bs_call(ctx, "GET", "/api/program", query = list(path = file.path(root, "..", "..", "etc")))$status, 403L)
})

test_that("log and program endpoints only open their file types", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_write_text(file.path(root, "notes.txt"), "Sample notes")
  bs_write_text(file.path(root, "dm.log"), "NOTE: sample log")
  bs_write_text(file.path(root, "dm.LOG"), "NOTE: sample log")
  bs_write_text(file.path(root, "dm.sas"), "data work.dm; run;")
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$status, 200L)
  get_file <- function(route, name) bs_call(ctx, "GET", paste0("/api/", route), query = list(path = file.path(root, name)))
  for (route in c("log", "program")) {
    reply <- get_file(route, "notes.txt")
    expect_identical(reply$status, 403L)
    expect_identical(reply$body$error, paste("not a", route, "file"))
  }
  for (name in c("dm.log", "dm.LOG")) expect_identical(get_file("log", name)$status, 200L)
  expect_identical(get_file("program", "dm.sas")$status, 200L)
  missing <- get_file("log", "missing.log")
  expect_identical(missing$status, 200L)
  expect_false(missing$body$found)
})

test_that("log endpoint checks the symlink target file type", {
  skip_on_os("windows")
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  notes <- file.path(root, "notes.txt")
  bs_write_text(notes, "Sample notes")
  link <- file.path(root, "x.log")
  expect_true(file.symlink(notes, link))
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$status, 200L)
  reply <- bs_call(ctx, "GET", "/api/log", query = list(path = link))
  expect_identical(reply$status, 403L)
  expect_identical(reply$body$error, "not a log file")
})

test_that("404: unknown run, schedule, endpoint; missing program file", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(bs_call(ctx, "GET", "/api/runs/r-20990101-000000-abcd")$status, 404L)
  expect_identical(bs_call(ctx, "GET", "/api/runs/..%2F..%2Fsettings")$status, 404L)
  expect_identical(bs_call(ctx, "GET", "/api/schedules/s-00000000")$status, 404L)
  expect_identical(bs_call(ctx, "GET", "/api/config/other")$status, 404L)
  r <- bs_call(ctx, "GET", "/api/program", query = list(path = file.path(root, "pgm", "gone.sas")))
  expect_identical(r$status, 404L)
})

test_that("server roots: browse, scan and open stay inside the allowlist", {
  allowed <- bs_tmpdir()
  outside <- bs_tmpdir()
  root <- file.path(allowed, "xyz101")
  xyz101_build(root)
  xyz101_build(file.path(outside, "xyz101"))
  ctx <- bs_test_ctx(server_roots = allowed)
  r <- bs_call(ctx, "GET", "/api/browse")
  expect_identical(r$status, 200L)
  expect_identical(r$body$path, allowed)
  expect_identical(r$body$parent, "")
  expect_identical(bs_call(ctx, "GET", "/api/browse", query = list(path = outside))$status, 403L)
  expect_identical(bs_call(ctx, "GET", "/api/browse", query = list(path = root))$body$parent, allowed)
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = file.path(outside, "xyz101")))$status, 403L)
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$status, 200L)
})

test_that("settings changes are admin-only when admins are configured", {
  ctx <- bs_test_ctx(admins = "boss")
  reply <- bs_call(ctx, "GET", "/api/whoami", session = fake_session("jdoe"))
  expect_false(reply$body$isAdmin)
  r <- bs_call(ctx, "POST", "/api/config/settings", list(maxWorkers = 3L), session = fake_session("jdoe"))
  expect_identical(r$status, 403L)
  r <- bs_call(ctx, "POST", "/api/config/settings", list(maxWorkers = 3L), session = fake_session("boss"))
  expect_identical(r$status, 200L)
  expect_identical(r$body$maxWorkers, 3L)
  expect_identical(bs_call(ctx, "GET", "/api/config/settings", session = fake_session("jdoe"))$status, 200L)
})

test_that("whoami reports admin access by default and settings report a missing SAS command", {
  ctx <- bs_test_ctx()
  expect_true(bs_call(ctx, "GET", "/api/whoami")$body$isAdmin)
  command <- file.path(bs_tmpdir(), "missing-sas")
  reply <- bs_call(ctx, "POST", "/api/config/settings", list(sasExecutable = command))
  expect_identical(reply$status, 200L)
  expect_false(reply$body$sasInfo$found)
  expect_null(bs_call(ctx, "GET", "/api/config/settings")$body$sasInfo)
})

test_that("scanning a relative path requires a full path", {
  ctx <- bs_test_ctx()
  reply <- bs_call(ctx, "POST", "/api/scan", list(root = "."))
  expect_identical(reply$status, 400L)
  expect_identical(reply$body$error, "Give the full path of the study folder")
})

test_that("browse detects programs other than SAS", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "a.R"), "1 + 1\n")
  reply <- bs_call(ctx, "GET", "/api/browse", query = list(path = root))
  expect_identical(reply$status, 200L)
  expect_true(reply$body$hasPrograms)
  expect_false(reply$body$hasSas)
})

test_that("browse lists folders, the parent and whether .sas files are here", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  r <- bs_call(ctx, "GET", "/api/browse", query = list(path = file.path(root, "pgm")))
  expect_identical(unlist(r$body$dirs), c("adam", "sdtm", "tlf"))
  expect_true(r$body$hasSas)
  expect_identical(bs_same_path(r$body$parent), bs_same_path(root))
})

test_that("study language API persists, validates and restricts writes to admins", {
  ctx <- bs_test_ctx(admins = "boss")
  root <- bs_temp_study()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(bs_call(ctx, "GET", "/api/config/language")$status, 400L)
  expect_identical(bs_call(ctx, "POST", "/api/config/language", list(language = "r"), session = fake_session("boss"))$status, 400L)
  r <- bs_call(ctx, "POST", "/api/config/language", list(language = "python"), query = list(root = root), session = fake_session("boss"))
  expect_identical(r$status, 200L)
  expect_identical(bs_call(ctx, "GET", "/api/config/language", query = list(root = root))$body$language, "python")
  expect_identical(bs_call(ctx, "POST", "/api/config/language", list(language = "cobol"), query = list(root = root), session = fake_session("boss"))$status, 400L)
  expect_identical(bs_call(ctx, "POST", "/api/config/language", list(language = "r"), query = list(root = root), session = fake_session("jdoe"))$status, 403L)
})

test_that("scan API uses the saved study language and returns it for code studies", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "a.R"), 'saveRDS(1, "a.rds")\n')
  bs_write_text(file.path(root, "b.R"), 'readRDS("a.rds")\n')
  bs_save_study_language(root, "r")
  reply <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(reply$status, 200L)
  expect_identical(reply$body$language, "r")
  expect_length(reply$body$programs, 2L)
  plan <- bs_call(ctx, "POST", "/api/plan", list(root = root))
  expect_length(plan$body$edges, 1L)
})

test_that("mixed-language studies scan and rescan without list sorting errors", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  dir.create(file.path(root, "pgm", "sdtm"), recursive = TRUE)
  dir.create(file.path(root, "pgm", "adam"), recursive = TRUE)
  bs_write_text(file.path(root, "pgm", "sdtm", "ae.sas"), "data work.ae; run;\n")
  bs_write_text(file.path(root, "pgm", "sdtm", "ae.R"), 'saveRDS(x, "ae.rds")\n')
  bs_write_text(file.path(root, "pgm", "adam", "adsl.R"), 'readRDS("ae.rds")\n')
  bs_write_text(file.path(root, "pgm", "adam", "adsl.py"), 'pd.read_parquet("ae.parquet")\n')
  bs_write_text(file.path(root, "pgm", "sdtm", "comment.R"), '# saveRDS(x, "unused.rds")\n')
  # The first scan allows the root for study-level configuration requests.
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  expected <- list(sas = "ae.sas", r = c("adsl.R", "ae.R", "comment.R"), python = "adsl.py")
  for (language in c("sas", "r", "python", "sas")) {
    set <- bs_call(ctx, "POST", "/api/config/language", list(language = language), query = list(root = root))
    expect_identical(set$status, 200L)
    for (rescan in 1:2) {
      reply <- bs_call(ctx, "POST", "/api/scan", list(root = root))
      expect_identical(reply$status, 200L, info = paste(language, reply$body$error))
      expect_identical(bs_sort_str(vapply(reply$body$programs, `[[`, character(1), "name")), expected[[language]])
    }
  }
})

test_that("API failure logs include the original failing call and user frames", {
  f <- file.path(bs_tmpdir(), "app.log")
  ctx <- bs_test_ctx(log_file = f)
  env <- environment(bs_route_native)
  original <- get("bs_recent_studies", envir = env)
  assign("bs_recent_studies", function() order(NULL, method = "radix"), envir = env)
  withr::defer(assign("bs_recent_studies", original, envir = env))
  reply <- bs_call(ctx, "GET", "/api/studies")
  expect_identical(reply$status, 500L)
  expect_identical(reply$body$error, "argument 1 is not a vector")
  lines <- readLines(f, warn = FALSE)
  expect_true(any(grepl("API GET /api/studies failed: argument 1 is not a vector", lines, fixed = TRUE)))
  expect_true(any(grepl("^    call: .*order", lines, perl = TRUE)))
  expect_true(any(grepl("^    frame: .*bs_recent_studies", lines, perl = TRUE)))
})


test_that("a language with no matching programs scans as an empty study", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  for (language in c("sas", "r", "python")) {
    bs_save_study_language(root, language)
    reply <- bs_call(ctx, "POST", "/api/scan", list(root = root))
    expect_identical(reply$status, 200L, info = paste(language, reply$body$error))
    expect_identical(reply$body$programs, list())
    expect_identical(reply$body$warnings, list())
  }
})

test_that("rescanning discovers added programs and drops deleted programs without renaming others", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  scan <- function() bs_call(ctx, "POST", "/api/scan", list(root = root))
  first <- scan()
  expect_identical(first$status, 200L)
  names_of <- function(reply) vapply(reply$body$programs, `[[`, character(1), "name")
  original <- names_of(first)
  new_program <- file.path(root, "pgm", "sdtm", "zz_new.sas")
  bs_write_text(new_program, "data work.zz_new; run;\n")
  added <- scan()
  expect_identical(added$status, 200L)
  expect_true("zz_new.sas" %in% names_of(added))
  expect_identical(names_of(added)[names_of(added) != "zz_new.sas"], original)
  unlink(new_program)
  removed <- scan()
  expect_identical(removed$status, 200L)
  expect_false("zz_new.sas" %in% names_of(removed))
  expect_identical(names_of(removed), original)
})

test_that("scan accepts a Batch Name and retains it on later scans", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  scan <- bs_call(ctx, "POST", "/api/scan", list(root = root, name = "XYZ101 nightly"))
  expect_identical(scan$status, 200L)
  expect_identical(scan$body$name, "XYZ101 nightly")
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$body$name, "XYZ101 nightly")
  expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root, name = "  "))$body$name, "XYZ101 nightly")
  expect_identical(bs_call(ctx, "GET", "/api/studies")$body[[1]]$name, "XYZ101 nightly")
  expect_identical(bs_read_json(file.path(bs_data_dir(), "studies.json"))[[1]]$name, "XYZ101 nightly")
  for (value in list(list(1), 42L, TRUE, NULL)) {
    bad <- bs_call(ctx, "POST", "/api/scan", list(root = root, name = value))
    expect_identical(bad$status, 400L)
    expect_identical(bad$body$error, "name must be text")
  }
  other <- bs_tmpdir()
  scan <- bs_call(ctx, "POST", "/api/scan", list(root = other))
  expect_identical(scan$body$name, bs_path_name(other))
})

test_that("scan progress messages span parsing and views without changing the reply", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  session <- fake_session()
  with_progress <- bs_call(ctx, "POST", "/api/scan", list(root = root), session = session)
  expect_identical(with_progress$status, 200L)
  expect_gt(length(session$messages), 0L)
  expect_lte(length(session$messages), 1001L)
  expect_length(session$messages, length(bs_iter_programs(root)) + length(with_progress$body$programs) + 1L)
  expect_true(all(vapply(session$messages, function(m) m$type == "bs-scan-progress", logical(1))))
  values <- lapply(session$messages, `[[`, "message")
  done <- vapply(values, `[[`, integer(1), "done")
  totals <- vapply(values, `[[`, integer(1), "total")
  logs_done <- vapply(values, `[[`, integer(1), "logsDone")
  logs_total <- vapply(values, `[[`, integer(1), "logsTotal")
  expected_logs <- sum(vapply(with_progress$body$programs, function(p) nzchar(bs_or(p$log$path, "")), logical(1)))
  expect_gt(expected_logs, 0L)
  expect_identical(done[1], 0L)
  expect_identical(logs_done[1], 0L)
  expect_true(all(logs_total == expected_logs))
  expect_true(all(diff(logs_done) >= 0L))
  expect_identical(tail(logs_done, 1L), expected_logs)
  expect_true(all(diff(done) >= 0L))
  expect_true(all(totals == 2L * length(bs_iter_programs(root))))
  expect_identical(tail(done, 1L), tail(totals, 1L))
  without <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  with_progress$body$scannedAt <- without$body$scannedAt <- ""
  expect_identical(with_progress$body, without$body)
})


test_that("scan progress sends tenths while remaining bounded", {
  session <- fake_session()
  sender <- bs_scan_progress_sender(session)
  for (done in seq_len(1000)) sender(done, 1000L)
  expect_length(session$messages, 1000L)
  session <- fake_session()
  sender <- bs_scan_progress_sender(session)
  for (done in seq_len(5000)) sender(done, 5000L)
  expect_lte(length(session$messages), 1001L)
  expect_identical(tail(session$messages, 1L)[[1]]$message, list(done = 5000L, total = 5000L))
})

test_that("scan progress sends log count changes and keeps the two-field shape", {
  session <- fake_session()
  sender <- bs_scan_progress_sender(session)
  sender(1, 10, 0, 4)
  sender(1, 10, 1, 4)
  expect_length(session$messages, 2L)
  expect_identical(session$messages[[2]]$message, list(done = 1L, total = 10L, logsDone = 1L, logsTotal = 4L))
  session <- fake_session()
  sender <- bs_scan_progress_sender(session)
  sender(3, 10)
  expect_identical(session$messages[[1]]$message, list(done = 3L, total = 10L))
})

test_that("warm scan filesystem call counts do not grow with program count", {
  ctx <- bs_test_ctx()
  roots <- list(bs_tmpdir(), bs_tmpdir())
  for (j in seq_along(roots)) {
    n <- c(10L, 40L)[j]
    root <- roots[[j]]
    for (i in seq_len(n)) {
      bs_write_text(file.path(root, paste0("p", i, ".sas")), "data test; run;\n")
      bs_write_text(file.path(root, paste0("p", i, ".log")), "NOTE: test\n")
    }
    expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$status, 200L)
  }
  env <- environment(bs_scan_payload)
  calls <- c(file.info = 0L, file.exists = 0L, dir.exists = 0L)
  had <- vapply(names(calls), exists, logical(1), envir = env, inherits = FALSE)
  originals <- lapply(names(calls), get, envir = env)
  names(originals) <- names(calls)
  withr::defer({
    for (name in names(calls)) {
      if (had[[name]]) assign(name, originals[[name]], envir = env)
      else rm(list = name, envir = env)
    }
  })
  shim <- function(binding, original) {
    force(binding); force(original)
    function(...) { calls[binding] <<- calls[binding] + 1L; original(...) }
  }
  for (name in names(calls)) assign(name, shim(name, originals[[name]]), envir = env)
  measured <- lapply(roots, function(root) {
    calls[] <<- 0L
    expect_identical(bs_call(ctx, "POST", "/api/scan", list(root = root))$status, 200L)
    calls
  })
  cat("\nWarm scan filesystem calls (10 / 40): ", paste(measured[[1]], collapse = "/"), " / ", paste(measured[[2]], collapse = "/"), "\n", sep = "")
  expect_identical(measured[[1]], measured[[2]])
})

test_that("SAS RTF log writes reach dependency cards through scan and refresh", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  program <- file.path(root, "t_ae_pt_002.sas")
  log <- file.path(root, "t_ae_pt_002.log")
  bs_write_text(program, "/* RTF dependency integration fixture */\n")
  scan <- function(use_logs = TRUE) {
    reply <- bs_call(ctx, "POST", "/api/scan", list(root = root, useLogs = use_logs))
    expect_identical(reply$status, 200L)
    reply$body$programs[[1]]
  }
  expect_length(scan()$writes, 0L)
  bs_write_text(log, "NOTE: Writing RTF Body file: C:\\out\\t-9-10-02-\n      51.rtf   \n")
  first <- scan()
  expect_identical(first$writes, list(list(label = "t-9-10-02-51.rtf",
    key = "OUTPUT.t-9-10-02-51.rtf", source = "log", line = 1L)))
  expect_identical(bs_same_path(first$log$path), bs_same_path(log))
  expect_identical(scan()$writes, first$writes)
  bs_write_text(log, "NOTE: Writing TAGSETS.RTF Body file: C:\\out\\T_AE_UPDATED.RTF\n")
  updated <- scan()
  expect_identical(updated$writes[[1]]$label, "T_AE_UPDATED.RTF")
  expect_identical(updated$writes[[1]]$key, "OUTPUT.t_ae_updated.rtf")
  expect_length(scan(FALSE)$writes, 0L)
})

test_that("Windows SAS RTF and TLFDATA notes remain separate dependency writes", {
  ctx <- bs_test_ctx()
  root <- bs_tmpdir()
  name <- "t_aesi_smq_pt_001"
  bs_write_text(file.path(root, paste0(name, ".sas")), "/* log evidence fixture */\n")
  expect_true(file.copy(file.path(BS_FIXTURES, "sas_rtf_windows.log"), file.path(root, paste0(name, ".log"))))
  response <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(response$status, 200L)
  program <- response$body$programs[[1]]
  expect_identical(vapply(program$writes, `[[`, character(1), "label"), c("TLFDATA.T_9_10_02_51", "t-9-10-02-51.rtf"))
  output <- program$writes[[2]]
  expect_identical(output$key, "OUTPUT.t-9-10-02-51.rtf")
  expect_identical(output$source, "log")
  expect_identical(program$outputs[[1]]$kind, "rtf")
  expect_match(program$outputs[[1]]$path, "t-9-10-02-51.rtf", fixed = TRUE)
  plan <- bs_call(ctx, "POST", "/api/plan", list(root = root))
  expect_identical(plan$status, 200L)
  expect_length(plan$body$edges, 0L)
  refreshed <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(refreshed$body$programs[[1]]$writes, program$writes)
})


test_that("scan returns each program file modified time", {
  ctx <- bs_test_ctx()
  root <- bs_temp_study()
  fixed <- as.POSIXct("2025-01-02 03:04:05", tz = "UTC")
  Sys.setFileTime(file.path(root, "pgm", "adam", "adsl.sas"), fixed)
  reply <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  expect_identical(reply$status, 200L)
  for (p in reply$body$programs) {
    expect_match(bs_or(p$modifiedAt, ""), "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{4}$")
    if (p$name == "adsl.sas") expect_identical(p$modifiedAt, bs_strftime_local(.POSIXct(as.numeric(fixed))))
  }
})
