# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Test helpers (Migrate Studio's helper-app.R pattern): source the same R/*.R
# files the app does, build temp studies, and call bs_handle_request() with a
# fake session - the whole API without a browser or a websocket.

bs_test_app_dir <- local({
  d <- normalizePath(getwd(), mustWork = TRUE)
  while (!(file.exists(file.path(d, "app.R")) && file.exists(file.path(d, "R", "sasdeps.R")))) {
    parent <- dirname(d)
    if (identical(parent, d)) stop("cannot find the Batch Studio app folder above ", getwd())
    d <- parent
  }
  d
})
for (f in sort(list.files(file.path(bs_test_app_dir, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) {
  source(f, local = environment())
}
source(file.path(bs_test_app_dir, "tests", "fixtures", "sample_study.R"), local = environment())
options(batch_studio.app_dir = bs_test_app_dir)

BS_FIXTURES <- file.path(bs_test_app_dir, "tests", "fixtures")
BS_PARITY <- file.path(bs_test_app_dir, "tests", "parity")
BS_ORDER <- c("ts.sas", "dm.sas", "ex.sas", "ae.sas", "adsl.sas", "adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas")

bs_rscript <- function() file.path(R.home("bin"), if (bs_is_windows()) "Rscript.exe" else "Rscript")

# A command path in double quotes, which every platform accepts (Windows does not treat single quotes as quotes).
bs_quote_path <- function(path) paste0("\"", path, "\"")

# The fake SAS command line for an engine, as BATCH_STUDIO_SAS_CMD.
bs_fake_sas_cmd <- function(engine = "r") {
  if (identical(engine, "python")) {
    py <- bs_find_python("")
    return(paste(bs_quote_path(py), bs_quote_path(file.path(BS_FIXTURES, "fake_sas.py"))))
  }
  paste(bs_quote_path(bs_rscript()), bs_quote_path(file.path(BS_FIXTURES, "fake_sas.R")))
}

# One spelling of a path for comparisons: the app and file.path() differ in separators on Windows.
bs_same_path <- function(path) normalizePath(path, winslash = "/", mustWork = FALSE)

bs_tmpdir <- function(env = parent.frame()) {
  path <- tempfile("bs-test-")
  dir.create(path)
  path <- normalizePath(path, mustWork = TRUE)
  withr::defer(unlink(path, recursive = TRUE, force = TRUE), envir = env)
  path
}

# A fresh context (fresh data folder, no allowed roots, R engine by default).
bs_test_ctx <- function(engine = "r", data_dir = NULL, env = parent.frame(), ...) {
  if (is.null(data_dir)) data_dir <- file.path(bs_tmpdir(env), "data")
  dir.create(data_dir, recursive = TRUE, showWarnings = FALSE)
  overrides <- utils::modifyList(list(engine = engine, data_dir = data_dir, scheduler = FALSE, server_roots = ""),
                                 list(...))
  cfg <- bs_load_config(overrides = overrides, app_dir = bs_test_app_dir)
  cfg$rscript <- bs_rscript()
  ctx <- bs_context(cfg)
  bs_engine_init(ctx)
  bs_clear_deps_cache()
  bs_log_clear_cache()
  ctx
}

fake_session <- function(user = NULL, request = list()) {
  s <- new.env()
  s$user <- user
  s$request <- request
  s$objects <- list()
  s$messages <- list()
  s$sendCustomMessage <- function(type, message) {
    s$messages[[length(s$messages) + 1L]] <- list(type = type, message = message)
  }
  s$registerDataObj <- function(name, data, filterFunc) {
    s$objects[[name]] <- list(data = data, filter = filterFunc)
    paste0("session/test/dataobj/", name)
  }
  s
}

# Call the API like the bridge does; returns list(status, body) with the JSON parsed.
bs_call <- function(ctx, method, path, body = NULL, session = NULL, query = NULL, raw = FALSE) {
  if (!is.null(query) && length(query)) {
    path <- paste0(path, "?", paste0(names(query), "=", vapply(query, function(v) utils::URLencode(as.character(v), reserved = TRUE), character(1)), collapse = "&"))
  }
  body_text <- if (is.null(body)) NULL else bs_to_json(body)
  reply <- bs_handle_request(ctx, list(id = "t", method = method, path = path, body = body_text), session)
  if (!is.null(reply$text)) return(list(status = reply$status, body = reply$text, contentType = reply$contentType))
  if (raw) return(list(status = reply$status, body = reply$json))
  list(status = reply$status, body = if (is.null(reply$json)) NULL else bs_from_json(reply$json))
}

bs_temp_study <- function(fake = "", env = parent.frame()) {
  root <- file.path(bs_tmpdir(env), "xyz101")
  xyz101_build(root, fake)
  root
}

bs_wait_run <- function(run_id, timeout = 60) {
  deadline <- Sys.time() + timeout
  repeat {
    rec <- bs_run_get(run_id)
    if (!is.null(rec) && !rec$status %in% c("queued", "running")) return(rec)
    if (Sys.time() > deadline) stop("run ", run_id, " did not finish in ", timeout, " s")
    Sys.sleep(0.1)
  }
}

bs_py_ok <- function() {
  requireNamespace("reticulate", quietly = TRUE) && bs_py_available(list(python = bs_find_python("")))
}

# ---------------------------------------------------------------------------
# Golden parity (mirror of tools/make_parity_goldens.py)
# ---------------------------------------------------------------------------

BS_TS_KEYS <- c("scannedAt", "createdAt", "startedAt", "endedAt", "finishedAt", "lastOpened",
                "modifiedAt", "programModifiedAt", "lastRunAt", "at")
BS_RUN_KEYS <- c("runId", "lastRunId", "activeRunId")
BS_OPAQUE_KEYS <- c(user = "<user>", sasCommand = "<sas>", timezone = "<tz>", console = "<console>")
BS_ISO_RE <- "\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?(?:[+-]\\d{2}:?\\d{2}|Z)?"

bs_parity_norm_str <- function(text, ctx, keep_iso = FALSE) {
  for (p in ctx$paths) text <- gsub(p[1], p[2], text, fixed = TRUE)
  text <- gsub("r-\\d{8}-\\d{6}-[0-9a-f]{4}", "<run>", text, perl = TRUE)
  text <- gsub("\\bs-[0-9a-f]{8}\\b", "<sched>", text, perl = TRUE)
  if (keep_iso) sub("(?:[+-]\\d{2}:\\d{2}|Z)$", "<off>", text, perl = TRUE) else gsub(BS_ISO_RE, "<ts>", text, perl = TRUE)
}

bs_empty_json <- function(v) is.null(v) || (is.character(v) && length(v) == 1L && !nzchar(v)) || (is.list(v) && !length(v))

bs_parity_normalise <- function(value, ctx, key = "") {
  if (key %in% names(BS_OPAQUE_KEYS) && !bs_empty_json(value)) return(BS_OPAQUE_KEYS[[key]])
  if (is.list(value)) {
    if (!is.null(names(value))) {
      out <- lapply(names(value), function(k) bs_parity_normalise(value[[k]], ctx, k))
      if (!length(out)) return(value)
      names(out) <- vapply(names(value), bs_parity_norm_str, character(1), ctx = ctx, USE.NAMES = FALSE)
      return(out)
    }
    return(lapply(value, bs_parity_normalise, ctx = ctx))
  }
  if (is.character(value) && length(value) == 1L) {
    if (!nzchar(value)) return(value)
    if (key %in% BS_TS_KEYS) return("<ts>")
    if (key %in% BS_RUN_KEYS) return("<run>")
    return(bs_parity_norm_str(value, ctx, keep_iso = key == "nextRunAt"))
  }
  value
}

bs_parity_project <- function(payload, spec) {
  if (identical(spec, "log-summary") && is.list(payload)) {
    lines <- payload$lines
    if (length(lines) > 10L) payload$lines <- c(lines[1:5], lines[(length(lines) - 4L):length(lines)])
    issues <- payload$issues
    payload$issues <- issues[seq_len(min(50L, length(issues)))]
    payload$lineNumbers <- lapply(payload$lineNumbers, function(v) v[seq_len(min(50L, length(v)))])
  }
  payload
}

bs_parity_big_log <- function(count) {
  i <- seq_len(count)
  out <- sprintf("line %d plain text", i)
  w7 <- i %% 7L == 0L
  out[w7] <- sprintf("%s data work.t%d; set work.s%d; run;", bs_ljust(as.character(i[w7]), 10L), i[w7], i[w7])
  w50 <- i %% 50L == 0L
  out[w50] <- sprintf("NOTE: The data set WORK.T%d has %d observations and 3 variables.", i[w50], i[w50])
  w900 <- i %% 900L == 0L
  out[w900] <- sprintf("NOTE: Variable V%d is uninitialized.", i[w900])
  w700 <- i %% 700L == 0L
  out[w700] <- sprintf("WARNING: Synthetic warning %d.", i[w700])
  w1 <- i %% 1000L == 1L & i > 1L
  out[w1] <- sprintf("       continuation of error %d", i[w1] - 1L)
  w1000 <- i %% 1000L == 0L
  out[w1000] <- sprintf("ERROR: Synthetic failure %d.", i[w1000])
  paste0(paste(out, collapse = "\n"), "\n")
}

bs_subst <- function(value, env) {
  if (is.character(value) && length(value) == 1L) {
    for (tok in c("<lastRun>", "<root>", "<tmp>")) {
      if (!is.null(env[[tok]])) value <- gsub(tok, env[[tok]], value, fixed = TRUE)
    }
    return(value)
  }
  if (is.list(value)) {
    out <- lapply(value, bs_subst, env = env)
    if (!is.null(names(value))) names(out) <- vapply(names(value), function(k) bs_subst(k, env), character(1))
    return(out)
  }
  value
}

# First differing JSON path between two parsed values, or NULL.
bs_json_diff <- function(a, b, path = "$") {
  if (is.list(a) != is.list(b)) return(sprintf("%s: type %s vs %s", path, class(a)[1], class(b)[1]))
  if (is.list(a)) {
    na <- names(a); nb <- names(b)
    if (is.null(na) != is.null(nb)) return(sprintf("%s: object vs array", path))
    if (!is.null(na)) {
      if (!identical(na, nb)) return(sprintf("%s: keys [%s] vs [%s]", path, paste(na, collapse = ","), paste(nb, collapse = ",")))
      for (k in na) { d <- bs_json_diff(a[[k]], b[[k]], paste0(path, ".", k)); if (!is.null(d)) return(d) }
      return(NULL)
    }
    if (length(a) != length(b)) return(sprintf("%s: length %d vs %d", path, length(a), length(b)))
    for (i in seq_along(a)) { d <- bs_json_diff(a[[i]], b[[i]], sprintf("%s[%d]", path, i - 1L)); if (!is.null(d)) return(d) }
    return(NULL)
  }
  if (!identical(a, b)) {
    return(sprintf("%s: %s vs %s", path, paste(deparse(a), collapse = ""), paste(deparse(b), collapse = "")))
  }
  NULL
}

bs_parity_do <- function(step, env, engine) {
  kind <- step$do
  if (kind == "write") {
    path <- bs_subst(step$path, env)
    dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
    bs_write_text(path, step$text)
  } else if (kind == "mkdir") {
    dir.create(bs_subst(step$path, env), recursive = TRUE, showWarnings = FALSE)
  } else if (kind == "touch") {
    Sys.setFileTime(bs_subst(step$path, env), file.info(bs_subst(step$ref, env))$mtime + step$seconds)
  } else if (kind == "biglog") {
    bs_write_text(bs_subst(step$path, env), bs_parity_big_log(step$lines))
  } else if (kind == "fake_sas") {
    Sys.setenv(BATCH_STUDIO_SAS_CMD = bs_fake_sas_cmd(engine))
  } else if (kind == "wait_run") {
    bs_wait_run(env[["<lastRun>"]], timeout = 120)
  } else {
    stop("unknown step ", kind)
  }
}

# Brief 17 deliberately instruments R exports. Keep the Python goldens intact
# and compare the original headers, working folders, program commands and order.
# test-runner exercises the new event records and command exit-code handling.
bs_parity_export_contract <- function(text) {
  lines <- strsplit(text, "\n", fixed = TRUE)[[1]]
  keep <- grepl("^(?:#!|set -u$|@echo off$|# Batch Studio|rem Batch Studio|# Generated|rem Generated|cd )", lines, perl = TRUE) |
          grepl(" -sysin ", lines, fixed = TRUE)
  lines <- lines[keep]
  lines <- sub(" \\|\\| echo .*$", "", lines, perl = TRUE)
  paste(lines, collapse = "\n")
}

# Replay a golden case; returns a character vector of mismatches (empty = parity).
bs_parity_replay <- function(case, engine = "r", tmp = NULL) {
  golden <- jsonlite::fromJSON(file.path(BS_PARITY, paste0(case, ".json")), simplifyVector = FALSE)
  withr::local_envvar(c(TZ = golden$tz, BATCH_STUDIO_SAS_CMD = NA))
  case_tmp <- file.path(tmp, case)
  dir.create(case_tmp, recursive = TRUE)
  case_tmp <- normalizePath(case_tmp, mustWork = TRUE)
  root <- file.path(case_tmp, "study")
  data <- file.path(case_tmp, "data")
  ctx <- bs_test_ctx(engine = engine, data_dir = data)
  env <- list("<root>" = root, "<tmp>" = case_tmp)
  nctx <- list(paths = list(c(root, "<root>"), c(normalizePath(data), "<data>"), c(case_tmp, "<tmp>"),
                            c(bs_test_app_dir, "<app>")))
  problems <- character(0)
  for (step in golden$steps) {
    if (!is.null(step$do)) { bs_parity_do(step, env, engine); next }
    query <- step$query
    path <- bs_subst(step$path, env)
    if (length(query)) {
      q <- bs_subst(query, env)
      path <- paste0(path, "?", paste0(names(q), "=", vapply(q, function(v) utils::URLencode(v, reserved = TRUE), character(1)), collapse = "&"))
    }
    body <- if (is.null(step$body)) NULL else bs_to_json(bs_subst(step$body, env))
    reply <- bs_handle_request(ctx, list(id = step$name, method = step$method, path = path, body = body), NULL)
    if (!identical(as.integer(reply$status), as.integer(step$status))) {
      problems <- c(problems, sprintf("[%s] status %s vs golden %s: %s", step$name, reply$status, step$status,
                                      substr(bs_or(reply$json, bs_or(reply$text, "")), 1, 300)))
      next
    }
    if (!is.null(step$text)) {
      got <- bs_parity_norm_str(bs_or(reply$text, ""), nctx)
      expected <- step$text
      if (step$path == "/api/export/script") {
        got <- bs_parity_export_contract(got)
        expected <- bs_parity_export_contract(expected)
      }
      if (!identical(got, expected)) problems <- c(problems, sprintf("[%s] text differs:\n%s\n--- golden ---\n%s", step$name, got, expected))
      next
    }
    parsed <- bs_from_json(reply$json)
    # The R settings API adds interpreter fields; compare the original SAS
    # contract with unchanged Python goldens. test-store covers the new keys.
    if (engine == "r" && step$path == "/api/config/settings") {
      parsed[c("rExecutable", "rOptions", "rTrace", "pythonExecutable", "pythonOptions", "pythonTrace", "rInfo", "pyInfo")] <- NULL
    }
    if (is.list(parsed) && !is.null(parsed$runId)) env[["<lastRun>"]] <- parsed$runId
    got <- bs_parity_normalise(bs_parity_project(parsed, bs_or(step$project, "")), nctx)
    d <- bs_json_diff(got, step$json)
    if (!is.null(d)) problems <- c(problems, sprintf("[%s] %s", step$name, d))
  }
  problems
}
