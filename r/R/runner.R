# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - run records, worker launch, cancel, export.
# Port of python/runner.py, adapted from DoLoup. Validation (build_record) runs in
# the app process and answers 400/409 at once; execution happens in a detached
# worker process (R/worker.R, `Rscript bs_cli.R run-worker <runfile>`), which
# is the only writer of the run record while it runs.

BS_TERMINAL <- c("Ran", "Error", "Skipped", "Cancelled")
BS_POLICIES <- c("skip-dependents", "stop", "continue")
BS_MODES <- c("sequential", "waves")
BS_KEEP_RUNS <- 200L
BS_KILL_GRACE_SECONDS <- 5
BS_TICK <- 0.2
BS_CANCEL_BACKSTOP_SECONDS <- 6

bs_py_list_repr <- function(x) paste0("[", paste0("'", x, "'", collapse = ", "), "]")

bs_split_command <- function(value) {
  if (is.list(value)) return(vapply(value, function(v) bs_py_str(v), character(1)))
  if (is.character(value) && length(value) > 1L) return(value)
  command <- bs_py_str(bs_or(value, "sas"))
  executable <- sub("^([\"'])(.*)\\1$", "\\2", trimws(command), perl = TRUE)
  if (bs_is_file(executable)) return(executable)
  bs_shlex_split(command)
}

# ---------------------------------------------------------------------------
# Building a run
# ---------------------------------------------------------------------------

bs_normalize_options <- function(options, settings, ctx = NULL) {
  options <- if (is.list(options)) options else list()
  mode <- bs_or(bs_get(options, "executionMode"), "sequential")
  policy <- bs_or(bs_get(options, "failurePolicy"), "skip-dependents")
  if (!is.character(mode) || !mode %in% BS_MODES) {
    bs_run_request_error(paste0("executionMode must be one of ", bs_py_list_repr(sort(BS_MODES, method = "radix"))))
  }
  if (!is.character(policy) || !policy %in% BS_POLICIES) {
    bs_run_request_error(paste0("failurePolicy must be one of ", bs_py_list_repr(sort(BS_POLICIES, method = "radix"))))
  }
  sas_opt <- bs_get(options, "sasOptions")
  timeout <- bs_get(options, "timeoutMinutes")
  if (!bs_truthy(timeout)) {
    stored <- if ("timeoutMinutes" %in% names(settings)) settings$timeoutMinutes else 0L
    timeout <- tryCatch(bs_timeout_number(stored), error = function(e) {
      bs_log("Ignoring invalid stored timeoutMinutes; using 0 minutes.", ctx = ctx)
      0L
    })
  }
  list(
    executionMode = mode,
    maxWorkers = max(1L, min(16L, bs_py_int(bs_or(bs_get(options, "maxWorkers"), bs_or(settings$maxWorkers, 2L))))),
    failurePolicy = policy,
    productionOnly = bs_truthy(bs_get(options, "productionOnly")),
    deleteOldLogs = bs_truthy(bs_get(options, "deleteOldLogs")),
    sasOptions = bs_py_str(if (!is.null(sas_opt)) sas_opt else bs_or(settings$sasOptions, "")),
    timeoutMinutes = bs_py_float(timeout)
  )
}

bs_run_summary <- function(rows) {
  st <- vapply(rows, function(r) bs_or(r$status, ""), character(1))
  warn <- vapply(rows, function(r) bs_truthy(r$issues$warnings), logical(1))
  list(total = length(rows), ran = sum(st == "Ran"), errors = sum(st == "Error"),
       warnings = sum(st == "Ran" & warn), skipped = sum(st == "Skipped"),
       cancelled = sum(st == "Cancelled"), running = sum(st == "Running"),
       finished = sum(st %in% BS_TERMINAL))
}

bs_new_run_id <- function() paste0("r-", format(Sys.time(), "%Y%m%d-%H%M%S"), "-", bs_hex(4))

