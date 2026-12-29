# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - the /api dispatcher.
#
# bs_handle_request(ctx, req, session) is what app.R calls for every message
# the bridge (www/js/bs-shiny-bridge.js) sends; tests call it directly
# (Migrate Studio's ms_handle_request pattern). bs_dispatch() holds the routes
# of python/api.py and its error mapping:
#   HTTP error      its status   {ok: false, error, ...extra}
#   run conflict    409          {ok: false, error, activeRunId}
#   value error     400
#   not found       404          "not found: ..."
#   permission      403
#   any other error 500          (bs_handle_request)
# Engine "r" answers natively (R/api_native.R); engine "python" hands the
# route to python/api.py through reticulate (R/py_bridge.R), except the parts
# that must live in R: identity, run launch/cancel/lock, and the scheduler.

BS_LARGE_REPLY_BYTES <- 1e6

bs_reply_json <- function(status, payload) list(status = as.integer(status), json = bs_to_json(payload))

bs_access_denied_payload <- function(who) {
  error <- sprintf("%s is not allowed to use Batch Studio on this server.", who)
  list(ok = FALSE, error = error, accessDenied = TRUE, title = "Access denied",
       message = paste(error, "Ask an administrator to add you."))
}

bs_access_denied_reply <- function(id, who) {
  reply <- bs_reply_json(403, bs_access_denied_payload(who))
  reply$id <- id
  reply
}

bs_url_unquote <- function(x) {
  out <- vapply(x, function(s) {
    if (!grepl("%", s, fixed = TRUE)) return(s)
    utils::URLdecode(s)
  }, character(1), USE.NAMES = FALSE)
  Encoding(out) <- "UTF-8"
  out
}

# urllib.parse.parse_qs(...) with the last value winning, blanks dropped.
bs_parse_query <- function(qs) {
  out <- list()
  if (is.null(qs) || !nzchar(qs)) return(out)
  for (pair in strsplit(qs, "&", fixed = TRUE)[[1]]) {
    if (!grepl("=", pair, fixed = TRUE)) next
    eq <- regexpr("=", pair, fixed = TRUE)
    key <- bs_url_unquote(gsub("+", " ", substring(pair, 1L, eq - 1L), fixed = TRUE))
    value <- bs_url_unquote(gsub("+", " ", substring(pair, eq + 1L), fixed = TRUE))
    if (!nzchar(value)) next
    out[[key]] <- value
  }
  out
}

bs_body_reader <- function(body_text) {
  force(body_text)
  function() {
    if (is.null(body_text) || !nzchar(body_text)) return(list())
    data <- tryCatch(bs_from_json(body_text), error = function(e) e)
    if (inherits(data, "error")) bs_http_error(400, paste0("Invalid JSON: ", conditionMessage(data)))
    if (!bs_is_obj(data)) bs_http_error(400, "JSON body must be an object")
    if (!length(data)) return(list())
    data
  }
}

bs_require_path <- function(ctx, path) {
  if (!nzchar(path) || !bs_path_allowed(ctx, path)) bs_http_error(403, "path outside study root")
  bs_require_server_root(ctx, path)
  bs_abspath(path)
}

bs_require_file_type <- function(path, extensions, kind) {
  real <- bs_realpath(path)
  names <- sub("^\\.+", "", basename(c(path, real)))
  if (!all(tolower(tools::file_ext(names)) %in% extensions)) {
    bs_http_error(403, paste("not a", kind, "file"))
  }
  real
}

bs_require_root <- function(ctx, root) {
  if (!bs_truthy(root)) bs_http_error(400, "root is required")
  root <- bs_norm_root(root)
  if (!bs_normcase(root) %in% ctx$allowed_roots) bs_http_error(403, "study root not scanned; POST /api/scan first")
  bs_require_server_root(ctx, root)
  root
}

bs_is_admin <- function(ctx, session) {
  admins <- ctx$cfg$admins
  if (!length(admins)) return(TRUE)
  bs_whoami(session)$id %in% admins
}

