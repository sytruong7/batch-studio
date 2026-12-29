# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - the R engine's study state and handlers.
# Port of the module helpers in batch_studio.py (norm_root, allow_root,
# path_allowed, scan, study, make_plan, program_view, plan_payload,
# program_io, start_run, scheduled_start, whoami, browse). The routes that call
# them are in R/api_dispatch.R, as in python/api.py.

# ---------------------------------------------------------------------------
# Study state
# ---------------------------------------------------------------------------

bs_norm_root <- function(root) {
  bs_normpath(bs_abspath(bs_expanduser(bs_strip(bs_py_str(bs_or(root, ""))))))
}

bs_allow_root <- function(ctx, root) {
  root <- bs_norm_root(root)
  key <- bs_normcase(root)
  if (!key %in% ctx$allowed_roots) ctx$allowed_roots <- c(ctx$allowed_roots, key)
  root
}

bs_within <- function(target, base) {
  sep <- bs_sep()
  target == base || startsWith(target, paste0(sub(paste0("[", if (sep == "\\") "\\\\" else "/", "]+$"), "", base), sep))
}

bs_path_allowed <- function(ctx, path) {
  target <- bs_normcase(bs_realpath(bs_abspath(bs_py_str(bs_or(path, "")))))
  for (root in ctx$allowed_roots) {
    if (bs_within(target, bs_normcase(bs_realpath(root)))) return(TRUE)
  }
  FALSE
}

# Shared-server allowlist: with server roots configured,
# every folder the app opens, browses, scans or runs must be inside one.
bs_server_roots_active <- function(ctx) length(ctx$cfg$server_roots) > 0L

bs_in_server_roots <- function(ctx, path) {
  if (!bs_server_roots_active(ctx)) return(TRUE)
  target <- bs_normcase(bs_realpath(bs_norm_root(path)))
  for (root in ctx$cfg$server_roots) {
    if (bs_within(target, bs_normcase(bs_realpath(root)))) return(TRUE)
  }
  FALSE
}

bs_require_server_root <- function(ctx, path) {
  if (!bs_in_server_roots(ctx, path)) {
    bs_http_error(403, paste0("path outside the server roots. Allowed: ", paste(ctx$cfg$server_roots, collapse = ", ")))
  }
  invisible(TRUE)
}

bs_settings <- function() bs_load_settings()

bs_scan <- function(ctx, root, use_logs = TRUE, name = "", progress = NULL, listing = NULL, log_progress = NULL) {
  root <- bs_allow_root(ctx, root)
  if (!dir.exists(root)) bs_not_found(paste0("study folder not found: ", root))
  setup <- bs_or(bs_settings()$setupNames, BS_DEFAULT_SETUP_NAMES)
  language <- bs_study_language(root)
  programs <- bs_scan_study(root, use_logs = use_logs, setup_names = setup, language = language, progress = progress, listing = listing, log_progress = log_progress)
  state <- list(programs = programs, scannedAt = bs_now_iso(), language = language)
  assign(root, state, envir = ctx$studies)
  bs_remember_study(root, name)
  state
}

bs_study <- function(ctx, root) {
  root <- bs_norm_root(root)
  if (exists(root, envir = ctx$studies, inherits = FALSE)) {
    state <- get(root, envir = ctx$studies)
    if (identical(state$language, bs_study_language(root))) return(state)
  }
  bs_scan(ctx, root)
}

bs_default_domain_order_file <- function(ctx) file.path(ctx$cfg$app_dir, "config", "domain_order.json")

bs_domain_order <- function(ctx, root) bs_load_domain_order(root, bs_default_domain_order_file(ctx))

bs_make_plan <- function(ctx, root, programs, selected = NULL, mode = "dependency", manual = NULL) {
  cfg <- bs_settings()
  cmap <- cfg$classMap
  bs_plan_run(programs, selected = selected, mode = mode, manual_order = manual,
              domain_order = bs_domain_order(ctx, root),
              overrides = bs_load_study_map(root, "classes.json"),
              class_map = if (bs_truthy(cmap)) cmap else NULL)
}

