# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - configuration.
#
# Every setting comes from an R option, then an environment variable, then a
# default (Migrate Studio R edition, R/config.R ms_opt / ms_load_config).
#
#   option                      env var                      default
#   batch_studio.engine         BATCH_STUDIO_ENGINE          "r"   (r | python | auto)
#   batch_studio.python         BATCH_STUDIO_PYTHON          ""    (search PATH)
#   batch_studio.data_dir       BATCH_STUDIO_DATA_DIR        per-user OS folder "Batch Studio"
#   batch_studio.server_roots   BATCH_STUDIO_SERVER_ROOTS    none (desktop: any folder)
#   batch_studio.roots          BATCH_STUDIO_ROOTS           none (pre-allowed study folders, like --root)
#   batch_studio.sas_cmd        BATCH_STUDIO_SAS_CMD         settings.json sasExecutable
#   batch_studio.users          BATCH_STUDIO_USERS           none = everyone
#   batch_studio.admins         BATCH_STUDIO_ADMINS          none = everyone may change Settings
#   batch_studio.user_header   BATCH_STUDIO_USER_HEADER     none (trusted reverse proxy identity header)
#   batch_studio.log_file      BATCH_STUDIO_LOG_FILE         none
#   batch_studio.allowed_hosts BATCH_STUDIO_ALLOWED_HOSTS    none
#   batch_studio.scheduler      BATCH_STUDIO_SCHEDULER       TRUE
#   batch_studio.rscript        BATCH_STUDIO_RSCRIPT         R.home("bin")/Rscript

BS_APP_NAME <- "Batch Studio"
BS_DISPLAY_NAME <- "Batch Studio"
BS_TAGLINE <- "Batch Execution for SAS, R and Python"
BS_VERSION <- "0.3.1"
BS_DISPLAY_VERSION <- "Beta 0.3.1"
BS_BUILD_DATE <- "2026-12-29"
BS_EDITION <- "r-shiny"
BS_START_PORT <- 8840L
BS_END_PORT <- 8859L

bs_opt <- function(name, default = NULL) {
  value <- getOption(paste0("batch_studio.", name))
  if (!is.null(value) && length(value) && !(length(value) == 1L && (is.na(value) || identical(value, "")))) {
    return(value)
  }
  env <- Sys.getenv(paste0("BATCH_STUDIO_", toupper(name)), unset = "")
  if (nzchar(env)) return(env)
  default
}

bs_flag <- function(value, default = FALSE) {
  if (is.null(value) || !length(value)) return(default)
  if (is.logical(value)) return(isTRUE(value))
  v <- tolower(trimws(as.character(value)[1]))
  if (v %in% c("1", "true", "yes", "on", "t", "y")) return(TRUE)
  if (v %in% c("0", "false", "no", "off", "f", "n")) return(FALSE)
  default
}

bs_split_list <- function(value, sep = ",") {
  if (is.null(value) || !length(value)) return(character(0))
  if (length(value) > 1L) return(trimws(as.character(value)))
  parts <- trimws(strsplit(as.character(value), sep, fixed = TRUE)[[1]])
  parts[nzchar(parts)]
}

bs_split_paths <- function(value) {
  if (is.null(value) || !length(value)) return(character(0))
  if (length(value) > 1L) return(as.character(value))
  parts <- strsplit(as.character(value), paste0("[\n", .Platform$path.sep, "]"), perl = TRUE)[[1]]
  parts <- trimws(parts)
  parts[nzchar(parts)]
}

bs_app_dir <- function() {
  dir <- getOption("batch_studio.app_dir")
  if (!is.null(dir)) return(normalizePath(dir, mustWork = FALSE))
  normalizePath(getwd(), mustWork = FALSE)
}

bs_find_python <- function(hint = "") {
  if (nzchar(hint)) return(hint)
  for (cand in c("python3", "python")) {
    path <- Sys.which(cand)
    if (nzchar(path)) return(unname(path))
  }
  ""
}