# The bundled sample study (<app>/sample): the first-run default when it may be opened.
bs_sample_root <- function(ctx) {
  path <- file.path(ctx$cfg$app_dir, "sample")
  if (!dir.exists(path) || !bs_in_server_roots(ctx, path)) return("")
  bs_norm_root(path)
}

bs_version_payload <- function(ctx) {
  py <- if (identical(ctx$engine, "python") && !is.null(ctx$py)) bs_py_version(ctx) else ""
  list(name = BS_APP_NAME, version = BS_VERSION, displayVersion = BS_DISPLAY_VERSION, buildDate = BS_BUILD_DATE,
       python = if (nzchar(py)) py else paste0("not used (R ", as.character(getRversion()), ")"),
       dataDir = bs_data_dir(), edition = BS_EDITION, engine = ctx$engine,
       r = as.character(getRversion()), os = bs_default_os(), sampleRoot = bs_sample_root(ctx))
}

# Shared command construction for downloaded and study-folder run scripts.
bs_run_script_export <- function(ctx, root, b, target_os, session = NULL) {
  cfg <- bs_settings()
  opts <- bs_get(b, "options")
  sas_options <- if (bs_has(opts, "sasOptions")) bs_py_str(opts$sasOptions) else bs_or(cfg$sasOptions, "")
  language <- bs_study_language(root)
  command <- bs_split_command(cfg$sasExecutable)
  if (language != "sas") {
    executable <- cfg[[paste0(language, "Executable")]]
    command <- if (is.character(executable) && length(executable) == 1L && file.exists(executable)) executable else bs_split_command(executable)
    key <- paste0(language, "Options")
    sas_options <- bs_py_str(bs_or(bs_get(opts, key), bs_or(cfg[[key]], "")))
  }
  programs <- bs_study(ctx, root)$programs
  order <- as.character(unlist(bs_or(bs_get(b, "order"), list())))
  list(text = bs_export_script(root, programs, order, target_os, command, sas_options, language),
       name = if (identical(target_os, "windows")) "batchsubmit.bat" else "batchsubmit.sh",
       os = target_os, programs = order)
}

# One API call -> list(status, json) | list(status, text, contentType, filename)
bs_dispatch <- function(ctx, method, path, query = list(), body_text = "", session = NULL) {
  tryCatch(
    bs_route(ctx, method, path, query, bs_body_reader(body_text), session),
    bs_http_error = function(e) bs_reply_json(e$status, c(list(ok = FALSE, error = conditionMessage(e)), e$extra)),
    bs_run_conflict = function(e) bs_reply_json(409, list(ok = FALSE, error = conditionMessage(e), activeRunId = e$active_id)),
    bs_value_error = function(e) bs_reply_json(400, list(ok = FALSE, error = conditionMessage(e))),
    bs_not_found = function(e) bs_reply_json(404, list(ok = FALSE, error = paste0("not found: ", conditionMessage(e)))),
    bs_permission = function(e) bs_reply_json(403, list(ok = FALSE, error = conditionMessage(e)))
  )
}

bs_path_parts <- function(path) {
  trimmed <- gsub("^/+|/+$", "", path)
  parts <- strsplit(trimmed, "/", fixed = TRUE)[[1]]
  if (endsWith(trimmed, "/")) parts <- c(parts, "")
  bs_url_unquote(parts)[-1]
}

