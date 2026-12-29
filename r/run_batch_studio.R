#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio - R Shiny edition launcher (the twin of `python batch_studio.py`).
#
#   Rscript run_batch_studio.R                        first free port 8840-8859, opens the browser
#   Rscript run_batch_studio.R --port 8850 --no-open
#   Rscript run_batch_studio.R --root /studies/xyz101 pre-allow a study folder; repeatable
#   Rscript run_batch_studio.R --server-roots /studies:/shared   only these folders (shared servers)
#   Rscript run_batch_studio.R --engine r|python|auto
#   Rscript run_batch_studio.R --data-dir D:/bs_data
#   Rscript run_batch_studio.R --no-scheduler
#   Rscript run_batch_studio.R --check
#   Rscript bs_cli.R check|plan|run ...               headless
#
# The port range is the Python edition's, so a desktop user who switches
# editions on the same port keeps the browser's localStorage (theme).

bs_launcher_dir <- function() {
  file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
  if (length(file_arg)) return(dirname(normalizePath(sub("^--file=", "", file_arg[1]), mustWork = FALSE)))
  normalizePath(getwd(), mustWork = FALSE)
}

bs_launcher_usage <- function() {
  cat(paste(
    "usage: run_batch_studio.R [--port PORT] [--host HOST] [--no-open] [--root DIR]...",
    "                          [--server-roots DIRS] [--engine {r,python,auto}] [--data-dir DIR]",
    "                          [--no-scheduler] [--check]", sep = "\n"), "\n")
}

bs_launcher_args <- function(args) {
  opts <- list(port = NULL, host = "127.0.0.1", open = TRUE, roots = character(0), server_roots = NULL,
               engine = NULL, data_dir = NULL, scheduler = TRUE, check = FALSE)
  i <- 1L
  need <- function() {
    if (i + 1L > length(args)) { bs_launcher_usage(); quit(status = 2) }
    args[i + 1L]
  }
  while (i <= length(args)) {
    a <- args[i]
    if (a %in% c("-h", "--help")) { bs_launcher_usage(); quit(status = 0) }
    else if (a == "--port") {
      value <- need()
      port <- if (grepl("^[0-9]+$", value)) suppressWarnings(as.integer(value)) else NA_integer_
      if (is.na(port) || port < 1L || port > 65535L) {
        bs_launcher_usage()
        cat("error: argument --port: invalid int value: '", value, "'\n", sep = "", file = stderr())
        quit(save = "no", status = 2L)
      }
      opts$port <- port
      i <- i + 1L
    }
    else if (a == "--host") { opts$host <- need(); i <- i + 1L }
    else if (a == "--no-open") opts$open <- FALSE
    else if (a == "--root") { opts$roots <- c(opts$roots, need()); i <- i + 1L }
    else if (a == "--server-roots") { opts$server_roots <- need(); i <- i + 1L }
    else if (a == "--engine") { opts$engine <- need(); i <- i + 1L }
    else if (a == "--data-dir") { opts$data_dir <- need(); i <- i + 1L }
    else if (a == "--no-scheduler") opts$scheduler <- FALSE
    else if (a == "--check") opts$check <- TRUE
    else { bs_launcher_usage(); cat("error: unrecognized argument ", a, "\n", sep = ""); quit(status = 2) }
    i <- i + 1L
  }
  opts
}

bs_port_free <- function(host, port) {
  srv <- tryCatch(httpuv::startServer(host, port, list(call = function(req) list(status = 200L, body = ""))),
                  error = function(e) NULL)
  if (is.null(srv)) return(FALSE)
  httpuv::stopServer(srv)
  TRUE
}

bs_select_port <- function(host, wanted) {
  if (!is.null(wanted)) {
    if (bs_port_free(host, wanted)) return(wanted)
    cat("ERROR: port ", wanted, " is already in use.\n", sep = "", file = stderr())
    return(NULL)
  }
  for (port in BS_START_PORT:BS_END_PORT) {
    if (bs_port_free(host, port)) return(port)
    cat("Port ", port, " is in use. Checking the next available port.\n", sep = "")
  }
  cat(sprintf("ERROR: all ports %d-%d are in use. Pass --port.\n", BS_START_PORT, BS_END_PORT), file = stderr())
  NULL
}

local({
  app_dir <- bs_launcher_dir()
  opts <- bs_launcher_args(commandArgs(TRUE))
  for (f in sort(list.files(file.path(app_dir, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) {
    source(f, local = globalenv())
  }
  loopback <- opts$host %in% c("127.0.0.1", "localhost", "::1")
  overrides <- list(scheduler = opts$scheduler, guard = if (loopback) "local" else "origin")
  if (!is.null(opts$engine)) overrides$engine <- opts$engine
  if (!is.null(opts$data_dir)) overrides$data_dir <- opts$data_dir
  if (!is.null(opts$server_roots)) overrides$server_roots <- opts$server_roots
  if (length(opts$roots)) overrides$roots <- opts$roots
  options(batch_studio.app_dir = app_dir, batch_studio.overrides = overrides,
          batch_studio.exit_stops_server = loopback)
  if (opts$check) {
    status <- system2(file.path(R.home("bin"), "Rscript"), c(file.path(app_dir, "tools", "check_env.R")))
    quit(save = "no", status = status)
  }
  cfg <- tryCatch(bs_load_config(overrides, app_dir), error = function(e) {
    cat("ERROR: ", conditionMessage(e), "\n", sep = "", file = stderr())
    quit(save = "no", status = 2)
  })
  port <- bs_select_port(opts$host, opts$port)
  if (is.null(port)) quit(save = "no", status = 2)
  host_label <- if (opts$host %in% c("127.0.0.1", "0.0.0.0")) "localhost" else opts$host
  url <- sprintf("http://%s:%d/", host_label, port)
  cat("\nStarting ", BS_DISPLAY_NAME, " ", BS_VERSION, " (R Shiny edition, engine ", cfg$engine, ")...\n", sep = "")
  cat("User data folder: ", cfg$data_dir, "\n", sep = "")
  bs_configure(cfg$data_dir)
  cat("SAS command: ", bs_load_settings()$sasExecutable, "\n", sep = "")
  if (length(cfg$server_roots)) {
    cat("Server roots: ", paste(cfg$server_roots, collapse = ", "), "\n", sep = "")
  } else if (!loopback) {
    cat("WARNING: serving beyond this computer without --server-roots: every folder is reachable.\n")
  }
  cat("\n    ", url, "\n\n", "Press Ctrl+C to stop.\n\n", sep = "")
  shiny::runApp(app_dir, port = port, host = opts$host,
                launch.browser = if (opts$open) function(u) utils::browseURL(url) else FALSE)
})
