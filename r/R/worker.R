# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - the run worker.
# Executes one prepared run record (runs/<hash>/<runId>.json, status "queued")
# in the foreground: `Rscript bs_cli.R run-worker <runfile>`. Port of
# python/runner.py _execute / _run_sequential / _run_waves / _run_one /
# _terminate, with processx children instead of threads.
#
#   sequential  list order, one at a time
#   waves       a ready-queue: a program starts once every producer before it
#               in the list has finished as Ran (Error/Skipped/Cancelled too
#               under the continue policy); at most maxWorkers at once
# Failure policy: skip-dependents (default) | stop | continue.
# <runId>.cancel stops the run; active.lock is released at the end.

bs_launch_args <- function(cmd) {
  # On Windows, shlex (posix=False) keeps the quotes of "C:\Program Files\...\sas.exe".
  if (bs_is_windows()) cmd <- sub("^\"(.*)\"$", "\\1", cmd)
  cmd
}

bs_worker_main <- function(runfile, verbose = FALSE) {
  record <- bs_read_json(runfile, NULL)
  if (!is.list(record) || is.null(record$runId) || is.null(record$programs)) stop("not a run record: ", runfile)
  w <- new.env(parent = emptyenv())
  w$record <- record
  w$runfile <- runfile
  w$root <- record$studyRoot
  w$run_id <- record$runId
  w$cancel <- FALSE
  w$procs <- list()
  bs_worker_update(w, status = "running", startedAt = bs_now_iso())
  options <- w$record$options
  tryCatch({
    bs_progress_append(w, "run-start")
    if (isTRUE(options$deleteOldLogs)) {
      for (row in w$record$programs) {
        unlink(c(bs_with_suffix(row$path, ".log"), bs_with_suffix(row$path, ".lst")))
      }
    }
    if (identical(options$executionMode, "waves")) bs_run_waves(w) else bs_run_sequential(w)
  }, finally = {
    for (row in w$record$programs) {
      if (row$status %in% c("Not started", "Queued")) {
        bs_worker_set_row(w, row$name, status = "Cancelled",
                          skipReason = if (nzchar(row$skipReason)) row$skipReason else if (w$cancel) "cancelled" else "")
      }
    }
    bs_worker_update(w, status = if (w$cancel) "cancelled" else "finished", finishedAt = bs_now_iso())
    bs_progress_append(w, "run-end")
    summary <- bs_run_summary(w$record$programs)
    bs_log("[run ", w$run_id, "] finished: ", summary$ran, " ran, ", summary$errors,
           " error, ", summary$skipped, " skipped, ", summary$cancelled, " cancelled")
    bs_prune_runs(w$root)
    bs_lock_release(w$root, w$run_id)
    unlink(bs_cancel_path(w$root, w$run_id))
  })
  w$record
}

bs_worker_persist <- function(w) {
  w$record$summary <- bs_run_summary(w$record$programs)
  bs_write_json(w$runfile, w$record)
}

bs_worker_update <- function(w, ...) {
  fields <- list(...)
  for (k in names(fields)) w$record[k] <- list(fields[[k]])
  bs_worker_persist(w)
}

bs_worker_set_row <- function(w, name, ...) {
  fields <- list(...)
  changed <- NULL
  for (i in seq_along(w$record$programs)) {
    if (identical(w$record$programs[[i]]$name, name)) {
      previous <- w$record$programs[[i]]$status
      for (k in names(fields)) w$record$programs[[i]][k] <- list(fields[[k]])
      if (!is.null(fields$status) && !identical(previous, fields$status)) changed <- w$record$programs[[i]]
    }
  }
  bs_worker_persist(w)
  if (!is.null(changed)) {
    if (changed$status == "Running") bs_progress_append(w, "start", changed)
    if (changed$status %in% BS_TERMINAL) bs_progress_append(w, "end", changed)
  }
  if (bs_or(fields$status, "") %in% c("Skipped", "Cancelled") && !"exitCode" %in% names(fields)) {
    bs_log("[run ", w$run_id, "] ", name, ": ", fields$status,
           " reason=", bs_or(fields$skipReason, ""))
  }
}

