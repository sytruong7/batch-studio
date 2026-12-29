# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - persistence.
# Port of python/store.py: per-user data folder, settings, recent studies,
# study-level config, atomic JSON writes. Same files, same shapes, so the
# Python and R editions can share one data folder.

.bs_store <- new.env(parent = emptyenv())
.bs_store$data_dir <- NULL

BS_DEFAULT_SETTINGS <- list(
  sasExecutable = "sas",
  sasOptions = "",
  rExecutable = "Rscript",
  rOptions = NULL,
  rTrace = TRUE,
  pythonExecutable = "python3",
  pythonOptions = NULL,
  pythonTrace = TRUE,
  maxWorkers = 2L,
  classMap = bs_obj(),
  qcPrefixes = list("v_", "qc_"),
  setupNames = list("setup.sas", "autoexec.sas"),
  timeoutMinutes = 0L
)

bs_default_data_dir <- function(sysname = Sys.info()[["sysname"]], env = Sys.getenv(),
                                home = path.expand("~")) {
  getenv <- function(k) { v <- env[k]; if (is.na(v)) "" else trimws(unname(v)) }
  sysname <- tolower(sysname)
  if (startsWith(sysname, "win")) {
    base <- getenv("LOCALAPPDATA")
    root <- if (nzchar(base)) base else file.path(home, "AppData", "Local")
  } else if (sysname %in% c("darwin", "macos")) {
    root <- file.path(home, "Library", "Application Support")
  } else {
    xdg <- getenv("XDG_DATA_HOME")
    root <- if (nzchar(xdg) && startsWith(xdg, "/")) xdg else file.path(home, ".local", "share")
  }
  file.path(root, BS_APP_NAME)
}

# --data-dir wins, then BATCH_STUDIO_DATA_DIR, then the OS default (resolved).
bs_resolve_data_dir <- function(cli_value = NULL, env = Sys.getenv()) {
  chosen <- trimws(if (!is.null(cli_value) && length(cli_value)) as.character(cli_value) else "")
  if (!nzchar(chosen)) {
    v <- env["BATCH_STUDIO_DATA_DIR"]
    chosen <- if (is.na(v)) "" else trimws(unname(v))
  }
  path <- if (nzchar(chosen)) path.expand(chosen) else bs_default_data_dir(env = env)
  normalizePath(path, winslash = bs_sep(), mustWork = FALSE)
}

bs_configure <- function(path) {
  dir.create(path, recursive = TRUE, showWarnings = FALSE)
  if (!dir.exists(path)) stop("cannot create the data folder ", path)
  .bs_store$data_dir <- path
  invisible(path)
}

bs_data_dir <- function() {
  if (is.null(.bs_store$data_dir)) bs_configure(bs_resolve_data_dir())
  .bs_store$data_dir
}

# sha1(normcase(abspath(root)))[:10] - byte-identical to Python's study_hash.
bs_study_hash <- function(root, windows = bs_is_windows()) {
  norm <- bs_normcase(bs_abspath(as.character(root), windows), windows)
  substr(digest::digest(enc2utf8(norm), algo = "sha1", serialize = FALSE), 1, 10)
}

bs_write_json <- function(path, payload) bs_write_json_atomic(path, payload, pretty = TRUE)

BS_READ_ATTEMPTS <- 10L

# Missing or busy -> default. Not JSON -> renamed *.corrupt-<ts>, default returned.
bs_read_json <- function(path, default) {
  # On Windows another process may be replacing the file: busy or half written is not corrupt, so try again.
  for (attempt in seq_len(BS_READ_ATTEMPTS)) {
    if (!file.exists(path) || dir.exists(path)) return(default)
    text <- tryCatch(bs_read_text(path), warning = function(w) NULL, error = function(e) NULL)
    out <- if (!is.null(text)) tryCatch(bs_from_json(text), error = function(e) e)
    if (!is.null(text) && !inherits(out, "error")) break
    if (attempt < BS_READ_ATTEMPTS) Sys.sleep(0.05)
  }
  if (is.null(text)) return(default)
  if (inherits(out, "error")) {
    target <- paste0(path, ".corrupt-", as.integer(floor(as.numeric(Sys.time()))))
    tryCatch(file.rename(path, target), warning = function(w) FALSE, error = function(e) FALSE)
    return(default)
  }
  if (is.null(out)) return(default %||% NULL)
  out
}

`%||%` <- function(a, b) if (is.null(a)) b else a

# ---------------------------------------------------------------------------
# Settings and recent studies
# ---------------------------------------------------------------------------

bs_load_settings <- function() {
  stored <- bs_read_json(file.path(bs_data_dir(), "settings.json"), bs_obj())
  settings <- BS_DEFAULT_SETTINGS
  if (bs_is_obj(stored)) {
    for (k in names(stored)) {
      if (k %in% names(BS_DEFAULT_SETTINGS)) settings[k] <- list(stored[[k]])
    }
  }
  if (identical(settings$rExecutable, "") || identical(settings$rExecutable, "Rscript")) {
    settings$rExecutable <- bs_detect_rscript()
  }
  if (identical(settings$pythonExecutable, "") || identical(settings$pythonExecutable, "python3")) {
    settings$pythonExecutable <- bs_detect_python()
  }
  env_cmd <- trimws(Sys.getenv("BATCH_STUDIO_SAS_CMD", ""))
  if (nzchar(env_cmd)) settings$sasExecutable <- env_cmd
  for (lang in c("r", "python")) {
    cmd <- trimws(Sys.getenv(paste0("BATCH_STUDIO_", toupper(lang), "_CMD"), ""))
    if (nzchar(cmd)) settings[[paste0(lang, "Executable")]] <- cmd
  }
  if (is.null(settings$rOptions) || !nzchar(trimws(settings$rOptions)) ||
      identical(settings$rOptions, "--verbose --slave")) {
    command <- bs_split_command(settings$rExecutable)
    exe <- if (length(command)) sub('^"(.*)"$', "\\1", command[1], perl = TRUE) else ""
    settings$rOptions <- bs_default_r_options(bs_rscript_version(exe))
  }
  if (is.null(settings$pythonOptions) || !nzchar(trimws(settings$pythonOptions))) {
    command <- bs_split_command(settings$pythonExecutable)
    exe <- if (length(command)) sub('^"(.*)"$', "\\1", command[1], perl = TRUE) else ""
    settings$pythonOptions <- bs_default_python_options(bs_python_version(exe))
  }
  settings
}

