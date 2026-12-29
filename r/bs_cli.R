#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio - R Shiny edition: headless commands.
#
#   Rscript bs_cli.R check [--root R]              environment and configuration check
#   Rscript bs_cli.R plan --root R [--json]
#   Rscript bs_cli.R run --root R [--classes sdtm,adam] [--programs a,b] [--mode waves] [--workers 4] [--policy p]
#   Rscript bs_cli.R run --schedule <id>           what cron / Task Scheduler / Connect call
#   Rscript bs_cli.R run-worker <runfile>          execute a prepared run record (the app starts this)
#   Rscript bs_cli.R selftest                      used by tools/check_env.R
# Global: --data-dir D (before the command). Same commands, output and exit
# codes as `python batch_studio.py` (run: 0 ok, 1 warnings, 2 error/skipped,
# 3 could not start).
#
# source() this file and call bs_cli_main(c("run", "--schedule", id)) from a
# Posit Connect scheduled document.

bs_cli_app_dir <- function() {
  file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
  if (length(file_arg)) return(dirname(normalizePath(sub("^--file=", "", file_arg[1]), mustWork = FALSE)))
  for (i in rev(seq_len(sys.nframe()))) {
    of <- sys.frame(i)$ofile
    if (!is.null(of)) return(dirname(normalizePath(of, mustWork = FALSE)))
  }
  normalizePath(getOption("batch_studio.app_dir", getwd()), mustWork = FALSE)
}