# Validate a RunRequest and turn it into a 'queued' run record (runner.build_record).
bs_build_record <- function(req, settings = NULL, programs = NULL, app_dir = bs_app_dir(), ctx = NULL) {
  settings <- if (is.null(settings)) bs_load_settings() else settings
  root <- bs_expanduser(bs_py_str(bs_or(bs_get(req, "root"), "")))
  if (!nzchar(root) || !dir.exists(root)) bs_run_request_error(paste0("study folder not found: ", root))
  names_v <- vapply(bs_or(bs_get(req, "programs"), list()), bs_py_str, character(1))
  if (!length(names_v)) bs_run_request_error("At least one program must be selected.")
  options <- bs_normalize_options(bs_get(req, "options"), settings, ctx = ctx)
  language <- bs_study_language(root)
  if (is.null(programs)) {
    programs <- bs_scan_study(root, setup_names = bs_or(settings$setupNames, BS_DEFAULT_SETUP_NAMES), language = language)
  }
  all_names <- vapply(programs, function(p) p$name, character(1))
  by_name <- programs
  names(by_name) <- all_names
  missing <- names_v[!names_v %in% all_names]
  if (length(missing)) bs_run_request_error(paste0("unknown programs: ", paste(missing, collapse = ", ")))

  excluded <- list()
  if (isTRUE(options$productionOnly)) {
    status <- bs_load_study_map(root, "status.json")
    kept <- character(0)
    for (name in names_v) {
      key <- tolower(sub("^.*/", "", name))
      value <- if (key %in% names(status)) status[[key]] else "Development"
      if (tolower(value) == "production") {
        kept <- c(kept, name)
      } else {
        excluded[[length(excluded) + 1L]] <- list(name = name, status = value,
                                                  reason = "Production Run only executes Production programs")
      }
    }
    if (!length(kept)) bs_run_request_error("No selected programs have Production status. Production Run was not started.")
    names_v <- kept
  }
  plan <- bs_plan_run(programs, selected = names_v, overrides = bs_load_study_map(root, "classes.json"))
  position <- list()
  for (i in seq_along(names_v)) position[[names_v[i]]] <- i - 1L
  depends <- list()
  overrides <- list()
  for (e in plan$edges) {
    if (position[[e$producer]] < position[[e$consumer]]) {
      depends[[e$consumer]] <- c(depends[[e$consumer]], e$producer)
    } else if (!bs_same_cycle(plan$cycles, e$producer, e$consumer)) {
      overrides[[length(overrides) + 1L]] <- list(consumer = e$consumer, producer = e$producer)
    }
  }
  if (length(overrides) && !bs_truthy(bs_get(req, "confirmViolations"))) bs_run_request_error("order violations")

  rows <- lapply(names_v, function(name) {
    prog <- by_name[[name]]
    program_mt <- file.info(prog$path, extra_cols = FALSE)$mtime
    dep <- depends[[name]]
    if (length(dep)) dep <- dep[order(vapply(dep, function(d) position[[d]], integer(1)), method = "radix")]
    list(name = name, path = prog$path, folder = bs_path_parent(prog$path),
         programModifiedAt = if (!is.na(program_mt)) bs_strftime_local(program_mt) else "",
         class = plan$classes[[name]], group = plan$groups[[name]], wave = plan$wave_of[[name]],
         dependsOn = bs_arr(dep), status = "Not started", exitCode = NULL, startedAt = "", endedAt = "",
         runtime = "", issues = list(errors = 0L, warnings = 0L, notable = 0L, notes = 0L),
         logPath = bs_with_suffix(prog$path, ".log"), logUpdated = FALSE, outputs = list(),
         skipReason = "", console = "")
  })
  sas <- bs_get(req, "sasCommand")
  record <- list(
    runId = bs_new_run_id(), studyRoot = root, createdAt = bs_now_iso(),
    source = bs_or(bs_get(req, "source"), "manual"), user = bs_or(bs_get(req, "user"), bs_obj()),
    options = options, orderMode = bs_or(bs_get(req, "orderMode"), "dependency"),
    orderOverrides = overrides, excludedPrograms = excluded,
    sasCommand = bs_arr(bs_split_command(if (bs_truthy(sas)) sas else settings$sasExecutable)),
    programs = rows, status = "queued", startedAt = "", finishedAt = "",
    summary = bs_run_summary(rows)
  )
  if (language != "sas") {
    record$language <- language
    record$traceDir <- file.path(app_dir, "trace")
    record$trace <- if (is.null(settings[[paste0(language, "Trace")]])) TRUE else isTRUE(settings[[paste0(language, "Trace")]])
    executable <- bs_or(settings[[paste0(language, "Executable")]], if (language == "r") "Rscript" else "python3")
    record$command <- bs_arr(if (is.character(executable) && length(executable) == 1L && file.exists(executable)) executable else bs_split_command(executable))
    key <- paste0(language, "Options")
    record$options$commandOptions <- bs_py_str(bs_or(bs_get(bs_get(req, "options"), key), bs_or(settings[[key]], "")))
  }
  record
}

