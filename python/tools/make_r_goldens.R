#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Record R-edition goldens for the Python edition (tests/parity/r-*.json).
#
#   python3 tools/parity_cases.py
#   Rscript tools/make_r_goldens.R --r-app ../r [--cases tests/parity/cases] [--out tests/parity]
#
# Each case script (written by tools/parity_cases.py) is replayed through the
# R edition's bs_handle_request() (engine "r"), and every reply is normalised
# with the R edition's own bs_parity_normalise() before it is written. The
# Python edition replays the same scripts in tests/parity_replay.py and must
# produce the same normalised replies. Never hand-edit the outputs.

args <- commandArgs(TRUE)
arg <- function(name, default = NULL) {
  i <- match(name, args)
  if (is.na(i) || i == length(args)) default else args[i + 1L]
}
file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
here <- dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1]))))
r_app <- normalizePath(arg("--r-app", file.path(dirname(here), "r")), mustWork = TRUE)
cases_dir <- normalizePath(arg("--cases", file.path(here, "tests", "parity", "cases")), mustWork = TRUE)
out_dir <- normalizePath(arg("--out", file.path(here, "tests", "parity")), mustWork = TRUE)

old_wd <- setwd(file.path(r_app, "tests", "testthat"))
helper <- new.env()
sys.source(file.path(r_app, "tests", "testthat", "helper-app.R"), envir = helper)
setwd(old_wd)
attach(helper, name = "bs_helper")

subst_all <- function(value, env) {
  if (is.character(value) && length(value) == 1L) {
    for (tok in names(env)) if (!is.null(env[[tok]])) value <- gsub(tok, env[[tok]], value, fixed = TRUE)
    return(value)
  }
  if (is.list(value)) {
    out <- lapply(value, subst_all, env = env)
    if (!is.null(names(value))) names(out) <- vapply(names(value), function(k) subst_all(k, env), character(1))
    return(out)
  }
  value
}

drop_keys <- function(value, keys) {
  if (!is.list(value)) return(value)
  if (!is.null(names(value))) {
    value <- value[!names(value) %in% keys]
    if (!length(value)) return(structure(list(), names = character(0)))
    out <- lapply(value, drop_keys, keys = keys)
    names(out) <- names(value)
    return(out)
  }
  lapply(value, drop_keys, keys = keys)
}

project <- function(payload, spec) {
  if (is.null(spec) || !nzchar(spec)) return(payload)
  if (identical(spec, "log-summary")) return(bs_parity_project(payload, spec))
  if (startsWith(spec, "drop:")) return(drop_keys(payload, strsplit(sub("^drop:", "", spec), ",", fixed = TRUE)[[1]]))
  payload
}

record_case <- function(path) {
  case <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  withr::local_envvar(c(TZ = case$tz, BATCH_STUDIO_SAS_CMD = NA, BATCH_STUDIO_R_CMD = NA, BATCH_STUDIO_PYTHON_CMD = NA))
  # Lower-case temp paths: SAS dataset keys are lower-cased paths and must normalise too.
  tmp <- tempfile("bs-golden-", tmpdir = Sys.getenv("BS_GOLDEN_TMP", "/tmp"))
  dir.create(tmp)
  on.exit(unlink(tmp, recursive = TRUE, force = TRUE), add = TRUE)
  case_tmp <- normalizePath(file.path(tmp, case$case), mustWork = FALSE)
  dir.create(case_tmp, recursive = TRUE)
  case_tmp <- normalizePath(case_tmp)
  root <- file.path(case_tmp, "study")
  data <- file.path(case_tmp, "data")
  env <- list("<lastRun>" = NULL, "<root>" = root, "<tmp>" = case_tmp,
              "<rscript>" = unname(Sys.which("Rscript")), "<python>" = unname(Sys.which("python3")))
  overrides <- list()
  if (!is.null(case$config)) overrides <- lapply(case$config, function(v) subst_all(v, env))
  if (!is.null(overrides$server_roots)) dir.create(overrides$server_roots, recursive = TRUE, showWarnings = FALSE)
  ctx <- do.call(bs_test_ctx, c(list(engine = "r", data_dir = data), overrides))
  nctx <- list(paths = list(c(root, "<root>"), c(normalizePath(data), "<data>"), c(case_tmp, "<tmp>"),
                            c(r_app, "<app>")))
  for (tok in c("<python>", "<rscript>")) {
    if (nzchar(env[[tok]])) nctx$paths[[length(nctx$paths) + 1L]] <- c(env[[tok]], tok)
  }
  steps <- list()
  for (step in case$steps) {
    if (!is.null(step$do)) {
      kind <- step$do
      if (kind %in% c("write", "append")) {
        p <- subst_all(step$path, env)
        dir.create(dirname(p), recursive = TRUE, showWarnings = FALSE)
        con <- file(p, open = if (kind == "append") "ab" else "wb")
        writeBin(charToRaw(enc2utf8(subst_all(step$text, env))), con)
        close(con)
      } else if (kind == "env") {
        do.call(Sys.setenv, stats::setNames(list(subst_all(step$value, env)), step$name))
      } else if (kind == "sleep") {
        Sys.sleep(step$seconds)
      } else {
        bs_parity_do(step, env, "r")
        if (kind == "biglog") Sys.setFileTime(subst_all(step$path, env), Sys.time() - 60)
      }
      steps[[length(steps) + 1L]] <- step
      next
    }
    p <- subst_all(step$path, env)
    if (length(step$query)) {
      q <- subst_all(step$query, env)
      p <- paste0(p, "?", paste0(names(q), "=", vapply(q, function(v) utils::URLencode(v, reserved = TRUE), character(1)),
                                 collapse = "&"))
    }
    body <- if (is.null(step$body)) NULL else if (is.character(step$body)) step$body else bs_to_json(subst_all(step$body, env))
    session <- if (is.null(step$user)) NULL else fake_session(step$user)
    reply <- bs_handle_request(ctx, list(id = step$name, method = step$method, path = p, body = body), session)
    step$status <- as.integer(reply$status)
    if (!is.null(reply$text)) {
      step$text <- bs_parity_norm_str(reply$text, nctx)
    } else {
      parsed <- bs_from_json(reply$json)
      if (is.list(parsed) && !is.null(parsed$runId)) env[["<lastRun>"]] <- parsed$runId
      step$json <- bs_parity_normalise(project(parsed, step$project), nctx)
    }
    steps[[length(steps) + 1L]] <- step
    cat(sprintf("  [%s] %d\n", step$name, step$status))
  }
  case$steps <- steps
  target <- file.path(out_dir, paste0(case$case, ".json"))
  bs_write_text(target, paste0(bs_to_json(case, pretty = TRUE), "\n"))
  cat("wrote ", target, "\n", sep = "")
}

for (path in sort(list.files(cases_dir, pattern = "\\.json$", full.names = TRUE), method = "radix")) {
  cat("case ", basename(path), "\n", sep = "")
  record_case(path)
}