local({
  app_dir <- bs_cli_app_dir()
  if (!exists("bs_dispatch", mode = "function")) {
    for (f in sort(list.files(file.path(app_dir, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) {
      source(f, local = globalenv())
    }
  }
  options(batch_studio.app_dir = app_dir)
})

bs_cli_usage <- function() {
  paste("usage: bs_cli.R [--data-dir DIR] {check,plan,run,run-worker,selftest} ...",
        "  check [--root R]",
        "  plan --root R [--json]",
        "  run [--root R | --schedule ID] [--classes C] [--programs P] [--mode {sequential,waves}]",
        "      [--workers N] [--policy {continue,skip-dependents,stop}]",
        "  run-worker RUNFILE", sep = "\n")
}

bs_cli_parse <- function(args) {
  opts <- list(data_dir = NULL, command = NULL, root = NULL, json = FALSE, schedule = NULL, classes = "",
               programs = "", mode = "sequential", workers = 2L, policy = "skip-dependents", runfile = NULL)
  i <- 1L
  value <- function() {
    if (i + 1L > length(args)) stop(sprintf("argument %s: expected one argument", args[i]))
    args[i + 1L]
  }
  while (i <= length(args)) {
    a <- args[i]
    if (a == "--data-dir") { opts$data_dir <- value(); i <- i + 2L; next }
    if (startsWith(a, "--data-dir=")) { opts$data_dir <- sub("^--data-dir=", "", a); i <- i + 1L; next }
    if (is.null(opts$command) && !startsWith(a, "-")) {
      if (!a %in% c("check", "plan", "run", "run-worker", "selftest")) stop(sprintf("invalid choice: '%s'", a))
      opts$command <- a
      i <- i + 1L
      next
    }
    if (a == "--root") { opts$root <- value(); i <- i + 2L; next }
    if (a == "--json") { opts$json <- TRUE; i <- i + 1L; next }
    if (a == "--schedule") { opts$schedule <- value(); i <- i + 2L; next }
    if (a == "--classes") { opts$classes <- value(); i <- i + 2L; next }
    if (a == "--programs") { opts$programs <- value(); i <- i + 2L; next }
    if (a == "--mode") {
      opts$mode <- value()
      if (!opts$mode %in% BS_MODES) stop(sprintf("argument --mode: invalid choice: '%s'", opts$mode))
      i <- i + 2L; next
    }
    if (a == "--workers") {
      w <- value()
      if (!grepl("^-?[0-9]+$", w)) stop(sprintf("argument --workers: invalid int value: '%s'", w))
      opts$workers <- as.integer(w); i <- i + 2L; next
    }
    if (a == "--policy") {
      opts$policy <- value()
      if (!opts$policy %in% BS_POLICIES) stop(sprintf("argument --policy: invalid choice: '%s'", opts$policy))
      i <- i + 2L; next
    }
    if (identical(opts$command, "run-worker") && is.null(opts$runfile) && !startsWith(a, "-")) {
      opts$runfile <- a; i <- i + 1L; next
    }
    stop(sprintf("unrecognized arguments: %s", a))
  }
  if (identical(opts$command, "plan") && is.null(opts$root)) stop("the following arguments are required: --root")
  if (identical(opts$command, "run-worker") && is.null(opts$runfile)) stop("the following arguments are required: runfile")
  opts
}

bs_cli_out <- function(...) cat(paste0(..., collapse = ""), "\n", sep = "")
bs_cli_err <- function(...) cat(paste0(..., collapse = ""), "\n", sep = "", file = stderr())

bs_cli_ctx <- function(opts) {
  overrides <- list(engine = "r", scheduler = FALSE)
  if (!is.null(opts$data_dir)) overrides$data_dir <- opts$data_dir
  cfg <- bs_load_config(overrides = overrides, app_dir = getOption("batch_studio.app_dir"))
  bs_context(cfg)
}

bs_cli_check <- function(ctx, opts) {
  cfg <- ctx$cfg
  bs_cli_out(BS_APP_NAME, " ", BS_VERSION, " (R Shiny edition)")
  bs_cli_out(R.version.string, " (", file.path(R.home("bin"), "R"), ")")
  bs_cli_out("User data folder: ", bs_data_dir())
  required <- c("www/index.html", "www/css/batch-studio.css", "www/css/theme.css", "www/js/bs-app.js",
                "www/js/bs-shiny-bridge.js", "R/sasdeps.R", "R/runner.R", "config/domain_order.json", "app.R")
  missing <- required[!file.exists(file.path(cfg$app_dir, required))]
  bs_cli_out("App files: ", if (!length(missing)) "all present" else paste0("MISSING ", paste(missing, collapse = ", ")))
  settings <- bs_load_settings()
  exe <- bs_split_command(settings$sasExecutable)
  found <- bs_is_file(exe[1]) || nzchar(Sys.which(exe[1]))
  bs_cli_out("SAS command: ", paste(exe, collapse = " "), " (", if (found) "found" else "NOT FOUND on PATH - set it in Settings", ")")
  order <- bs_load_domain_order(opts$root, bs_default_domain_order_file(ctx))
  bs_cli_out("Domain order: ", order$source, " (", length(order$sdtm), " SDTM, ", length(order$adam), " ADaM)")
  if (!is.null(opts$root)) {
    root <- bs_norm_root(opts$root)
    programs <- bs_scan_study(root, setup_names = bs_or(settings$setupNames, BS_DEFAULT_SETUP_NAMES),
                              language = bs_study_language(root))
    with_logs <- sum(vapply(programs, function(p) nzchar(p$log_path), logical(1)))
    bs_cli_out("Study ", root, ": ", length(programs), " programs, ", with_logs, " with logs")
  }
  if (length(missing)) 2L else 0L
}

bs_cli_plan <- function(ctx, opts) {
  root <- bs_norm_root(opts$root)
  if (!dir.exists(root)) {
    bs_cli_err("ERROR: study folder not found: ", root)
    return(3L)
  }
  settings <- bs_load_settings()
  programs <- bs_scan_study(root, setup_names = bs_or(settings$setupNames, BS_DEFAULT_SETUP_NAMES),
                            language = bs_study_language(root))
  plan <- bs_make_plan(ctx, root, programs)
  if (isTRUE(opts$json)) {
    bs_cli_out(bs_to_json(bs_plan_as_list(plan), pretty = TRUE))
    return(0L)
  }
  for (w in seq_along(plan$waves)) {
    names_w <- plan$waves[[w]]
    bs_cli_out("wave ", w - 1L, ": ", paste(sprintf("%s [%s]", names_w, vapply(names_w, function(n) plan$classes[[n]], character(1))), collapse = ", "))
  }
  for (cycle in plan$cycles) bs_cli_out("cycle: ", paste(cycle, collapse = " -> "))
  0L
}

bs_run_exit_code <- function(record) {
  s <- record$summary
  if (s$errors || s$skipped) return(2L)
  if (any(vapply(record$programs, function(r) bs_truthy(r$issues$warnings), logical(1)))) 1L else 0L
}

# Build, lock and execute a run in this process (the headless `run`).
bs_cli_run_inline <- function(ctx, body, source) {
  root <- bs_norm_root(body$root)
  state <- bs_study(ctx, root)
  req <- body
  req$root <- root
  req$source <- bs_or(bs_get(body, "source"), source)
  if (is.null(bs_get(req, "user"))) req$user <- bs_whoami(NULL)
  record <- bs_build_record(req, settings = bs_load_settings(), programs = state$programs)
  got <- bs_lock_acquire(root, record$runId)
  if (!isTRUE(got$ok)) bs_run_conflict(got$active)
  runfile <- bs_run_file(root, record$runId)
  bs_write_json(runfile, record)
  bs_cli_out("Run ", record$runId, " started for ", root)
  bs_worker_main(runfile)
}

bs_cli_run <- function(ctx, opts) {
  if (is.null(opts$schedule) && is.null(opts$root)) {
    bs_cli_err("ERROR: run needs --root or --schedule")
    return(3L)
  }
  record <- tryCatch({
    if (!is.null(opts$schedule)) {
      rec <- bs_sched_get(opts$schedule)
      if (is.null(rec)) {
        bs_cli_err("ERROR: schedule ", opts$schedule, " not found")
        return(3L)
      }
      minute <- format(Sys.time(), "%Y%m%dT%H%M")
      if (!bs_exclusive_create(bs_sched_firing_path(rec, paste0("cli", minute)), bs_now_iso())) {
        bs_cli_err("ERROR: schedule ", rec$id, " already fired this minute")
        return(3L)
      }
      bs_cli_run_inline(ctx, bs_scheduled_body(ctx, rec), paste0("schedule:", rec$id))
    } else {
      root <- bs_allow_root(ctx, opts$root)
      state <- bs_scan(ctx, root)
      plan <- bs_make_plan(ctx, root, state$programs)
      names_v <- plan$order
      if (nzchar(opts$classes)) {
        wanted <- tolower(trimws(strsplit(opts$classes, ",", fixed = TRUE)[[1]]))
        names_v <- names_v[vapply(names_v, function(n) plan$classes[[n]], character(1)) %in% wanted]
      }
      if (nzchar(opts$programs)) {
        wanted <- trimws(strsplit(opts$programs, ",", fixed = TRUE)[[1]])
        names_v <- names_v[names_v %in% wanted]
      }
      bs_cli_run_inline(ctx, list(root = root, programs = bs_arr(names_v), orderMode = "dependency",
                                  options = list(executionMode = opts$mode, maxWorkers = opts$workers,
                                                 failurePolicy = opts$policy)), "cli")
    }
  }, bs_run_conflict = function(e) e, bs_value_error = function(e) e)
  if (is.numeric(record)) return(record)
  if (inherits(record, "condition")) {
    bs_cli_err("ERROR: ", conditionMessage(record))
    return(3L)
  }
  for (row in record$programs) {
    extra <- if (nzchar(row$skipReason)) paste0(" (", row$skipReason, ")") else ""
    bs_cli_out("  ", bs_ljust(row$status, 10L), " ", row$name, extra)
  }
  s <- record$summary
  bs_cli_out(sprintf("Done: %d ran, %d error(s), %d skipped, %d cancelled", s$ran, s$errors, s$skipped, s$cancelled))
  bs_run_exit_code(record)
}

bs_cli_main <- function(args = commandArgs(TRUE)) {
  opts <- tryCatch(bs_cli_parse(args), error = function(e) e)
  if (inherits(opts, "error")) {
    bs_cli_err(bs_cli_usage())
    bs_cli_err("bs_cli.R: error: ", conditionMessage(opts))
    return(2L)
  }
  if (identical(opts$command, "selftest")) {
    Sys.sleep(1)
    bs_cli_out("selftest ok ", Sys.getpid())
    return(0L)
  }
  ctx <- tryCatch(bs_cli_ctx(opts), error = function(e) e)
  if (inherits(ctx, "error")) {
    bs_cli_err("ERROR: cannot create the data folder - ", conditionMessage(ctx))
    return(2L)
  }
  if (is.null(opts$command)) {
    bs_cli_err(bs_cli_usage())
    return(2L)
  }
  switch(opts$command,
    check = bs_cli_check(ctx, opts),
    plan = bs_cli_plan(ctx, opts),
    run = bs_cli_run(ctx, opts),
    "run-worker" = {
      record <- tryCatch(bs_worker_main(opts$runfile), error = function(e) e)
      if (inherits(record, "error")) {
        bs_cli_err("ERROR: ", conditionMessage(record))
        3L
      } else bs_run_exit_code(record)
    })
}

if (sys.nframe() == 0L) quit(save = "no", status = bs_cli_main(commandArgs(TRUE)))