# ---------------------------------------------------------------------------
# Records on disk
# ---------------------------------------------------------------------------

bs_valid_run_id <- function(run_id) grepl("^[A-Za-z0-9][A-Za-z0-9._-]*$", run_id) && !grepl("..", run_id, fixed = TRUE)

bs_run_get <- function(run_id) {
  if (!bs_valid_run_id(run_id)) return(NULL)
  base <- file.path(bs_data_dir(), "runs")
  if (!dir.exists(base)) return(NULL)
  for (dir in sort(list.dirs(base, recursive = FALSE, full.names = TRUE), method = "radix")) {
    path <- file.path(dir, paste0(run_id, ".json"))
    if (bs_is_file(path)) return(bs_read_json(path, NULL))
  }
  NULL
}

bs_run_files <- function(root) {
  folder <- bs_runs_dir(root)
  if (!dir.exists(folder)) return(character(0))
  files <- list.files(folder, pattern = "^r-.*\\.json$", full.names = TRUE)
  files[order(basename(files), method = "radix", decreasing = TRUE)]
}

bs_run_list <- function(root, limit = 50L, program = "", user = "") {
  rows <- list()
  for (path in bs_run_files(root)) {
    record <- bs_or(bs_run_get(sub("\\.json$", "", basename(path))), list())
    if (nzchar(user) && !identical(bs_get(bs_get(record, "user"), "id"), user)) next
    if (nzchar(program) && !any(vapply(bs_or(record$programs, list()), function(p) identical(p$name, program), logical(1)))) next
    row <- list()
    for (k in c("runId", "createdAt", "startedAt", "finishedAt", "status", "source", "user", "summary",
                "options", "orderMode")) {
      row[k] <- list(record[[k]])
    }
    rows[[length(rows) + 1L]] <- row
    if (length(rows) >= limit) break
  }
  rows
}

bs_change_states <- function(root, programs) {
  names_v <- vapply(programs, function(p) p$name, character(1))
  states <- setNames(rep("", length(names_v)), names_v)
  files <- head(bs_run_files(root), BS_KEEP_RUNS)
  if (!length(files) || !length(programs)) return(states)
  states[] <- "new"
  current <- setNames(floor(as.numeric(file.info(vapply(programs, function(p) p$path, character(1)), extra_cols = FALSE)$mtime)), names_v)
  seen <- setNames(rep(FALSE, length(names_v)), names_v)
  for (path in files) {
    record <- bs_or(bs_run_get(sub("\\.json$", "", basename(path))), list())
    for (row in bs_or(record$programs, list())) {
      name <- row$name
      if (is.null(name) || !name %in% names_v || seen[[name]] || !row$status %in% c("Ran", "Error")) next
      seen[[name]] <- TRUE
      states[[name]] <- ""
      stamp <- bs_or(row$programModifiedAt, row$startedAt)
      baseline <- tryCatch(bs_dt_parse(stamp)$epoch, error = function(e) NA_real_)
      if (!length(baseline) || !is.finite(baseline) || is.na(current[[name]])) next
      baseline <- floor(baseline)
      modified <- if (bs_truthy(row$programModifiedAt)) current[[name]] != baseline else current[[name]] > baseline
      if (modified) states[[name]] <- "modified"
    }
    if (all(seen)) break
  }
  states
}