bs_worker_rows <- function(w) {
  rows <- w$record$programs
  names(rows) <- vapply(rows, function(r) r$name, character(1))
  rows
}

bs_worker_cancelled <- function(w) {
  if (!w$cancel && bs_cancel_requested(w$root, w$run_id)) w$cancel <- TRUE
  w$cancel
}

# Why a program must be skipped, or "".
bs_blocked_reason <- function(row, rows, policy) {
  if (!identical(policy, "skip-dependents")) return("")
  for (producer in unlist(row$dependsOn)) {
    status <- rows[[producer]]$status
    if (status %in% c("Error", "Skipped", "Cancelled")) {
      origin <- if (status == "Skipped") {
        parts <- strsplit(rows[[producer]]$skipReason, ": ", fixed = TRUE)[[1]]
        if (length(parts) > 1L) paste(parts[-1], collapse = ": ") else rows[[producer]]$skipReason
      } else producer
      return(paste0("upstream failed: ", origin))
    }
  }
  ""
}

bs_run_sequential <- function(w) {
  policy <- w$record$options$failurePolicy
  stopped <- FALSE
  for (name in vapply(w$record$programs, function(r) r$name, character(1))) {
    if (bs_worker_cancelled(w)) return(invisible())
    rows <- bs_worker_rows(w)
    if (stopped) {
      bs_worker_set_row(w, name, status = "Cancelled", skipReason = "stopped after a failure")
      next
    }
    reason <- bs_blocked_reason(rows[[name]], rows, policy)
    if (nzchar(reason)) {
      bs_worker_set_row(w, name, status = "Skipped", skipReason = reason)
      next
    }
    job <- bs_start_one(w, rows[[name]])
    if (is.null(job$proc)) {
      status <- job$status
    } else {
      repeat {
        job$proc$wait(BS_TICK * 1000)
        if (!job$proc$is_alive()) break
        if (bs_worker_cancelled(w)) { bs_terminate(job$proc); break }
        if (job$timeout > 0 && as.numeric(Sys.time()) - job$started > job$timeout) {
          job$timed_out <- TRUE
          bs_terminate(job$proc)
          break
        }
      }
      status <- bs_finish_one(w, job)
    }
    if (status == "Error" && identical(policy, "stop")) stopped <- TRUE
  }
  invisible()
}

bs_run_waves <- function(w) {
  policy <- w$record$options$failurePolicy
  max_workers <- w$record$options$maxWorkers
  pending <- vapply(w$record$programs, function(r) r$name, character(1))
  running <- list()
  stopped <- FALSE
  repeat {
    if (!length(pending) && !length(running)) break
    if (bs_worker_cancelled(w)) break
    rows <- bs_worker_rows(w)
    for (name in pending) {
      row <- rows[[name]]
      if (stopped) {
        bs_worker_set_row(w, name, status = "Cancelled", skipReason = "stopped after a failure")
        pending <- pending[pending != name]
        next
      }
      reason <- bs_blocked_reason(row, rows, policy)
      if (nzchar(reason)) {
        bs_worker_set_row(w, name, status = "Skipped", skipReason = reason)
        pending <- pending[pending != name]
        rows <- bs_worker_rows(w)
        next
      }
      ok_status <- if (identical(policy, "continue")) BS_TERMINAL else "Ran"
      deps <- unlist(row$dependsOn)
      done <- all(vapply(deps, function(p) rows[[p]]$status %in% ok_status, logical(1)))
      if (done && length(running) < max_workers) {
        bs_worker_set_row(w, name, status = "Queued")
        job <- bs_start_one(w, row)
        pending <- pending[pending != name]
        if (is.null(job$proc)) {
          if (job$status == "Error" && identical(policy, "stop")) stopped <- TRUE
        } else {
          running[[name]] <- job
        }
      }
    }
    if (!length(running)) {
      if (length(pending) && !bs_worker_cancelled(w)) {
        Sys.sleep(BS_TICK)
        next
      }
      break
    }
    procs <- lapply(running, function(j) j$proc)
    processx::poll(procs, as.integer(BS_TICK * 1000))
    now <- as.numeric(Sys.time())
    for (name in names(running)) {
      job <- running[[name]]
      if (job$proc$is_alive() && job$timeout > 0 && now - job$started > job$timeout) {
        job$timed_out <- TRUE
        bs_terminate(job$proc)
      }
      if (!job$proc$is_alive()) {
        running[[name]] <- NULL
        if (bs_finish_one(w, job) == "Error" && identical(policy, "stop")) stopped <- TRUE
      }
    }
  }
  for (name in names(running)) {               # cancelled: stop what is still running
    job <- running[[name]]
    bs_terminate(job$proc)
    bs_finish_one(w, job)
  }
  invisible()
}