bs_evidence_rows <- function(bucket) {
  if (!length(bucket)) return(list())
  labels <- vapply(bucket, function(ev) ev$label, character(1))
  unname(lapply(bucket[order(labels, method = "radix")], function(ev) {
    list(label = ev$label, key = ev$key, source = bs_ev_source(ev), line = ev$line)
  }))
}

bs_program_view <- function(ctx, root, prog, plan, order_cfg, language = bs_study_language(root), log_size = NULL, log_mtime = NULL, program_mtime = NULL, change = "") {
  log_info <- list(path = prog$log_path, state = prog$log_state, modifiedAt = "")
  if (nzchar(prog$log_path)) {
    mt <- if (is.null(log_mtime)) file.info(prog$log_path, extra_cols = FALSE)$mtime else .POSIXct(log_mtime)
    if (!is.na(mt)) log_info$modifiedAt <- bs_strftime_local(mt)
    summary <- if (language == "sas") bs_log_summarize(prog$log_path, log_size, log_mtime) else bs_code_log_summary(prog$log_path, language, log_size, log_mtime)
    if (!is.null(summary)) {
      log_info$counts <- list(errors = summary$actionable$errors, warnings = summary$actionable$warnings,
                              notable = summary$counts$notable)
      log_info$realTime <- summary$realTime
    }
  }
  mt <- if (is.null(program_mtime)) file.info(prog$path, extra_cols = FALSE)$mtime else .POSIXct(program_mtime)
  cls <- bs_or(plan$classes[[prog$name]], "other")
  short <- sub("^.*/", "", prog$name)
  list(
    name = prog$name, path = prog$path, change = change, modifiedAt = if (!is.na(mt)) bs_strftime_local(mt) else "",
    folder = gsub("\\", "/", bs_relpath(bs_path_parent(prog$path), root), fixed = TRUE),
    class = cls, classSource = bs_or(plan$class_sources[[prog$name]], "default"),
    domainGroup = bs_or(plan$groups[[prog$name]], ""),
    domainRank = bs_arr(bs_domain_rank(short, cls, order_cfg)),
    wave = bs_or(plan$wave_of[[prog$name]], 0L),
    reads = bs_evidence_rows(prog$reads), writes = bs_evidence_rows(prog$writes),
    log = log_info, warnings = bs_arr(prog$warnings), outputs = prog$ods_outputs
  )
}

bs_scan_payload <- function(ctx, root, use_logs, name = "", progress = NULL) {
  root <- bs_allow_root(ctx, root)
  if (!dir.exists(root)) bs_not_found(paste0("study folder not found: ", root))
  started <- proc.time()[["elapsed"]]
  listing <- bs_list_study(root, bs_study_language(root))
  listed <- proc.time()[["elapsed"]]
  path_count <- 0L
  logs_done <- NULL
  logs_total <- NULL
  reading_progress <- if (is.null(progress)) NULL else function(done, total) {
    path_count <<- total
    progress(done, 2L * total, logs_done, logs_total)
  }
  log_progress <- if (is.null(progress)) NULL else function(done, total) {
    first <- is.null(logs_total)
    logs_done <<- done
    logs_total <<- total
    if (first) progress(0L, 2L * length(listing$path), done, total)
  }
  state <- bs_scan(ctx, root, use_logs, name, progress = reading_progress, listing = listing, log_progress = log_progress)
  parsed <- proc.time()[["elapsed"]]
  plan <- bs_make_plan(ctx, root, state$programs)
  order_cfg <- bs_domain_order(ctx, root)
  planned <- proc.time()[["elapsed"]]
  warnings <- Reduce(c, lapply(state$programs, function(p) p$warnings), init = character(0))
  warnings <- bs_sort_str(unique(warnings))
  log_rows <- match(vapply(state$programs, function(p) p$log_path, character(1)), listing$log)
  changes <- bs_change_states(root, state$programs)
  programs <- lapply(seq_along(state$programs), function(j) {
    row <- log_rows[j]
    view <- bs_program_view(ctx, root, state$programs[[j]], plan, order_cfg, language = state$language,
      log_size = listing$log_size[row], log_mtime = listing$log_mtime[row],
      program_mtime = listing$mtime[match(state$programs[[j]]$path, listing$path)],
      change = changes[[state$programs[[j]]$name]])
    if (!is.null(progress)) progress(path_count + ceiling(j * path_count / length(state$programs)), 2L * path_count, logs_total, logs_total)
    view
  })
  if (!length(state$programs) && !is.null(progress)) progress(2L * path_count, 2L * path_count, logs_total, logs_total)
  viewed <- proc.time()[["elapsed"]]
  logs <- sum(vapply(state$programs, function(p) nzchar(p$log_path), logical(1)))
  bs_log(sprintf("scan timing: list %.3fs, parse %.3fs (%d programs, %d logs), views %.3fs, plan %.3fs",
                 listed - started, parsed - listed, length(state$programs), logs, viewed - planned, planned - parsed), ctx = ctx)
  payload <- list(root = root, name = bs_study_name(root), scannedAt = state$scannedAt,
       programs = programs,
       warnings = bs_arr(warnings[seq_len(min(200L, length(warnings)))]),
       domainOrderSource = order_cfg$source)
  if (state$language != "sas") payload$language <- state$language
  payload
}