bs_prune_runs <- function(root) {
  files <- bs_run_files(root)
  if (length(files) > BS_KEEP_RUNS) {
    old <- files[(BS_KEEP_RUNS + 1L):length(files)]
    unlink(old)
    unlink(sub("\\.json$", ".worker.log", old))
    unlink(sub("\\.json$", ".progress.log", old))
  }
  invisible()
}

# ---------------------------------------------------------------------------
# Starting and cancelling (app process)
# ---------------------------------------------------------------------------

bs_worker_command <- function(ctx, runfile) {
  cfg <- ctx$cfg
  if (identical(ctx$engine, "python")) {
    return(c(cfg$python, file.path(cfg$app_dir, "python", "batch_studio.py"), "--data-dir", bs_data_dir(),
             "run-worker", runfile))
  }
  c(cfg$rscript, file.path(cfg$app_dir, "bs_cli.R"), "--data-dir", bs_data_dir(), "run-worker", runfile)
}

# Start a detached process that outlives this R session.
bs_spawn_detached <- function(cmd, log_file, wd = NULL, env = NULL) {
  if (bs_is_windows()) {
    return(processx::process$new(cmd[1], cmd[-1], stdout = log_file, stderr = "2>&1", wd = wd, env = env,
                                 cleanup = FALSE, supervise = FALSE, windows_hide_window = TRUE,
                                 windows_detached_process = TRUE))
  }
  # Ignore SIGINT/SIGHUP so Ctrl+C in the launcher's terminal does not end the run.
  processx::process$new("/bin/sh", c("-c", "trap '' INT HUP; exec \"$@\"", "batch-studio-worker", cmd),
                        stdout = log_file, stderr = "2>&1", wd = wd, env = env, cleanup = FALSE, supervise = FALSE)
}

# Write the queued record, take the lock, launch the worker. Returns the run id.
bs_launch_record <- function(ctx, record) {
  root <- record$studyRoot
  got <- bs_lock_acquire(root, record$runId)
  if (!isTRUE(got$ok)) bs_run_conflict(got$active)
  runfile <- bs_run_file(root, record$runId)
  bs_write_json(runfile, record)
  log_file <- file.path(bs_runs_dir(root), paste0(record$runId, ".worker.log"))
  worker_env <- NULL
  if (identical(ctx$engine, "r")) {
    app_log <- ctx$cfg$log_file
    if (nzchar(app_log)) app_log <- bs_abspath(bs_expanduser(app_log))
    worker_env <- bs_child_env(c(BATCH_STUDIO_LOG_FILE = app_log))
  }
  proc <- tryCatch(bs_spawn_detached(bs_worker_command(ctx, runfile), log_file, env = worker_env),
                   error = function(e) e)
  if (inherits(proc, "error")) {
    bs_run_mark_dead(root, record$runId, reason = paste0("could not start the run worker: ", conditionMessage(proc)))
    bs_lock_release(root, record$runId)
    stop(proc)
  }
  bs_lock_update(root, record$runId, proc$get_pid())
  ctx$workers[[record$runId]] <- proc
  if (identical(ctx$engine, "r")) {
    bs_log("[run ", record$runId, "] started: study=", root, " programs=", length(record$programs),
           " mode=", record$options$executionMode, " policy=", record$options$failurePolicy,
           if (is.null(record$language)) " sas=" else paste0(" ", record$language, "="),
           paste(vapply(unlist(bs_or(record$command, record$sasCommand)), bs_shlex_quote, character(1)), collapse = " "),
           " worker log=", log_file, ctx = ctx)
  }
  record$runId
}