# Start one program; returns a job (or a finished job with proc = NULL).
bs_start_one <- function(w, row) {
  if (bs_worker_cancelled(w)) {
    bs_worker_set_row(w, row$name, status = "Cancelled", skipReason = "cancelled")
    return(list(proc = NULL, status = "Cancelled"))
  }
  program <- row$path
  log <- bs_with_suffix(program, ".log")
  lst <- bs_with_suffix(program, ".lst")
  language <- bs_or(w$record$language, "sas")
  timeout <- as.numeric(w$record$options$timeoutMinutes) * 60
  interpreter <- bs_or(w$record$command, w$record$sasCommand)
  extra <- if (language == "sas") bs_or(w$record$options$sasOptions, "") else bs_or(w$record$options$commandOptions, "")
  command <- bs_build_command(unlist(interpreter), program, log, lst, extra, language)
  started <- as.numeric(Sys.time())
  bs_worker_set_row(w, row$name, status = "Running", startedAt = bs_now_iso())
  console <- if (language == "sas") tempfile("bs-console-", fileext = ".txt") else log
  args <- bs_launch_args(command)
  trace_env <- bs_dataset_trace_env(language, isTRUE(w$record$trace), bs_or(w$record$traceDir, ""), args[-1L])
  if (language != "r") trace_env <- c(bs_library_env(), trace_env)
  bs_log("[run ", w$run_id, "] ", row$name, ": command: ",
         paste(vapply(args, bs_shlex_quote, character(1)), collapse = " "),
         "\n    cwd: ", bs_path_parent(program))
  proc <- tryCatch(
    processx::process$new(args[1], args[-1], wd = bs_path_parent(program), stdout = console, stderr = "2>&1",
                          stdin = NULL, cleanup = TRUE, cleanup_tree = TRUE, windows_hide_window = TRUE,
                          env = bs_child_env(trace_env)),
    error = function(e) e)
  if (inherits(proc, "error")) {
    executable <- switch(language, sas = "SAS", r = "Rscript", python = "Python")
    reason <- paste0("could not start ", executable, ": ", conditionMessage(proc))
    bs_log("[run ", w$run_id, "] ", row$name, ": Error: ", reason)
    bs_worker_set_row(w, row$name, status = "Error", endedAt = bs_now_iso(), skipReason = "",
                      console = reason)
    if (language == "sas") unlink(console)
    return(list(proc = NULL, status = "Error"))
  }
  list(proc = proc, name = row$name, started = started, console = console, log = log, lst = lst, language = language, command = args,
       timeout = timeout, timed_out = FALSE)
}

# Terminate the process tree: SIGTERM, then kill after the grace period.
bs_terminate <- function(proc) {
  if (!proc$is_alive()) return(invisible())
  if (bs_is_windows()) {
    tryCatch(proc$kill_tree(), error = function(e) NULL)
  } else {
    tryCatch(proc$signal(tools::SIGTERM), error = function(e) NULL)
    proc$wait(BS_KILL_GRACE_SECONDS * 1000)
    if (proc$is_alive()) tryCatch(proc$kill_tree(), error = function(e) NULL)
  }
  proc$wait(BS_KILL_GRACE_SECONDS * 1000)
  tryCatch(proc$kill_tree(), error = function(e) NULL)       # leftover grandchildren
  invisible()
}

bs_console_tail <- function(path) {
  if (!bs_is_file(path)) return("")
  size <- file.info(path)$size
  con <- file(path, open = "rb")
  on.exit(close(con))
  if (size > 4000) seek(con, size - 4000)
  bs_decode_utf8(readBin(con, "raw", n = 4000L))
}

