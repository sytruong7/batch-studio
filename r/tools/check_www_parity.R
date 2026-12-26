#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Check Batch Studio's www/ against its own SHA-256 manifest by default.
# Shiny head edits and required Shiny/chart files are checked independently.
#   Rscript tools/check_www_parity.R
#   Rscript tools/check_www_parity.R --write-manifest
#   Rscript tools/check_www_parity.R --ref <reference www folder>
file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
app <- if (length(file_arg)) dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1])))) else getwd()
args <- commandArgs(TRUE)
write_manifest <- identical(args, "--write-manifest")
ref <- NULL
if (length(args) && !write_manifest) {
  if (length(args) != 2L || args[1] != "--ref") stop("usage: check_www_parity.R [--write-manifest | --ref <dir>]")
  ref <- args[2]
  if (!dir.exists(ref)) stop(paste("reference folder not found:", ref))
}
www <- file.path(app, "www")
NEW_FILES <- c("js/bs-shiny-bridge.js", "css/bs-shiny.css", "js/bs-charts.js",
               "js/vendor/chart.umd.min.js", "js/vendor/chart.js.LICENSE")
EDIT_LINES <- c("{{ headContent() }}",
                '<script src="js/vendor/chart.umd.min.js"></script>',
                '<script src="js/bs-charts.js"></script>',
                "<script>window.BATCH_STUDIO_EDITION = \"r-shiny\"; window.BATCH_STUDIO_ENGINE = \"{{ engine }}\";</script>",
                "<link rel=\"stylesheet\" href=\"css/bs-shiny.css\">",
                "<script src=\"js/bs-shiny-bridge.js\"></script>")
sha <- function(path) digest::digest(file = path, algo = "sha256")
files <- sort(list.files(www, recursive = TRUE, all.files = FALSE), method = "radix")
problems <- character(0)
index_raw <- readBin(file.path(www, "index.html"), "raw", file.info(file.path(www, "index.html"))$size)
index_lines <- strsplit(rawToChar(index_raw), "\n", fixed = TRUE)[[1]]
index_lines <- sub('^(<link rel="stylesheet" href="css/bs-shiny\\.css)\\?v=[0-9]+(">)$', "\\1\\2", index_lines)
found <- EDIT_LINES %in% index_lines
if (!all(found)) problems <- c(problems, paste("index.html is missing the edit:", EDIT_LINES[!found]))
if (sum(grepl("{{", index_lines, fixed = TRUE)) != 2L) problems <- c(problems, "index.html must contain exactly the two template markers")
stripped <- paste0(paste(index_lines[!index_lines %in% EDIT_LINES], collapse = "\n"), if (endsWith(rawToChar(index_raw), "\n")) "\n" else "")
stripped_sha <- digest::digest(charToRaw(stripped), algo = "sha256", serialize = FALSE)
for (f in NEW_FILES) if (!f %in% files) problems <- c(problems, paste("missing new file:", f))
manifest <- file.path(app, "tools", "www_manifest.json")
if (write_manifest) {
  if (length(problems)) {
    cat("www parity FAILED\n", paste0("  ", problems, "\n"), sep = "")
    quit(save = "no", status = 1)
  }
  manifest_files <- setdiff(files, NEW_FILES)
  hashes <- setNames(lapply(manifest_files, function(f) {
    if (f == "index.html") stripped_sha else sha(file.path(www, f))
  }), manifest_files)
  jsonlite::write_json(hashes, manifest, auto_unbox = TRUE, pretty = TRUE)
  cat(sprintf("Wrote Batch Studio www manifest: %d files\n", length(manifest_files)))
  quit(save = "no", status = 0)
}
if (!is.null(ref)) {
  cat("Reference: ", normalizePath(ref), "\n", sep = "")
  ref_files <- sort(list.files(ref, recursive = TRUE), method = "radix")
  expected <- vapply(ref_files, function(f) sha(file.path(ref, f)), character(1))
} else {
  cat("Reference: ", manifest, "\n", sep = "")
  expected <- unlist(jsonlite::fromJSON(manifest))
  ref_files <- names(expected)
}
for (f in ref_files) {
  if (!f %in% files) { problems <- c(problems, paste("missing:", f)); next }
  got <- if (f == "index.html") stripped_sha else sha(file.path(www, f))
  if (!identical(got, unname(expected[[f]]))) problems <- c(problems, paste("changed:", f))
}
extra <- setdiff(files, c(ref_files, NEW_FILES))
if (length(extra)) problems <- c(problems, paste("unexpected file:", extra))
if (length(problems)) {
  cat("www parity FAILED\n", paste0("  ", problems, "\n"), sep = "")
  quit(save = "no", status = 1)
}
cat(sprintf("www parity OK: %d files match %s; Shiny head edits and required files verified\n",
            length(ref_files), if (is.null(ref)) "Batch Studio manifest" else "reference"))