bs_detect_python <- function(which3 = Sys.which("python3"), which = Sys.which("python"),
                             windows = bs_is_windows(), launcher = Sys.which("py"), run = bs_run_non_r) {
  usable <- function(value) length(value) && nzchar(value[1]) &&
    (!windows || !grepl("/microsoft/windowsapps/", gsub("\\", "/", value[1], fixed = TRUE), ignore.case = TRUE))
  path <- if (usable(which3)) unname(which3[1]) else if (usable(which)) unname(which[1]) else ""
  if (!nzchar(path) && windows && length(launcher) && nzchar(launcher[1])) {
    result <- tryCatch(run(unname(launcher[1]), c("-3", "-c", "import sys; print(sys.executable)"),
                           timeout = 5, error_on_status = FALSE), error = function(e) NULL)
    if (!is.null(result) && isTRUE(result$status == 0L)) {
      lines <- trimws(strsplit(result$stdout, "\n", fixed = TRUE)[[1]])
      first <- lines[nzchar(lines)]
      if (usable(first)) path <- first[1]
    }
  }
  if (!nzchar(path)) path <- "python3"
  if (grepl("(*UCP)\\s", path, perl = TRUE)) path <- paste0('"', path, '"')
  path
}

.bs_python_versions <- new.env(parent = emptyenv())

bs_parse_python_version <- function(text) {
  match <- regexec("Python ([0-9]+\\.[0-9]+(?:\\.[0-9]+)?)", paste(text, collapse = "\n"), perl = TRUE)
  parts <- regmatches(paste(text, collapse = "\n"), match)[[1]]
  if (length(parts) > 1L) parts[2] else ""
}

bs_run_non_r <- function(...) processx::run(..., env = bs_child_env(bs_library_env()))

bs_python_version <- function(exe, run = bs_run_non_r) {
  exe <- sub('^"(.*)"$', "\\1", exe, perl = TRUE)
  if (!length(exe) || !nzchar(exe)) return("")
  if (exists(exe, envir = .bs_python_versions, inherits = FALSE)) {
    return(get(exe, envir = .bs_python_versions, inherits = FALSE))
  }
  version <- tryCatch({
    result <- run(exe, "--version", timeout = 5, error_on_status = FALSE)
    bs_parse_python_version(c(result$stdout, result$stderr))
  }, error = function(e) "")
  assign(exe, version, envir = .bs_python_versions)
  version
}

bs_default_python_options <- function(version) {
  if (!nzchar(version)) return("-u -W always -X tracemalloc=25")
  if (utils::compareVersion(version, "3.7") >= 0L) return("-u -X dev -W always -X tracemalloc=25")
  if (utils::compareVersion(version, "3.4") >= 0L) return("-u -W always -X tracemalloc=25")
  "-u -W always"
}

bs_python_info <- function() {
  detected <- bs_detect_python()
  path <- sub('^"(.*)"$', "\\1", detected, perl = TRUE)
  version <- bs_python_version(path)
  list(python = detected, found = file.exists(path), version = version,
       defaultOptions = bs_default_python_options(version))
}

bs_default_rscript <- function(bin = R.home("bin")) {
  exe <- if (bs_is_windows()) "Rscript.exe" else "Rscript"
  file.path(bin, exe)
}

bs_detect_rscript <- function(bin = R.home("bin"), which = Sys.which("Rscript")) {
  path <- bs_default_rscript(bin)
  if (!file.exists(path)) path <- if (length(which) && nzchar(which[1])) unname(which[1]) else "Rscript"
  if (grepl("(*UCP)\\s", path, perl = TRUE)) path <- paste0('"', path, '"')
  path
}

.bs_rscript_versions <- new.env(parent = emptyenv())

bs_parse_r_version <- function(text) {
  text <- paste(text, collapse = "\n")
  parts <- regmatches(text, regexec("version ([0-9]+\\.[0-9]+(?:\\.[0-9]+)?)", text, perl = TRUE))[[1]]
  if (length(parts) > 1L) parts[2] else ""
}

bs_rscript_version <- function(exe, run = processx::run) {
  exe <- sub('^"(.*)"$', "\\1", exe, perl = TRUE)
  if (!length(exe) || !nzchar(exe)) return("")
  if (exists(exe, envir = .bs_rscript_versions, inherits = FALSE)) {
    return(get(exe, envir = .bs_rscript_versions, inherits = FALSE))
  }
  resolved <- if (file.exists(exe)) exe else unname(Sys.which(exe))
  same <- nzchar(resolved) && identical(
    bs_normcase(normalizePath(resolved, winslash = "/", mustWork = FALSE)),
    bs_normcase(normalizePath(bs_default_rscript(), winslash = "/", mustWork = FALSE)))
  if (same) {
    version <- as.character(getRversion())
  } else {
    result <- tryCatch(run(exe, "--version", timeout = 5, error_on_status = FALSE), error = identity)
    status <- result$status
    output <- paste(c(result$stdout, result$stderr), collapse = "\n")
    failed <- inherits(result, "error") || (!is.null(status) && status != 0L)
    version <- if (failed) "" else bs_parse_r_version(output)
    if (!nzchar(version)) {
      if (inherits(result, "error") && !nzchar(trimws(output))) output <- conditionMessage(result)
      bs_log("Rscript version probe: exit ", if (length(status)) status else "unavailable", ", output: ",
             substr(gsub("[\r\n]+", " ", output), 1L, 200L))
      return("")
    }
  }
  assign(exe, version, envir = .bs_rscript_versions)
  version
}