bs_timeout_number <- function(value) {
  if (is.character(value) && length(value) == 1L) value <- suppressWarnings(as.numeric(value))
  if (!is.numeric(value) || length(value) != 1L || !is.finite(value) || value < 0) {
    bs_value_error("Timeout must be 0 or more minutes")
  }
  value
}

bs_save_settings <- function(values) {
  settings <- bs_load_settings()
  is_text <- function(value) is.character(value) && length(value) == 1L && !is.na(value)
  if (is.list(values) && length(values)) {
    for (k in names(values)) {
      if (!k %in% names(BS_DEFAULT_SETTINGS)) next
      value <- values[[k]]
      if (k == "timeoutMinutes") {
        value <- bs_timeout_number(value)
      } else if (k %in% c("sasExecutable", "rExecutable", "pythonExecutable", "sasOptions")) {
        if (!is_text(value)) bs_value_error(paste(k, "must be text"))
      } else if (k %in% c("rOptions", "pythonOptions")) {
        if (!is.null(value) && !is_text(value)) bs_value_error(paste(k, "must be text"))
        if (is.null(value) || !nzchar(trimws(value))) value <- NULL
      } else if (k == "setupNames") {
        if (!is.list(value) || bs_is_obj(value) || !all(vapply(value, is_text, logical(1)))) {
          bs_value_error("setupNames must be a list of text")
        }
      } else if (k == "maxWorkers") {
        value <- max(1L, min(16L, bs_py_int(value)))
      }
      settings[k] <- list(value)
    }
  }
  bs_write_json(file.path(bs_data_dir(), "settings.json"), settings)
  settings
}

bs_recent_studies <- function() {
  rows <- bs_read_json(file.path(bs_data_dir(), "studies.json"), list())
  if (is.list(rows) && is.null(names(rows))) rows else list()
}

bs_clean_batch_name <- function(x) {
  if (!is.character(x) || length(x) != 1L || is.na(x)) return("")
  substr(trimws(gsub("(*UCP)[[:cntrl:]]", " ", x, perl = TRUE)), 1L, 80L)
}

bs_study_name <- function(root) {
  rows <- Filter(function(r) identical(bs_get(r, "root"), root), bs_recent_studies())
  name <- if (length(rows)) bs_clean_batch_name(bs_get(rows[[1]], "name")) else ""
  if (nzchar(name)) name else bs_path_name(root)
}

# Take one study off the recent list; its files stay.
bs_forget_study <- function(root) {
  rows <- Filter(function(r) !identical(bs_get(r, "root"), root), bs_recent_studies())
  bs_write_json(file.path(bs_data_dir(), "studies.json"), rows)
  rows
}

bs_remember_study <- function(root, name = "") {
  name <- bs_clean_batch_name(name)
  if (!nzchar(name)) name <- bs_study_name(root)
  rows <- Filter(function(r) !identical(bs_get(r, "root"), root), bs_recent_studies())
  entry <- list(root = root, name = name,
                lastOpened = bs_strftime_local())
  rows <- c(list(entry), rows)
  bs_write_json(file.path(bs_data_dir(), "studies.json"), rows[seq_len(min(20L, length(rows)))])
  invisible(NULL)
}

# ---------------------------------------------------------------------------
# Study-level files (.batchstudio/ inside the study, shared by the team)
# ---------------------------------------------------------------------------

bs_study_file <- function(root, name) bs_path_join(root, ".batchstudio", name)

bs_valid_language <- function(lang) {
  is.character(lang) && length(lang) == 1L && !is.na(lang) && lang %in% c("sas", "r", "python")
}

bs_study_language <- function(root) {
  data <- bs_read_json(bs_study_file(root, "language.json"), bs_obj())
  lang <- if (bs_is_obj(data)) data$language else NULL
  if (bs_valid_language(lang)) lang else "sas"
}

bs_save_study_language <- function(root, lang) {
  if (!bs_valid_language(lang)) bs_value_error("language must be sas, r or python")
  bs_write_json(bs_study_file(root, "language.json"), list(language = lang))
  lang
}

bs_load_study_map <- function(root, name) {
  data <- bs_read_json(bs_study_file(root, name), bs_obj())
  if (!bs_is_obj(data) || !length(data)) return(list())
  out <- lapply(data, function(v) bs_py_str(v))
  names(out) <- tolower(names(data))
  out
}

bs_runs_dir <- function(root) file.path(bs_data_dir(), "runs", bs_study_hash(root))

bs_schedules_file <- function(root) file.path(bs_data_dir(), "schedules", paste0(bs_study_hash(root), ".json"))
