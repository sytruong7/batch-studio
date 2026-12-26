#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Environment check for the R Shiny edition.
#   Rscript tools/check_env.R
# Reports R and package versions against the targets, the optional Python
# engine, the SAS command, node (JS tests only), and whether Rscript can start
# a detached worker process. Exit 0 when everything required is present.

file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
app <- if (length(file_arg)) dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1])))) else getwd()
ok <- TRUE
line <- function(label, value, good = TRUE, required = TRUE) {
  mark <- if (good) "ok  " else if (required) "FAIL" else "warn"
  cat(sprintf("[%s] %-22s %s\n", mark, label, value))
  if (!good && required) ok <<- FALSE
}

line("R", sprintf("%s (target 4.2.3 or later)", getRversion()), getRversion() >= "4.2.0")
required <- c(shiny = "1.7.0", jsonlite = "1.8.0", digest = "0.6.0", processx = "3.5.0", ps = "1.6.0", later = "1.3.0")
for (pkg in names(required)) {
  have <- tryCatch(as.character(packageVersion(pkg)), error = function(e) "")
  line(pkg, if (nzchar(have)) paste0(have, if (pkg == "shiny") " (target 1.12.1)" else "") else "NOT INSTALLED",
       nzchar(have) && package_version(have) >= required[[pkg]])
}
for (pkg in c("testthat", "withr")) {
  have <- tryCatch(as.character(packageVersion(pkg)), error = function(e) "")
  line(pkg, if (nzchar(have)) paste(have, "(tests only)") else "not installed (tests only)", nzchar(have), required = FALSE)
}

for (f in sort(list.files(file.path(app, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) source(f)
cfg <- bs_load_config(list(scheduler = FALSE), app_dir = app)
line("engine", cfg$engine)
line("data folder", cfg$data_dir, tryCatch({ bs_configure(cfg$data_dir); TRUE }, error = function(e) FALSE))
if (length(cfg$server_roots)) line("server roots", paste(cfg$server_roots, collapse = ", "))
if (length(cfg$dropped_roots)) line("server roots missing", paste(cfg$dropped_roots, collapse = ", "), FALSE, required = FALSE)

have_ret <- requireNamespace("reticulate", quietly = TRUE)
py_ok <- have_ret && bs_py_available(cfg)
line("python engine", if (py_ok) paste("available:", cfg$python) else if (!have_ret) "reticulate not installed (optional)" else "Python 3.9+ not found (optional)",
     py_ok || cfg$engine == "r", required = cfg$engine == "python")

sas <- bs_split_command(bs_load_settings()$sasExecutable)
found <- file.exists(sas[1]) || nzchar(Sys.which(sas[1]))
line("SAS command", paste(paste(sas, collapse = " "), if (found) "(found)" else "(NOT FOUND on PATH - set it in Settings)"),
     found, required = FALSE)
node <- Sys.which("node")
line("node", if (nzchar(node)) paste(node, "(JS tests only)") else "not found (JS tests only)", nzchar(node), required = FALSE)

# A detached worker must outlive this process: start `bs_cli.R selftest` the way
# the app starts run workers and wait for its answer.
out <- tempfile(fileext = ".log")
p <- tryCatch(bs_spawn_detached(c(cfg$rscript, file.path(app, "bs_cli.R"), "selftest"), out), error = function(e) e)
if (inherits(p, "error")) {
  line("detached worker", paste("could not start:", conditionMessage(p)), FALSE)
} else {
  p$wait(15000)
  text <- if (file.exists(out)) paste(readLines(out, warn = FALSE), collapse = " ") else ""
  line("detached worker", if (grepl("selftest ok", text)) paste("ok:", cfg$rscript) else paste("no answer:", text),
       grepl("selftest ok", text))
}
cat(if (ok) "\nEverything required is present.\n" else "\nSomething required is missing (see FAIL above).\n")
quit(save = "no", status = if (ok) 0 else 1)