bs_route <- function(ctx, method, path, q, body, session) {
  parts <- bs_path_parts(path)
  head <- if (length(parts)) parts[1] else ""
  key <- paste(method, head)
  python <- identical(ctx$engine, "python")

  # Transport-level routes: always answered in R --------------------------
  if (key == "GET whoami") {
    who <- bs_whoami(session)
    who$isAdmin <- bs_is_admin(ctx, session)
    return(bs_reply_json(200, who))
  }
  if (key == "GET version") return(bs_reply_json(200, bs_version_payload(ctx)))
  if (key == "GET program-info") {
    root <- bs_require_root(ctx, q$root)
    programs <- lapply(bs_study(ctx, root)$programs, function(p) {
      info <- file.info(p$path)
      size <- info$size[1]
      if (!is.na(size) && size <= .Machine$integer.max) size <- as.integer(size)
      list(name = p$name, path = p$path, size = if (is.na(size)) NULL else size,
           modifiedAt = if (is.na(info$mtime[1])) "" else bs_strftime_local(info$mtime[1]))
    })
    return(bs_reply_json(200, list(programs = programs)))
  }
  if (key == "GET release-notes") {
    file <- file.path(ctx$cfg$app_dir, "CHANGELOG.md")
    if (!bs_is_file(file)) return(bs_reply_json(404, list(error = "CHANGELOG.md not found")))
    return(list(status = 200L, text = bs_read_text(file), contentType = "text/markdown; charset=utf-8"))
  }

  # Server-root and admin checks for both engines -------------------------
  if (key == "GET browse" && bs_server_roots_active(ctx)) {
    if (!nzchar(bs_or(q$path, ""))) q$path <- ctx$cfg$server_roots[1]
    if (dir.exists(bs_norm_root(q$path))) bs_require_server_root(ctx, q$path)
  }
  if (key %in% c("GET program", "GET log") && bs_server_roots_active(ctx) && nzchar(bs_or(q$path, ""))) {
    bs_require_server_root(ctx, q$path)
  }
  if (key == "POST scan") {
    b <- body()
    requested <- bs_strip(bs_py_str(bs_or(bs_get(b, "root"), "")))
    if (!nzchar(requested)) bs_http_error(400, "root is required")
    scan_root <- bs_expanduser(requested)
    if (!bs_isabs(scan_root)) bs_http_error(400, "Give the full path of the study folder")
    if (bs_server_roots_active(ctx)) bs_require_server_root(ctx, scan_root)
  }
  if (head == "config" && length(parts) > 1L && parts[2] %in% c("settings", "language") && method == "POST" &&
      !bs_is_admin(ctx, session)) {
    bs_http_error(403, "only an administrator can change Settings on this server")
  }

  if (head == "runs") return(bs_route_runs(ctx, method, parts, q, body, session))
  if (head == "schedules" && length(parts) >= 2L && method == "POST" && identical(parts[3], "run-now")) {
    rec <- if (python) bs_py_schedule_get(ctx, parts[2]) else bs_sched_get(parts[2])
    if (is.null(rec)) bs_http_error(404, "schedule not found")
    return(bs_reply_json(201, list(runId = bs_scheduled_start(ctx, rec))))
  }
  if (head == "schedules" && length(parts) >= 2L && method == "GET" && identical(parts[3], "os-command") &&
      identical(q$os, "connect")) {
    rec <- if (python) bs_py_schedule_get(ctx, parts[2]) else bs_sched_get(parts[2])
    if (is.null(rec)) bs_http_error(404, "schedule not found")
    return(bs_reply_json(200, bs_sched_os_command(rec, "connect", NULL, ctx$cfg)))
  }

  if (head == "run-script" || (key == "POST export" && identical(parts[2], "script"))) {
    return(bs_route_native(ctx, method, path, parts, head, q, body, session))
  }
  if (python) {
    out <- bs_py_dispatch(ctx, method, path, q, body, session)
    if (head == "schedules" && method %in% c("POST", "DELETE") && out$status < 300L) bs_scheduler_poke(ctx)
    return(out)
  }
  bs_route_native(ctx, method, path, parts, head, q, body, session)
}