bs_finish_one <- function(w, job) {
  proc <- job$proc
  proc$wait(-1)
  exit_code <- proc$get_exit_status()
  language <- bs_or(job$language, bs_or(w$record$language, "sas"))
  if (language == "python") {
    # Python has no verbose command echo; retain the exact invocation as a
    # diagnostic footer alongside its console output.
    tryCatch(cat("\nCommand: ", paste(vapply(job$command, bs_shlex_quote, character(1)), collapse = " "),
                 "\n", file = job$log, append = TRUE, sep = ""),
             error = function(e) bs_log("[run ", w$run_id, "] could not log Python command: ", conditionMessage(e)))
  }
  output <- bs_console_tail(job$console)
  if (language == "sas") unlink(job$console)
  mt <- function(p) if (bs_is_file(p)) as.numeric(file.info(p)$mtime) else NA_real_
  log_mtime <- mt(job$log)
  log_updated <- !is.na(log_mtime) && log_mtime >= job$started - 1
  summary <- if (!log_updated) NULL else if (language == "sas") bs_log_summarize(job$log) else bs_code_log_summary(job$log, language)
  issues <- list(errors = as.integer(bs_or(summary$actionable$errors, 0L)),
                 warnings = as.integer(bs_or(summary$actionable$warnings, 0L)),
                 notable = as.integer(bs_or(summary$counts$notable, 0L)),
                 notes = as.integer(bs_or(summary$counts$notes, 0L)))
  outputs <- if (is.null(summary)) list() else summary$outputs
  lst_mtime <- mt(job$lst)
  if (language == "sas" && !is.na(lst_mtime) && lst_mtime >= job$started - 1) {
    outputs[[length(outputs) + 1L]] <- list(kind = "lst", path = job$lst, exists = TRUE)
  }
  if (bs_worker_cancelled(w)) {
    status <- "Cancelled"; reason <- "cancelled"
  } else if (isTRUE(job$timed_out)) {
    status <- "Error"; reason <- "timeout"
  } else if (language != "sas" && !is.null(exit_code) && !is.na(exit_code) && exit_code == 0) {
    status <- "Ran"; reason <- ""
  } else if (language == "sas" && !is.null(exit_code) && !is.na(exit_code) && exit_code >= 0 && exit_code <= 1 && log_updated) {
    status <- "Ran"; reason <- ""
  } else {
    status <- "Error"; reason <- if (log_updated) "" else "log was not written"
  }
  if (status == "Ran" && issues$errors > 0L) {   # a clean exit code does not make a log with errors a success
    status <- "Error"; reason <- "errors in the log"
  }
  bs_worker_set_row(w, job$name, status = status, exitCode = if (is.null(exit_code)) NULL else as.integer(exit_code),
                    endedAt = bs_now_iso(), runtime = bs_or(summary$realTime, ""), issues = issues,
                    logUpdated = log_updated, outputs = outputs, skipReason = reason, console = output)
  bs_log("[run ", w$run_id, "] ", job$name, ": ", status,
         " exit=", if (is.null(exit_code)) "-" else exit_code,
         " reason=", if (nzchar(reason)) reason else "-", " log=", job$log,
         " logUpdated=", log_updated, " runtime=", bs_or(summary$realTime, ""))
  if (identical(status, "Error")) {
    if (language == "sas" && log_updated) {
      # Reading diagnostic excerpts must never interrupt run completion.
      errors <- tryCatch({
        con <- file(job$log, open = "rt")
        tryCatch({
          found <- character(0)
          repeat {
            lines <- readLines(con, n = 256L, warn = FALSE)
            found <- c(found, lines[grepl("^ERROR", lines, perl = TRUE)])
            if (length(found) >= 5L || !length(lines)) break
          }
          head(found, 5L)
        }, finally = close(con))
      }, error = function(e) character(0))
      if (length(errors)) bs_log("[run ", w$run_id, "] ", job$name, ": SAS errors:\n    ",
                                 paste(errors, collapse = "\n    "))
    }
    if (nzchar(output)) {
      lines <- tail(strsplit(output, "\n", fixed = TRUE)[[1]], 20L)
      bs_log("[run ", w$run_id, "] ", job$name, ":\n    console:\n    ",
             paste(lines, collapse = "\n    "))
    }
  }
  status
}
