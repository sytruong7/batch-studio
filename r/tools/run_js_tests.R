#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Run the Node tests (tests/js/test_*.js): the Python edition's three, unchanged,
# plus test_shiny_bridge.js. Needs node on PATH.
file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
app <- if (length(file_arg)) dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1])))) else getwd()
node <- Sys.which("node")
if (!nzchar(node)) { cat("node not found on PATH; the JS tests need Node.js\n"); quit(status = 2) }
failed <- 0L
for (t in sort(list.files(file.path(app, "tests", "js"), pattern = "^test_.*\\.js$", full.names = TRUE))) {
  status <- system2(node, t, stdout = "", stderr = "")
  cat(sprintf("%s %s\n", if (status == 0) "PASS" else "FAIL", basename(t)))
  if (status != 0) failed <- failed + 1L
}
quit(save = "no", status = if (failed) 1 else 0)