bs_default_r_options <- function(version) {
  if (nzchar(version) && utils::compareVersion(version, "4.0") >= 0L) return("--verbose --no-echo")
  "--verbose --slave"
}

bs_r_info <- function(executable = NULL) {
  if (is.null(executable)) executable <- bs_load_settings()$rExecutable
  command <- bs_split_command(executable)
  exe <- if (length(command)) sub('^"(.*)"$', "\\1", command[1], perl = TRUE) else ""
  configured_version <- bs_rscript_version(exe)
  detected <- bs_detect_rscript()
  path <- sub('^"(.*)"$', "\\1", detected, perl = TRUE)
  list(home = normalizePath(R.home()), rscript = detected, found = file.exists(path),
       onPath = unname(Sys.which("Rscript")), version = R.version.string,
       rscriptVersion = configured_version, defaultOptions = bs_default_r_options(configured_version))
}

# Build the configuration list. overrides: a list of the same names (the
# launcher's flags) that beat options and env vars.
bs_load_config <- function(overrides = list(), app_dir = bs_app_dir()) {
  get <- function(name, default = NULL) {
    if (!is.null(overrides[[name]])) return(overrides[[name]])
    bs_opt(name, default)
  }
  engine <- tolower(as.character(get("engine", "r")))
  if (!engine %in% c("r", "python", "auto")) stop("engine must be r, python or auto")
  roots_raw <- bs_split_paths(get("server_roots", NULL))
  roots <- character(0)
  dropped <- character(0)
  for (root in roots_raw) {
    full <- bs_abspath(bs_expanduser(root))
    if (dir.exists(full)) roots <- c(roots, full) else dropped <- c(dropped, root)
  }
  cfg <- list(
    app_dir = app_dir,
    engine = engine,
    python = bs_find_python(as.character(get("python", ""))),
    data_dir = bs_resolve_data_dir(get("data_dir", NULL)),
    server_roots = roots,
    dropped_roots = dropped,
    roots = vapply(bs_split_paths(get("roots", NULL)), function(r) bs_abspath(bs_expanduser(r)),
                   character(1), USE.NAMES = FALSE),
    sas_cmd = as.character(get("sas_cmd", "")),
    allowed_hosts = tolower(bs_split_list(get("allowed_hosts", NULL))),
    guard = as.character(get("guard", "")),
    users = bs_split_list(get("users", NULL)),
    admins = bs_split_list(get("admins", NULL)),
    scheduler = bs_flag(get("scheduler", TRUE), TRUE),
    rscript = as.character(get("rscript", bs_default_rscript())),
    log_file = as.character(get("log_file", ""))
  )
  cfg
}

bs_log <- function(..., ctx = NULL) {
  line <- paste0("[", format(Sys.time(), "%Y-%m-%d %H:%M:%S"), "] ", paste0(..., collapse = ""))
  message(line)
  file <- if (!is.null(ctx)) ctx$cfg$log_file else bs_opt("log_file", "")
  if (length(file) && nzchar(file)) {
    tryCatch(cat(line, "\n", file = file, append = TRUE, sep = ""), error = function(e) NULL)
  }
  invisible(line)
}

# The shared state of one R process (Python's module globals in batch_studio.py):
# allowed roots, scanned studies, the scheduler handle.
bs_context <- function(cfg) {
  ctx <- new.env(parent = emptyenv())
  ctx$cfg <- cfg
  ctx$allowed_roots <- character(0)     # normcase'd, like ALLOWED_ROOTS
  ctx$studies <- new.env(parent = emptyenv())
  ctx$py <- NULL
  ctx$engine <- cfg$engine
  ctx$clock <- bs_local_now
  ctx$later <- NULL
  ctx$scheduler_on <- FALSE
  ctx$workers <- list()
  bs_configure(cfg$data_dir)
  if (nzchar(cfg$sas_cmd)) Sys.setenv(BATCH_STUDIO_SAS_CMD = cfg$sas_cmd)
  for (root in cfg$roots) bs_allow_root(ctx, root)
  ctx
}
