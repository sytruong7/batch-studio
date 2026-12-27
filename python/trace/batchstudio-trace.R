# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio dataset trace for R programs.
# Loaded through R_PROFILE_USER. Prints one line per dataset to stderr, which
# Batch Studio captures in <program>.log:
#   Read: /path/dm.rds (10 rows, 12 variables)
#   Created: /path/ae.xpt (13 rows, 10 variables)
# Covers base, utils, haven, readr, data.table and arrow read/write functions.
local({
  seen <- new.env(parent = emptyenv())
  system_roots <- unique(normalizePath(c(.libPaths(), R.home()), winslash = "/", mustWork = FALSE))
  temp_root <- normalizePath(tempdir(), winslash = "/", mustWork = FALSE)
  if (.Platform$OS.type == "windows") {
    system_roots <- tolower(system_roots)
    temp_root <- tolower(temp_root)
  }
  say <- function(kind, path, x = NULL) {
    if (!is.character(path) || length(path) != 1L || !nzchar(path)) return(invisible())
    full <- normalizePath(path, winslash = "/", mustWork = FALSE)
    compare_path <- if (.Platform$OS.type == "windows") tolower(full) else full
    if (any(startsWith(compare_path, paste0(system_roots, "/")))) return(invisible())
    if (grepl("\\.log$", full, ignore.case = TRUE, perl = TRUE) ||
        startsWith(compare_path, paste0(temp_root, "/"))) return(invisible())
    dims <- if (is.data.frame(x)) sprintf(" (%d rows, %d variables)", nrow(x), ncol(x)) else ""
    line <- paste0(kind, ": ", full, dims)
    if (is.null(seen[[line]])) {
      assign(line, TRUE, envir = seen)
      message(line)
    }
    invisible()
  }

  # function, kind, path argument, data argument (NA = use the returned value)
  specs <- list(
    base = list(c("saveRDS", "Created", "file", "object"), c("readRDS", "Read", "file", NA),
                c("writeLines", "Created", "con", NA), c("cat", "Created", "file", NA)),
    utils = list(c("write.table", "Created", "file", "x"), c("read.table", "Read", "file", NA)),
    haven = list(c("write_xpt", "Created", "path", "data"), c("write_sas", "Created", "path", "data"),
                 c("write_dta", "Created", "path", "data"), c("write_sav", "Created", "path", "data"),
                 c("read_xpt", "Read", "file", NA), c("read_sas", "Read", "data_file", NA),
                 c("read_dta", "Read", "file", NA), c("read_sav", "Read", "file", NA)),
    readr = list(c("write_csv", "Created", "file", "x"), c("write_delim", "Created", "file", "x"),
                 c("read_csv", "Read", "file", NA), c("read_delim", "Read", "file", NA)),
    data.table = list(c("fwrite", "Created", "file", "x"), c("fread", "Read", "input", NA)),
    arrow = list(c("write_parquet", "Created", "sink", "x"), c("read_parquet", "Read", "file", NA)),
    readxl = list(c("read_excel", "Read", "path", NA), c("read_xlsx", "Read", "path", NA),
                  c("read_xls", "Read", "path", NA)),
    writexl = list(c("write_xlsx", "Created", "path", "x")),
    openxlsx = list(c("write.xlsx", "Created", "file", "x"), c("read.xlsx", "Read", "xlsxFile", NA))
  )

  # Successful-return wrappers survive functions that replace their own on.exit
  # hooks. Forward promises once, retain argument matching and return visibility.
  wrap <- function(original, kind, path_arg, data_arg) {
    env <- new.env(parent = environment(original))
    env$.trace <- list(original = original, kind = kind, path = path_arg, data = data_arg, say = say)
    wrapper <- function() {
      frame <- environment()
      call <- match.call(expand.dots = TRUE)
      formal_names <- setdiff(names(formals(.trace$original)), "...")
      dot <- 0L
      for (i in seq_along(call)[-1L]) {
        name <- names(call)[i]
        if (!is.null(name) && nzchar(name) && name %in% formal_names) call[[i]] <- as.name(name)
        else { dot <- dot + 1L; call[[i]] <- as.name(paste0("..", dot)) }
      }
      call[[1L]] <- .trace$original
      value <- withVisible(eval(call, frame))
      tryCatch({
        loading <- .trace$kind == "Read" && any(vapply(sys.calls(), function(call) {
          head <- call[[1L]]
          is.symbol(head) && as.character(head) %in% c("library", "require", "requireNamespace", "loadNamespace")
        }, logical(1)))
        if (.trace$kind != "Read" || !loading) {
          path <- get(.trace$path, envir = frame, inherits = FALSE)
          if (inherits(path, "connection")) {
            info <- summary(path)
            path <- if (identical(info$class, "file")) info$description else ""
          }
          data <- if (is.na(.trace$data)) value$value else get(.trace$data, envir = frame, inherits = FALSE)
          .trace$say(.trace$kind, path, data)
        }
      }, error = function(e) message("Batch Studio dataset trace could not report IO: ", conditionMessage(e)))
      if (value$visible) value$value else invisible(value$value)
    }
    formals(wrapper) <- formals(original)
    environment(wrapper) <- env
    attr(wrapper, "batchstudio_trace") <- TRUE
    wrapper
  }

  trace_pkg <- function(pkg) {
    places <- list(asNamespace(pkg))
    if (pkg == "base") places <- c(places, list(baseenv()))
    attached <- paste0("package:", pkg)
    if (attached %in% search()) places <- c(places, list(as.environment(attached)))
    for (s in specs[[pkg]]) {
      for (where in places) {
        if (!exists(s[1], envir = where, inherits = FALSE)) next
        original <- get(s[1], envir = where, inherits = FALSE)
        if (!is.function(original) || isTRUE(attr(original, "batchstudio_trace"))) next
        locked <- bindingIsLocked(s[1], where)
        tryCatch({
          replacement <- wrap(original, s[2], s[3], s[4])
          if (locked) unlockBinding(s[1], where)
          assign(s[1], replacement, envir = where)
        }, error = function(e) message("Batch Studio dataset trace unavailable for ", pkg, "::", s[1], ": ", conditionMessage(e)),
        finally = { if (locked) lockBinding(s[1], where) })
      }
    }
  }

  for (pkg in names(specs)) {
    if (isNamespaceLoaded(pkg)) trace_pkg(pkg)
    else setHook(packageEvent(pkg, "onLoad"), local({ p <- pkg; function(...) trace_pkg(p) }))
  }

  # R_PROFILE_USER replaces the usual profile, so still run the user's own one.
  profiles <- c(Sys.getenv("BATCH_STUDIO_USER_R_PROFILE", ""), ".Rprofile", path.expand("~/.Rprofile"))
  for (profile in profiles[nzchar(profiles)]) {
    if (file.exists(profile)) { source(profile, local = FALSE); break }
  }
})