# batch_studio.start_run + runner.start for the R engine.
bs_start_run <- function(ctx, body, source = "manual", session = NULL) {
  root <- bs_norm_root(bs_or(bs_get(body, "root"), ""))
  state <- bs_study(ctx, root)
  req <- body
  req$root <- root
  req$source <- bs_or(bs_get(body, "source"), source)
  if (is.null(bs_get(req, "user"))) req$user <- bs_whoami(session)
  record <- bs_build_record(req, settings = bs_load_settings(), programs = state$programs,
                            app_dir = ctx$cfg$app_dir, ctx = ctx)
  bs_launch_record(ctx, record)
}

# Cancel: write <runId>.cancel; after 6 s kill a worker that is still alive.
bs_run_cancel <- function(ctx, run_id) {
  record <- bs_run_get(run_id)
  if (is.null(record)) return(list(ok = FALSE, error = "run not found"))
  status <- bs_or(record$status, "")
  if (status %in% c("queued", "running")) {
    root <- record$studyRoot
    bs_cancel_request(root, run_id)
    backstop <- function() bs_cancel_backstop(ctx, root, run_id)
    if (isTRUE(ctx$cfg$cancel_backstop %||% TRUE)) later::later(backstop, BS_CANCEL_BACKSTOP_SECONDS)
  }
  list(ok = TRUE, status = status)
}

bs_kill_tree_pid <- function(pid) {
  h <- tryCatch(ps::ps_handle(as.integer(pid)), error = function(e) NULL)
  if (is.null(h)) return(invisible(FALSE))
  kids <- tryCatch(ps::ps_children(h, recursive = TRUE), error = function(e) list())
  for (k in rev(kids)) tryCatch(ps::ps_kill(k), error = function(e) NULL)
  tryCatch(ps::ps_kill(h), error = function(e) NULL)
  invisible(TRUE)
}

bs_cancel_backstop <- function(ctx, root, run_id) {
  record <- bs_read_json(bs_run_file(root, run_id), NULL)
  if (!is.list(record) || !bs_or(record$status, "") %in% c("queued", "running")) return(invisible())
  lock <- bs_lock_read(root)
  if (!is.null(lock) && identical(lock$runId, run_id) && identical(bs_or(lock$host, ""), bs_host()) &&
      bs_pid_alive(lock$pid)) {
    bs_kill_tree_pid(lock$pid)
  }
  for (i in seq_along(record$programs)) {
    if (!record$programs[[i]]$status %in% BS_TERMINAL) {
      record$programs[[i]]$status <- "Cancelled"
      record$programs[[i]]$skipReason <- "cancelled"
    }
  }
  record$status <- "cancelled"
  record$finishedAt <- bs_now_iso()
  record$summary <- bs_run_summary(record$programs)
  bs_write_json(bs_run_file(root, run_id), record)
  bs_lock_release(root, run_id)
  unlink(bs_cancel_path(root, run_id))
  invisible()
}

# ---------------------------------------------------------------------------
# Commands and script export (DoLoup batchsubmit.bat parity)
# ---------------------------------------------------------------------------

# [sas, -sysin, prog, -log, log, -print, lst, *options]; a real SAS gets
# -nosplash -icon on Windows and -noterminal elsewhere, when missing.
bs_build_command <- function(sas_cmd, program, log, lst, sas_options = "", language = "sas") {
  sas_cmd <- bs_launch_args(unlist(sas_cmd))
  options <- if (nzchar(sas_options)) bs_launch_args(bs_shlex_split(sas_options)) else character(0)
  if (language == "r") return(c(sas_cmd, options, program))
  if (language == "python") return(c(sas_cmd, options, program))
  command <- c(sas_cmd, "-sysin", program, "-log", log, "-print", lst, options)
  exe <- if (length(sas_cmd)) tolower(bs_path_name(sas_cmd[1])) else ""
  if (startsWith(exe, "sas")) {
    lowered <- tolower(options)
    extras <- if (bs_is_windows()) c("-nosplash", "-icon") else "-noterminal"
    command <- c(command, extras[!extras %in% lowered])
  }
  command
}