bs_plan_payload <- function(ctx, root, body) {
  state <- bs_study(ctx, root)
  programs <- state$programs
  selected <- bs_get(body, "selected")
  if (!is.null(selected)) selected <- vapply(selected, bs_py_str, character(1))
  mode <- bs_or(bs_get(body, "orderMode"), "dependency")
  manual <- bs_get(body, "manualOrder")
  if (!is.null(manual)) manual <- vapply(manual, bs_py_str, character(1))
  plan <- bs_make_plan(ctx, root, programs, selected = selected, mode = mode, manual = manual)
  payload <- bs_plan_as_list(plan)
  full <- if (bs_truthy(selected)) bs_make_plan(ctx, root, programs) else plan
  stale <- bs_stale_programs(full, programs)
  payload$stale <- bs_arr(stale[stale %in% plan$order])
  payload$scannedAt <- state$scannedAt
  payload
}

bs_program_io <- function(ctx, root, path) {
  state <- bs_study(ctx, root)
  key <- bs_normcase(path)
  prog <- NULL
  for (p in state$programs) if (bs_normcase(p$path) == key) { prog <- p; break }
  if (!bs_is_file(path)) {
    if (dir.exists(path)) bs_value_error(paste0("[Errno 21] Is a directory: '", path, "'"))
    bs_not_found(paste0("[Errno 2] No such file or directory: '", path, "'"))
  }
  text <- bs_read_text(path, universal_newlines = TRUE)
  if (is.null(prog)) return(list(path = path, name = bs_path_name(path), text = text, io = list()))
  plan <- bs_make_plan(ctx, root, state$programs)
  producers <- list()
  readers <- list()
  for (p in state$programs) {
    for (k in names(p$writes)) producers[[k]] <- c(producers[[k]], p$name)
    for (k in names(p$reads)) readers[[k]] <- c(readers[[k]], p$name)
  }
  io <- prog$io
  kind_rank <- match(io$kind, sort(unique(io$kind), method = "radix"))
  o <- order(io$line, kind_rank, method = "radix")
  entries <- lapply(o, function(i) {
    entry <- list(line = io$line[i], kind = io$kind[i], label = io$label[i], key = io$key[i])
    if (io$kind[i] == "write") {
      r <- readers[[io$key[i]]]
      entry$consumers <- bs_arr(plan$order[plan$order %in% r & plan$order != prog$name])
    } else {
      p <- producers[[io$key[i]]]
      entry$producers <- bs_arr(plan$order[plan$order %in% p & plan$order != prog$name])
    }
    entry
  })
  list(path = path, name = prog$name, text = text, io = entries,
       class = plan$classes[[prog$name]], wave = plan$wave_of[[prog$name]],
       logState = prog$log_state, logPath = prog$log_path,
       downstream = bs_arr(bs_downstream(plan, prog$name)),
       upstream = bs_arr(bs_upstream(plan, prog$name)))
}

