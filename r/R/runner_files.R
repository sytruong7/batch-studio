# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - cross-process run coordination.
#
# Runs execute in detached worker processes, so the Python
# edition's in-memory _ACTIVE map becomes files under runs/<study hash>/:
#   active.lock       {"runId", "pid", "host", "startedAt"} - one active run per study,
#                     created with exclusive create
#   <runId>.cancel    a cancel request; the worker sees it within 0.2 s
# Both engines (R and Python workers) use these files.

bs_host <- function() unname(Sys.info()[["nodename"]])

bs_lock_path <- function(root) file.path(bs_runs_dir(root), "active.lock")
bs_cancel_path <- function(root, run_id) file.path(bs_runs_dir(root), paste0(run_id, ".cancel"))
bs_run_file <- function(root, run_id) file.path(bs_runs_dir(root), paste0(run_id, ".json"))

# Append-only sidecar; the run JSON remains the compatibility contract.
bs_progress_path <- function(root, run_id) file.path(bs_runs_dir(root), paste0(run_id, ".progress.log"))

bs_progress_append <- function(w, event, row = NULL) {
  summary <- bs_run_summary(w$record$programs)
  field <- function(value) if (is.null(value) || !length(value) || is.na(value[1])) "" else as.character(value[1])
  values <- c(bs_now_iso(), event, summary$finished, summary$total,
              if (is.null(row)) "" else utils::URLencode(row$name, reserved = TRUE),
              if (is.null(row)) if (event == "run-end") w$record$status else "" else row$status,
              field(row$exitCode), field(row$issues$errors), field(row$issues$warnings))
  path <- sub("\\.json$", ".progress.log", w$runfile, perl = TRUE)
  tryCatch(cat(enc2utf8(paste0(paste(values, collapse = "|"), "\n")), file = path, append = TRUE),
           error = function(e) bs_log("[run ", w$run_id, "] could not append progress: ", conditionMessage(e)))
  invisible(NULL)
}

# Locate the sidecar without parsing the changing run record on every tick.
bs_run_progress <- function(run_id, offset = 0) {
  if (!bs_valid_run_id(run_id)) return(NULL)
  base <- file.path(bs_data_dir(), "runs")
  for (folder in bs_sort_str(list.dirs(base, recursive = FALSE, full.names = TRUE))) {
    if (!bs_is_file(file.path(folder, paste0(run_id, ".json")))) next
    path <- file.path(folder, paste0(run_id, ".progress.log"))
    result <- list(offset = if (offset <= .Machine$integer.max) as.integer(offset) else offset,
                   lines = list(), exists = bs_is_file(path))
    if (!result$exists) return(result)
    con <- file(path, "rb")
    on.exit(close(con))
    seek(con, where = offset, origin = "start")
    raw <- readBin(con, "raw", n = 1048576L)
    ends <- which(raw == as.raw(10L))
    if (!length(ends)) return(result)
    size <- tail(ends, 1L)
    text <- rawToChar(raw[seq_len(size)])
    Encoding(text) <- "UTF-8"
    result$lines <- bs_arr(sub("\r$", "", strsplit(text, "\n", fixed = TRUE)[[1]], perl = TRUE))
    result$offset <- offset + size
    if (result$offset <= .Machine$integer.max) result$offset <- as.integer(result$offset)
    return(result)
  }
  NULL
}

bs_exclusive_create <- function(path, text) {
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  con <- tryCatch(file(path, open = "wx"), warning = function(w) NULL, error = function(e) NULL)
  if (is.null(con)) return(FALSE)
  on.exit(close(con))
  writeLines(text, con, useBytes = TRUE)
  TRUE
}

bs_pid_alive <- function(pid) {
  if (!is.numeric(pid) || length(pid) != 1L || is.na(pid) || pid <= 0) return(FALSE)
  pid <- as.integer(pid)
  alive <- tryCatch(ps::ps_is_running(ps::ps_handle(pid)), error = function(e) FALSE)
  isTRUE(alive)
}

bs_lock_read <- function(root) {
  path <- bs_lock_path(root)
  if (!bs_is_file(path)) return(NULL)
  out <- tryCatch(bs_from_json(bs_read_text(path)), error = function(e) NULL)
  if (!is.list(out)) return(NULL)
  out
}