bs_scan_progress_sender <- function(session) {
  if (is.null(session) || !is.function(session$sendCustomMessage)) return(NULL)
  previous <- NULL
  function(d, t, logs_done = NULL, logs_total = NULL) {
    percent <- if (t > 0) floor(d * 1000 / t) else 1000
    if (!is.null(logs_total)) percent <- c(percent, if (logs_total > 0) floor(logs_done * 1000 / logs_total) else 1000)
    if (identical(percent, previous) && d != t) return(invisible(NULL))
    previous <<- percent
    message <- list(done = as.integer(d), total = as.integer(t))
    if (!is.null(logs_total)) {
      message$logsDone <- as.integer(logs_done)
      message$logsTotal <- as.integer(logs_total)
    }
    session$sendCustomMessage("bs-scan-progress", message)
    invisible(NULL)
  }
}

bs_route_native <- function(ctx, method, path, parts, head, q, body, session) {
  key <- paste(method, head)
  if (key == "GET studies") return(bs_reply_json(200, bs_recent_studies()))
  if (key == "DELETE studies") {
    if (!nzchar(bs_or(q$root, ""))) bs_http_error(400, "root is required")
    return(bs_reply_json(200, bs_forget_study(q$root)))
  }
  if (key == "GET browse") return(bs_reply_json(200, bs_browse(ctx, bs_or(q$path, ""))))
  if (key == "POST scan") {
    b <- body()
    root <- bs_norm_root(bs_or(bs_get(b, "root"), ""))
    if (!bs_truthy(bs_get(b, "root"))) bs_http_error(400, "root is required")
    name <- bs_get(b, "name")
    if (bs_has(b, "name") && (!is.character(name) || length(name) != 1L || is.na(name))) {
      bs_http_error(400, "name must be text")
    }
    use_logs <- if (bs_has(b, "useLogs")) bs_truthy(b$useLogs) else TRUE
    return(bs_reply_json(200, bs_scan_payload(ctx, root, use_logs, name, progress = bs_scan_progress_sender(session))))
  }
  if (key == "POST plan") {
    b <- body()
    return(bs_reply_json(200, bs_plan_payload(ctx, bs_require_root(ctx, bs_get(b, "root")), b)))
  }
  if (key == "GET program") {
    target <- bs_require_path(ctx, bs_or(q$path, ""))
    bs_require_file_type(target, c("sas", "r", "py"), "program")
    root <- ""
    for (r in ctx$allowed_roots) {
      if (bs_path_allowed(ctx, target) && startsWith(bs_normcase(target), r)) { root <- r; break }
    }
    return(bs_reply_json(200, bs_program_io(ctx, bs_norm_root(bs_or(q$root, root)), target)))
  }
  if (key == "GET log") {
    target <- bs_require_path(ctx, bs_or(q$path, ""))
    real <- bs_normcase(bs_require_file_type(target, "log", "log"))
    roots <- ctx$allowed_roots[vapply(ctx$allowed_roots, function(r) bs_within(real, bs_normcase(bs_realpath(r))), logical(1))]
    root <- roots[order(nchar(roots), decreasing = TRUE, method = "radix")][1]
    language <- if (length(root) && !is.na(root)) bs_study_language(root) else "sas"
    return(bs_reply_json(200, bs_log_load(target, bs_py_int(bs_or(q$tail, 0L)), language)))
  }
  if (key == "POST export" && identical(parts[2], "script")) {
    b <- body()
    root <- bs_require_root(ctx, bs_get(b, "root"))
    target_os <- bs_or(bs_get(b, "os"), bs_default_os())
    script <- bs_run_script_export(ctx, root, b, target_os, session)
    return(list(status = 200L, text = script$text, contentType = "text/plain; charset=utf-8", filename = script$name))
  }
  if (key == "POST run-script") {
    b <- body()
    root <- bs_require_root(ctx, bs_get(b, "root"))
    script <- bs_run_script_export(ctx, root, b, bs_default_os(), session)
    path <- bs_require_path(ctx, file.path(root, script$name))
    text <- if (script$os == "windows") gsub("\n", "\r\n", gsub("\r\n", "\n", script$text, fixed = TRUE), fixed = TRUE) else script$text
    bs_write_text(path, text)
    if (script$os != "windows") Sys.chmod(path, "755")
    return(bs_reply_json(200, list(path = path, name = script$name, os = script$os, programs = bs_arr(script$programs))))
  }
  if (key == "GET run-script") {
    root <- bs_require_root(ctx, q$root)
    os <- bs_default_os()
    name <- if (os == "windows") "batchsubmit.bat" else "batchsubmit.sh"
    path <- bs_require_path(ctx, file.path(root, name))
    if (!bs_is_file(path)) return(bs_reply_json(200, list(found = FALSE)))
    programs <- bs_parse_run_script(bs_read_text(path))
    known <- vapply(bs_study(ctx, root)$programs, function(p) p$name, character(1))
    return(bs_reply_json(200, list(found = TRUE, path = path, name = name, os = os,
                                 modifiedAt = bs_strftime_local(file.info(path)$mtime), programs = bs_arr(programs),
                                 missing = bs_arr(programs[!programs %in% known]))))
  }
  if (head == "schedules") return(bs_route_schedules(ctx, method, parts, q, body, session))
  if (head == "config") return(bs_route_config(ctx, method, parts, q, body, session))
  bs_http_error(404, paste0("unknown endpoint ", method, " ", path))
}

