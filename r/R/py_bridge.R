# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - the Python engine (engine = "python").
#
# Pattern: Migrate Studio R edition, R/py_bridge.R (ms_py_load / ms_py_call).
# The Python edition's python/api.py router answers every /api route through
# reticulate, with JSON text crossing the boundary so dict and list shapes are
# untouched. What stays in R:
#   * identity (whoami) and the version reply;
#   * run launch: Python validates and builds the record
#     (api.build_run_record_json), R takes active.lock, writes the record and
#     starts `python batch_studio.py run-worker <runfile>` as a detached
#     process - runs never start inside the embedded interpreter;
#   * run list/get/cancel (files, lock, cancel file) and the scheduler loop.

bs_py_available <- function(cfg) {
  if (!requireNamespace("reticulate", quietly = TRUE)) return(FALSE)
  if (!nzchar(cfg$python)) return(FALSE)
  out <- tryCatch(processx::run(cfg$python, c("-c", "import sys; print(sys.version_info >= (3, 9))"),
                                error_on_status = FALSE, timeout = 20)$stdout,
                  error = function(e) "")
  grepl("True", out, fixed = TRUE)
}

# Resolve "auto" and load Python when the engine needs it. Fails loudly for
# engine = "python" without Python; "auto" falls back to R.
bs_engine_init <- function(ctx) {
  engine <- ctx$cfg$engine
  if (engine == "r") return(invisible(ctx))
  ok <- bs_py_available(ctx$cfg)
  if (!ok) {
    if (engine == "python") stop("engine 'python' needs reticulate and Python 3.9+ (set BATCH_STUDIO_PYTHON)")
    ctx$engine <- "r"
    return(invisible(ctx))
  }
  bs_py_load(ctx)
  ctx$engine <- "python"
  invisible(ctx)
}

bs_py_load <- function(ctx) {
  cfg <- ctx$cfg
  if (nzchar(cfg$python)) reticulate::use_python(cfg$python, required = TRUE)
  folder <- file.path(cfg$app_dir, "python")
  if (nzchar(cfg$sas_cmd)) Sys.setenv(BATCH_STUDIO_SAS_CMD = cfg$sas_cmd)
  sys <- reticulate::import("sys", convert = FALSE)
  if (!folder %in% unlist(reticulate::py_to_r(sys$path))) sys$path$insert(0L, folder)
  bs <- reticulate::import("batch_studio", convert = FALSE)
  api <- reticulate::import("api", convert = FALSE)
  bs$store$configure(bs_data_dir())
  for (root in ctx$allowed_roots) bs$allow_root(root)
  ctx$py <- list(bs = bs, api = api)
  invisible(ctx)
}

# Python read os.environ when it started; keep BATCH_STUDIO_SAS_CMD in step with R's.
bs_py_sync_env <- function(ctx) {
  environ <- reticulate::import("os", convert = FALSE)$environ
  value <- Sys.getenv("BATCH_STUDIO_SAS_CMD", "")
  if (nzchar(value)) {
    environ$`__setitem__`("BATCH_STUDIO_SAS_CMD", value)
  } else {
    environ$pop("BATCH_STUDIO_SAS_CMD", NULL)
  }
  invisible()
}

bs_py_version <- function(ctx) {
  reticulate::py_to_r(reticulate::import("platform", convert = FALSE)$python_version())
}

bs_py_ctx_json <- function() "{\"is_local\": true, \"allow_remote\": true}"

bs_py_query_json <- function(q) {
  if (!length(q)) return("{}")
  bs_to_json(lapply(q, bs_py_str))
}

bs_py_dispatch <- function(ctx, method, path, q, body, session) {
  body_text <- environment(body)$body_text
  if (is.null(body_text)) body_text <- ""
  parts <- bs_path_parts(path)
  head <- if (length(parts)) parts[1] else ""
  if (method == "POST" && head == "schedules" && length(parts) == 1L) {
    b <- body()
    if (!bs_has(b, "user")) {
      b$user <- bs_whoami(session)
      body_text <- bs_to_json(b)
    }
  }
  bs_py_sync_env(ctx)
  out <- reticulate::py_to_r(ctx$py$api$dispatch_text(method, path, bs_py_query_json(q), body_text, bs_py_ctx_json()))
  status <- as.integer(out[[1]])
  if (startsWith(out[[2]], "text/plain")) {
    return(list(status = status, text = out[[3]], contentType = out[[2]], filename = out[[4]]))
  }
  if (method == "POST" && head == "scan" && status == 200L) {
    b <- body()
    bs_allow_root(ctx, bs_norm_root(b$root))
  }
  list(status = status, json = out[[3]])
}

bs_py_reply <- function(text) {
  out <- bs_from_json(text)
  list(status = as.integer(out$status), payload = out$json)
}

# POST /api/runs under the Python engine.
bs_py_run_start <- function(ctx, body, session, source = NULL) {
  if (!bs_has(body, "user")) body$user <- bs_whoami(session)
  if (!is.null(source) && !bs_truthy(bs_get(body, "source"))) body$source <- source
  bs_py_sync_env(ctx)
  out <- bs_py_reply(reticulate::py_to_r(ctx$py$api$build_run_record_json(bs_to_json(body), bs_py_ctx_json())))
  if (out$status != 200L) return(bs_reply_json(out$status, out$payload))
  run_id <- bs_launch_record(ctx, out$payload)
  bs_reply_json(201, list(runId = run_id))
}

bs_py_schedule_get <- function(ctx, schedule_id) {
  bs_from_json(reticulate::py_to_r(ctx$py$api$schedule_get_json(schedule_id)))
}

bs_py_scheduled_start <- function(ctx, rec) {
  out <- bs_py_reply(reticulate::py_to_r(ctx$py$api$scheduled_request_json(bs_to_json(rec))))
  if (out$status != 200L) {
    if (out$status == 400L) bs_run_request_error(out$payload$error)
    bs_http_error(out$status, out$payload$error)
  }
  reply <- bs_py_run_start(ctx, out$payload, NULL)
  payload <- bs_from_json(reply$json)
  if (reply$status == 409L) bs_run_conflict(payload$activeRunId)
  if (reply$status != 201L) bs_http_error(reply$status, payload$error)
  payload$runId
}