# Interpreter settings remain plain commands; tracing is a child-only environment.
bs_dataset_trace_env <- function(language, enabled, trace_dir, flags = character(0)) {
  if (!isTRUE(enabled) || !language %in% c("r", "python")) return(character(0))
  disabled <- if (language == "r") flags[flags %in% c("--vanilla", "--no-init-file")]
              else flags[grepl("^-[A-Za-z]*[IES][A-Za-z]*$", flags, perl = TRUE)]
  if (length(disabled)) {
    bs_log("dataset trace off: option ", disabled[1])
    return(character(0))
  }
  file <- file.path(trace_dir, if (language == "r") "batchstudio-trace.R" else "sitecustomize.py")
  if (!bs_is_file(file)) return(character(0))
  if (language == "python") {
    previous <- Sys.getenv("PYTHONPATH", "")
    return(c(PYTHONPATH = paste0(trace_dir, if (nzchar(previous)) paste0(.Platform$path.sep, previous) else "")))
  }
  c(R_PROFILE_USER = file, BATCH_STUDIO_USER_R_PROFILE = Sys.getenv("R_PROFILE_USER", ""))
}

bs_export_script <- function(root, programs, order, target_os, sas_cmd, sas_options = "", language = "sas",
                             trace = NULL, trace_dir = file.path(bs_app_dir(), "trace")) {
  by_name <- programs
  names(by_name) <- vapply(programs, function(p) p$name, character(1))
  order <- as.character(unlist(order))
  total <- length(order)
  progress <- bs_study_file(root, "progress.log")
  threshold <- if (language == "sas") 2L else 1L
  program_command <- function(prog) {
    bs_build_command(sas_cmd, prog, bs_with_suffix(prog, ".log"), bs_with_suffix(prog, ".lst"), sas_options, language)
  }
  if (is.null(trace)) {
    chosen <- if (language == "sas") FALSE else bs_load_settings()[[paste0(language, "Trace")]]
    trace <- is.null(chosen) || isTRUE(chosen)
  }
  flags <- c(bs_split_command(sas_cmd)[-1L], bs_split_command(sas_options))
  trace_env <- bs_dataset_trace_env(language, trace, trace_dir, flags)
  if (identical(target_os, "windows")) {
    literal <- function(text) gsub("%", "%%", text, fixed = TRUE)
    event <- function(kind, name = "", status = "", exit = "") {
      c("call :bs_timestamp", paste0('>>"%bs_progress%" echo %bs_ts%^|', kind,
        "^|%bs_finished%^|", total, "^|", literal(utils::URLencode(name, reserved = TRUE)), "^|", status, "^|", exit, "^|^|"))
    }
    lines <- c("@echo off",
               paste0("rem Batch Studio run script for ", root),
               paste0("rem Generated ", bs_now_iso(), " - programs run in dependency order"),
               if (length(order)) paste0("REM PROGRAM: ", literal(order)) else character(0), "",
               paste0('if not exist "', literal(dirname(progress)), '" mkdir "', literal(dirname(progress)), '"'),
               paste0('set "bs_progress=', literal(progress), '"'), 'set "bs_finished=0"', event("run-start"))
    if (length(trace_env) && language == "python") lines <- c(lines, 'set "bs_original_pythonpath=%PYTHONPATH%"')
    if (length(trace_env) && language == "r") lines <- c(lines, 'set "BATCH_STUDIO_USER_R_PROFILE=%R_PROFILE_USER%"')
    for (name in order) {
      prog <- by_name[[name]]$path
      command <- program_command(prog)
      command_line <- bs_list2cmdline(command)
      inject <- if (!length(trace_env)) character(0) else if (language == "python") {
        paste0('set "PYTHONPATH=', literal(trace_dir), ';%bs_original_pythonpath%"')
      } else paste0('set "R_PROFILE_USER=', literal(trace_env[["R_PROFILE_USER"]]), '"')
      lines <- c(lines, event("start", name, "Running"), inject, sprintf('cd /d "%s"', literal(bs_path_parent(prog))),
                 paste0(literal(command_line),
                        if (language != "sas") paste0(" > ", literal(bs_list2cmdline(bs_with_suffix(prog, ".log"))), " 2>&1") else ""),
                 'set "bs_exit=%errorlevel%"', 'set /a bs_finished+=1 >nul', 'set "bs_status=Ran"',
                 sprintf('if %%bs_exit%% geq %d set "bs_status=Error"', threshold),
                 'if %bs_exit% lss 0 set "bs_status=Error"',
                 'if "%bs_status%"=="Error" echo Program failed with exit code %bs_exit%',
                 event("end", name, "%bs_status%", "%bs_exit%"))
    }
    lines <- c(lines, event("run-end", status = "finished"), "goto :eof", "", ":bs_timestamp",
      'for /f "delims=" %%T in (\'powershell -NoProfile -Command "[DateTime]::UtcNow.ToString(\\\"o\\\")"\') do set "bs_ts=%%T"',
      "exit /b 0")
  } else {
    event <- function(kind, name = "", status = "''", exit = "''") {
      paste0("printf '%s|", kind, "|%s|", total, "|%s|%s|%s||\\n' ",
        '"$(TZ=UTC date +%Y-%m-%dT%H:%M:%SZ)" "$bs_finished" ',
        bs_shlex_quote(utils::URLencode(name, reserved = TRUE)), " ", status, " ", exit, ' >> "$bs_progress"')
    }
    lines <- c("#!/bin/sh", "set -u", paste0("# Batch Studio run script for ", root),
               paste0("# Generated ", bs_now_iso(), " - programs run in dependency order"),
               if (length(order)) paste0("# PROGRAM: ", order) else character(0), "",
               paste0("mkdir -p ", bs_shlex_quote(dirname(progress))),
               paste0("bs_progress=", bs_shlex_quote(progress)), "bs_finished=0", event("run-start"))
    for (name in order) {
      prog <- by_name[[name]]$path
      command <- program_command(prog)
      inject <- if (!length(trace_env)) "" else if (language == "python") {
        paste0("PYTHONPATH=", bs_shlex_quote(trace_dir), '"${PYTHONPATH:+:$PYTHONPATH}" ')
      } else paste0('BATCH_STUDIO_USER_R_PROFILE="${R_PROFILE_USER-}" R_PROFILE_USER=', bs_shlex_quote(trace_env[["R_PROFILE_USER"]]), " ")
      lines <- c(lines, event("start", name, "Running"),
                 paste0("cd ", bs_shlex_quote(bs_path_parent(prog)), " && ", inject,
                        paste(vapply(command, bs_shlex_quote, character(1)), collapse = " "),
                        if (language != "sas") paste0(" > ", bs_shlex_quote(bs_with_suffix(prog, ".log")), " 2>&1") else ""),
                 "bs_exit=$?", "bs_finished=$((bs_finished + 1))", "bs_status=Ran",
                 paste0('if [ "$bs_exit" -ge ', threshold, ' ] || [ "$bs_exit" -lt 0 ]; then'),
                 "  bs_status=Error", '  echo "Program failed with exit code $bs_exit"', "fi",
                 event("end", name, '"$bs_status"', '"$bs_exit"'))
    }
    lines <- c(lines, event("run-end", status = "finished"))
  }
  paste0(paste(lines, collapse = "\n"), "\n")
}

bs_parse_run_script <- function(text) {
  lines <- strsplit(text, "\n", fixed = TRUE)[[1]]
  programs <- character(0)
  for (line in lines) {
    match <- regmatches(line, regexec("(*UCP)^\\s*(?:REM|#)\\s+PROGRAM:\\s*(.+?)\\s*$", line,
                                     ignore.case = TRUE, perl = TRUE))[[1]]
    if (length(match) < 2L) next
    name <- match[2]
    if (grepl("(*UCP)^\\s*REM\\s", line, ignore.case = TRUE, perl = TRUE)) name <- gsub("%%", "%", name, fixed = TRUE)
    programs <- c(programs, name)
  }
  programs
}