bs_route_runs <- function(ctx, method, parts, q, body, session) {
  python <- identical(ctx$engine, "python")
  n <- length(parts)
  if (method == "POST" && n == 1L) {
    b <- body()
    root <- bs_require_root(ctx, bs_get(b, "root"))
    b$user <- bs_whoami(session)
    if (python) return(bs_py_run_start(ctx, b, session))
    run_id <- tryCatch(bs_start_run(ctx, b, session = session), bs_run_request_error = function(e) {
      if (identical(conditionMessage(e), "order violations")) {
        root <- bs_norm_root(b$root)
        manual <- vapply(bs_or(b$programs, list()), bs_py_str, character(1))
        plan <- bs_make_plan(ctx, root, bs_study(ctx, root)$programs, selected = manual, mode = "manual", manual = manual)
        bs_http_error(400, "order violations",
                      violations = lapply(bs_plan_violations(plan), function(v) list(consumer = v[1], producer = v[2])))
      }
      stop(e)
    })
    return(bs_reply_json(201, list(runId = run_id)))
  }
  if (method == "GET" && n == 1L) {
    root <- bs_require_root(ctx, q$root)
    limit <- bs_py_int(bs_or(q$limit, 50L))
    runs <- bs_run_list(root, limit, bs_or(q$program, ""), user = bs_or(q$user, ""))
    return(bs_reply_json(200, list(runs = runs, active = bs_active_run(root))))
  }
  if (method == "GET" && n == 3L && parts[3] == "progress") {
    value <- bs_or(q$offset, "0")
    if (!grepl("^[0-9]+$", value, perl = TRUE)) bs_http_error(400, "offset must be a non-negative integer")
    offset <- as.numeric(value)
    if (!is.finite(offset) || offset > 2^53 - 1) bs_http_error(400, "offset is too large")
    result <- bs_run_progress(parts[2], offset)
    if (is.null(result)) bs_http_error(404, "run not found")
    return(bs_reply_json(200, result))
  }
  if (method == "GET" && n == 2L) {
    record <- bs_run_get(parts[2])
    if (is.null(record)) bs_http_error(404, "run not found")
    return(bs_reply_json(200, record))
  }
  if (method == "POST" && n == 3L && parts[3] == "cancel") {
    result <- bs_run_cancel(ctx, parts[2])
    if (!isTRUE(result$ok)) bs_http_error(404, bs_or(result$error, "run not found"))
    return(bs_reply_json(200, result))
  }
  bs_http_error(404, "unknown runs endpoint")
}