bs_os_user <- function() {
  user <- Sys.getenv("USER", "")
  if (!nzchar(user)) user <- Sys.getenv("USERNAME", "")
  if (!nzchar(user)) user <- tryCatch(unname(Sys.info()[["user"]]), error = function(e) "")
  if (!nzchar(user) || identical(user, "unknown")) user <- "user"
  user
}

# Prefer session$user, then the configured proxy header, then the OS account.
bs_whoami <- function(session = NULL) {
  su <- if (!is.null(session)) tryCatch(session$user, error = function(e) NULL) else NULL
  if (!is.null(su) && length(su) == 1L && nzchar(su)) {
    return(list(id = su, name = su, source = "session", host = bs_host()))
  }
  if (!is.null(session)) {
    header <- trimws(bs_opt("user_header", ""))
    if (length(header) == 1L && !is.na(header) && nzchar(header)) {
      key <- paste0("HTTP_", toupper(gsub("-", "_", header, fixed = TRUE)))
      value <- tryCatch(session$request[[key]], error = function(e) NULL)
      if (is.character(value) && length(value) == 1L && !is.na(value)) {
        value <- trimws(value)
        if (nzchar(value)) return(list(id = value, name = value, source = "session", host = bs_host()))
      }
    }
  }
  user <- bs_os_user()
  list(id = user, name = user, source = "os", host = bs_host())
}

bs_browse <- function(ctx, path) {
  if (!nzchar(bs_or(path, ""))) {
    path <- if (bs_server_roots_active(ctx)) ctx$cfg$server_roots[1] else path.expand("~")
  }
  path <- bs_norm_root(path)
  if (!dir.exists(path)) bs_not_found(path)
  bs_require_server_root(ctx, path)
  entries <- list.files(path, all.files = TRUE, no.. = TRUE, include.dirs = TRUE)
  full <- file.path(path, entries)
  isdir <- dir.exists(full)
  dirs <- entries[isdir & !startsWith(entries, ".")]
  dirs <- dirs[bs_order_lower(dirs)]
  suffixes <- tolower(bs_path_suffix(entries[!isdir]))
  programs <- suffixes %in% c(".sas", ".r", ".py") & bs_is_file(full[!isdir])
  has_sas <- any(programs & suffixes == ".sas")
  parent <- bs_path_parent(path)
  parent <- if (identical(parent, path)) "" else parent
  if (nzchar(parent) && bs_server_roots_active(ctx)) {
    at_top <- any(vapply(ctx$cfg$server_roots, function(r) bs_normcase(bs_norm_root(r)) == bs_normcase(path), logical(1)))
    if (at_top || !bs_in_server_roots(ctx, parent)) parent <- ""
  }
  list(path = path, parent = parent, dirs = bs_arr(dirs[seq_len(min(500L, length(dirs)))]),
       hasSas = has_sas, hasPrograms = any(programs))
}

# ---------------------------------------------------------------------------
# Scheduled start (batch_studio.scheduled_start), shared by both engines
# ---------------------------------------------------------------------------

# The POST /api/runs body a schedule fires with (replanned at run time).
bs_scheduled_body <- function(ctx, rec) {
  root <- bs_norm_root(rec$studyRoot)
  bs_allow_root(ctx, root)
  state <- bs_scan(ctx, root)
  names_v <- bs_sched_resolve_selection(rec, state$programs, function(progs) bs_make_plan(ctx, root, progs))
  if (!length(names_v)) bs_run_request_error("schedule selected no programs")
  list(root = root, programs = bs_arr(names_v), orderMode = "dependency",
       options = bs_or(rec$options, bs_obj()), user = bs_or(rec$user, bs_obj()))
}

bs_scheduled_start <- function(ctx, rec) {
  if (identical(ctx$engine, "python")) return(bs_py_scheduled_start(ctx, rec))
  bs_start_run(ctx, bs_scheduled_body(ctx, rec), source = paste0("schedule:", rec$id))
}