# A lock is stale when its worker is gone (same host), or - on another host -
# it is older than 24 h and its record has not changed for 1 h.
bs_lock_is_stale <- function(root, lock) {
  if (is.null(lock)) return(TRUE)
  run_id <- bs_or(lock$runId, "")
  record <- if (nzchar(run_id)) bs_read_json(bs_run_file(root, run_id), NULL) else NULL
  if (is.list(record) && !bs_or(record$status, "") %in% c("queued", "running")) return(TRUE)
  if (identical(bs_or(lock$host, ""), bs_host())) return(!bs_pid_alive(lock$pid))
  info <- file.info(bs_lock_path(root))
  rec_info <- file.info(bs_run_file(root, run_id))
  now <- as.numeric(Sys.time())
  old_lock <- !is.na(info$mtime) && now - as.numeric(info$mtime) > 24 * 3600
  quiet <- is.na(rec_info$mtime) || now - as.numeric(rec_info$mtime) > 3600
  old_lock && quiet
}

# Mark the non-terminal rows of a run whose worker died, and finish it.
bs_run_mark_dead <- function(root, run_id, reason = "worker stopped") {
  path <- bs_run_file(root, run_id)
  record <- bs_read_json(path, NULL)
  if (!is.list(record) || !bs_or(record$status, "") %in% c("queued", "running")) return(invisible(NULL))
  for (i in seq_along(record$programs)) {
    if (!record$programs[[i]]$status %in% BS_TERMINAL) {
      record$programs[[i]]$status <- "Error"
      record$programs[[i]]$skipReason <- reason
      if (!nzchar(bs_or(record$programs[[i]]$endedAt, ""))) record$programs[[i]]$endedAt <- bs_now_iso()
    }
  }
  record$status <- "finished"
  record$finishedAt <- bs_now_iso()
  record$summary <- bs_run_summary(record$programs)
  bs_write_json(path, record)
  invisible(record)
}

# Take active.lock for run_id; returns list(ok = TRUE) or list(ok = FALSE, active = <runId>).
bs_lock_acquire <- function(root, run_id, pid = Sys.getpid()) {
  text <- bs_to_json(list(runId = run_id, pid = as.integer(pid), host = bs_host(), startedAt = bs_now_iso()),
                     pretty = TRUE)
  for (attempt in 1:2) {
    if (bs_exclusive_create(bs_lock_path(root), text)) return(list(ok = TRUE))
    lock <- bs_lock_read(root)
    if (!bs_lock_is_stale(root, lock)) return(list(ok = FALSE, active = bs_or(lock$runId, "")))
    if (!is.null(lock) && nzchar(bs_or(lock$runId, ""))) bs_run_mark_dead(root, lock$runId)
    unlink(bs_lock_path(root))
  }
  lock <- bs_lock_read(root)
  list(ok = FALSE, active = bs_or(lock$runId, ""))
}

bs_lock_update <- function(root, run_id, pid) {
  lock <- bs_lock_read(root)
  if (is.null(lock) || !identical(lock$runId, run_id)) return(invisible(FALSE))
  lock$pid <- as.integer(pid)
  lock$host <- bs_host()
  bs_write_json(bs_lock_path(root), lock)
  invisible(TRUE)
}

bs_lock_release <- function(root, run_id) {
  lock <- bs_lock_read(root)
  if (!is.null(lock) && identical(lock$runId, run_id)) unlink(bs_lock_path(root))
  invisible(TRUE)
}

bs_cancel_request <- function(root, run_id) {
  path <- bs_cancel_path(root, run_id)
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  bs_write_text(path, "cancel\n")
  invisible(path)
}

bs_cancel_requested <- function(root, run_id) file.exists(bs_cancel_path(root, run_id))

# The active run id for a study (lock held by a live queued/running run), or NULL.
bs_active_run <- function(root) {
  lock <- bs_lock_read(root)
  if (is.null(lock)) return(NULL)
  run_id <- bs_or(lock$runId, "")
  if (!nzchar(run_id)) return(NULL)
  record <- bs_read_json(bs_run_file(root, run_id), NULL)
  if (!is.list(record) || !bs_or(record$status, "") %in% c("queued", "running")) return(NULL)
  if (bs_lock_is_stale(root, lock)) return(NULL)
  run_id
}