bs_route_schedules <- function(ctx, method, parts, q, body, session) {
  n <- length(parts)
  if (method == "GET" && n == 1L) {
    root <- if (bs_truthy(q$root)) bs_norm_root(q$root) else NULL
    return(bs_reply_json(200, list(schedules = bs_sched_list(root))))
  }
  if (method == "POST" && n == 1L) {
    b <- body()
    bs_require_root(ctx, bs_get(b, "studyRoot"))
    b$studyRoot <- bs_norm_root(b$studyRoot)
    b$user <- bs_whoami(session)
    rec <- bs_sched_save(b)
    bs_scheduler_poke(ctx)
    return(bs_reply_json(200, rec))
  }
  if (n >= 2L) {
    rec <- bs_sched_get(parts[2])
    if (is.null(rec)) bs_http_error(404, "schedule not found")
    rest <- if (n > 2L) parts[3:n] else character(0)
    if (method == "GET" && n == 2L) return(bs_reply_json(200, rec))
    if (method == "DELETE" && n == 2L) {
      bs_sched_delete(parts[2])
      bs_scheduler_poke(ctx)
      return(bs_reply_json(200, list(ok = TRUE)))
    }
    if (method == "POST" && identical(rest, "enable")) {
      b <- body()
      updated <- bs_sched_set_enabled(parts[2], bs_truthy(if (bs_has(b, "enabled")) b$enabled else TRUE))
      bs_scheduler_poke(ctx)
      return(bs_reply_json(200, updated))
    }
    if (method == "GET" && identical(rest, "os-command")) {
      return(bs_reply_json(200, bs_sched_os_command(rec, bs_or(q$os, bs_default_os()), bs_r_run_command(ctx), ctx$cfg)))
    }
  }
  bs_http_error(404, "unknown schedules endpoint")
}

# What cron / Task Scheduler runs for the R edition.
bs_r_run_command <- function(ctx) {
  extra <- character(0)
  if (!identical(normalizePath(bs_data_dir(), mustWork = FALSE),
                 normalizePath(bs_default_data_dir(), mustWork = FALSE))) {
    extra <- c("--data-dir", bs_data_dir())
  }
  list(exe = ctx$cfg$rscript, script = file.path(ctx$cfg$app_dir, "bs_cli.R"), extra = extra)
}

bs_route_config <- function(ctx, method, parts, q, body, session) {
  what <- if (length(parts) > 1L) parts[2] else ""
  if (what == "settings") {
    if (method == "GET") {
      settings <- bs_settings()
      settings$rInfo <- bs_r_info(settings$rExecutable)
      settings$pyInfo <- bs_python_info()
      return(bs_reply_json(200, settings))
    }
    if (method == "POST") {
      settings <- bs_save_settings(body())
      command <- tryCatch(bs_split_command(settings$sasExecutable), error = function(e) character(0))
      executable <- if (length(command)) sub("^([\"'])(.*)\\1$", "\\2", command[1], perl = TRUE) else ""
      settings$sasInfo <- list(found = nzchar(executable) &&
                                (bs_is_file(executable) || nzchar(Sys.which(executable))))
      return(bs_reply_json(200, settings))
    }
  }
  if (what == "language") {
    root <- bs_require_root(ctx, q$root)
    if (method == "GET") return(bs_reply_json(200, list(language = bs_study_language(root))))
    if (method == "POST") {
      lang <- bs_save_study_language(root, body()$language)
      return(bs_reply_json(200, list(language = lang)))
    }
  }
  if (what == "domain-order") {
    root <- if (bs_truthy(q$root)) bs_require_root(ctx, q$root) else ""
    if (method == "GET") {
      return(bs_reply_json(200, if (nzchar(root)) bs_domain_order(ctx, root)
                                else bs_load_domain_order(NULL, bs_default_domain_order_file(ctx))))
    }
    if (method == "POST") {
      if (!nzchar(root)) bs_http_error(400, "root is required to save a study domain order")
      b <- body()
      normalized <- bs_normalize_domain_order(b)
      if (!length(normalized$sdtm) && !length(normalized$adam)) {
        bs_http_error(400, "domain order must list sdtm_domains or adam_datasets")
      }
      bs_write_json(bs_study_file(root, "domain_order.json"), if (length(b)) b else bs_obj())
      return(bs_reply_json(200, bs_domain_order(ctx, root)))
    }
  }
  if (what == "classes" && method == "POST") {
    b <- body()
    root <- bs_require_root(ctx, bs_get(b, "root"))
    current <- bs_read_json(bs_study_file(root, "classes.json"), bs_obj())
    if (!bs_is_obj(current)) current <- bs_obj()
    name <- bs_py_str(bs_or(bs_get(b, "program"), ""))
    value <- bs_py_str(bs_or(bs_get(b, "class"), ""))
    if (nzchar(value) && !value %in% BS_CLASSES) {
      bs_http_error(400, paste0("class must be one of ", paste(BS_CLASSES, collapse = ", ")))
    }
    if (nzchar(value)) {
      current[[name]] <- value
    } else if (name %in% names(current)) {
      current[[name]] <- NULL
    }
    if (!length(current)) current <- bs_obj()
    bs_write_json(bs_study_file(root, "classes.json"), current)
    return(bs_reply_json(200, current))
  }
  bs_http_error(404, "unknown config endpoint")
}

# ---------------------------------------------------------------------------
# The request wrapper used by app.R and the tests
# ---------------------------------------------------------------------------

bs_handle_request <- function(ctx, req, session = NULL) {
  id <- req$id
  method <- toupper(bs_or(req$method, "GET"))
  raw_path <- bs_or(req$path, "")
  qpos <- regexpr("?", raw_path, fixed = TRUE)
  path <- if (qpos > 0L) substring(raw_path, 1L, qpos - 1L) else raw_path
  query <- if (qpos > 0L) bs_parse_query(substring(raw_path, qpos + 1L)) else list()
  if (is.list(req$query)) for (k in names(req$query)) query[[k]] <- bs_py_str(req$query[[k]])
  if (!startsWith(path, "/")) path <- paste0("/", path)
  body <- req$body
  body_text <- if (is.null(body)) "" else if (is.character(body)) paste(body, collapse = "") else bs_to_json(body)
  error_call <- "<unknown>"
  error_frames <- character(0)
  reply <- tryCatch(
    withCallingHandlers(bs_dispatch(ctx, method, path, query, body_text, session),
      error = function(e) {
        call <- conditionCall(e)
        if (!is.null(call)) error_call <<- deparse(call, nlines = 1L)
        calls <- sys.calls()
        functions <- lapply(seq_along(calls), sys.function)
        # Keep user functions before unwinding, excluding this handler and
        # base/namespace machinery such as tryCatch and .handleSimpleError.
        keep <- vapply(seq_len(length(calls) - 1L), function(i) {
          env <- environment(functions[[i]])
          !is.null(env) && !isNamespace(env) && !identical(env, baseenv())
        }, logical(1))
        error_frames <<- vapply(tail(calls[which(keep)], 8L), deparse, character(1), nlines = 1L)
      }),
    error = function(e) {
      bs_log("API ", method, " ", path, " failed: ", conditionMessage(e),
             "\n    call: ", error_call,
             if (length(error_frames)) paste0("\n    frame: ", paste(error_frames, collapse = "\n    frame: ")) else "",
             ctx = ctx)
      bs_reply_json(500, list(ok = FALSE, error = conditionMessage(e)))
    })
  reply$id <- id
  if (!is.null(session) && !is.null(reply$json) && nchar(reply$json, type = "bytes") > BS_LARGE_REPLY_BYTES &&
      is.function(session$registerDataObj)) {
    json_text <- reply$json
    href <- session$registerDataObj(
      name = paste0("bs_api_", gsub("[^A-Za-z0-9_]", "_", bs_or(as.character(id), "reply"))),
      data = json_text,
      filterFunc = function(data, req) {
        shiny::httpResponse(200L, "application/json; charset=utf-8", enc2utf8(data))
      })
    reply$json <- NULL
    reply$href <- href
  }
  reply
}
