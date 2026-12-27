# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
run_trace_script <- function(code, dir, env = character(0)) {
  script <- file.path(dir, "trace-test.R")
  writeLines(code, script)
  out <- processx::run(bs_rscript(), script, wd = dir,
    env = c("current", R_PROFILE_USER = file.path(bs_test_app_dir, "trace", "batchstudio-trace.R"), env),
    error_on_status = FALSE, timeout = 30)
  # Windows ends console lines with CRLF.
  out$stdout <- gsub("\r\n", "\n", out$stdout, fixed = TRUE)
  out$stderr <- gsub("\r\n", "\n", out$stderr, fixed = TRUE)
  out
}

test_that("R trace excludes package metadata and retains program datasets", {
  dir <- bs_tmpdir()
  out <- run_trace_script(c('invisible(utils::packageDescription("stats"))',
    'saveRDS(data.frame(a = 1), "own.rds")', 'x <- readRDS("own.rds")'), dir)
  expect_identical(out$status, 0L, info = out$stderr)
  path <- paste0(normalizePath(dir, winslash = "/", mustWork = TRUE), "/own.rds")
  expect_match(out$stderr, paste0("Created: ", path), fixed = TRUE)
  expect_match(out$stderr, paste0("Read: ", path), fixed = TRUE)
  expect_false(grepl("Meta/package.rds", out$stderr, fixed = TRUE))
})

test_that("R Excel trace hooks namespace calls without installed Excel dependencies", {
  dir <- bs_tmpdir()
  lib <- file.path(bs_tmpdir(), "lib")
  dir.create(lib)
  packages <- list(
    writexl = c('write_xlsx <- function(x, path) writeBin(serialize(x, NULL), path)'),
    readxl = c('read_excel <- function(path, sheet = NULL) unserialize(readBin(path, "raw", file.size(path)))'))
  for (pkg in names(packages)) {
    src <- file.path(bs_tmpdir(), pkg)
    dir.create(file.path(src, "R"), recursive = TRUE)
    writeLines(c(paste0("Package: ", pkg), "Version: 0.0.1", "Title: Trace Test Stub",
      "Description: Minimal test stub for dataset tracing.", "License: MIT",
      "Author: Example", "Maintainer: Example <test@example.com>"), file.path(src, "DESCRIPTION"))
    fn <- if (pkg == "writexl") "write_xlsx" else "read_excel"
    writeLines(paste0("export(", fn, ")"), file.path(src, "NAMESPACE"))
    writeLines(packages[[pkg]], file.path(src, "R", "io.R"))
    install <- processx::run(file.path(R.home("bin"), if (bs_is_windows()) "R.exe" else "R"),
      c("CMD", "INSTALL", "-l", lib, src), error_on_status = FALSE, timeout = 60)
    expect_identical(install$status, 0L, info = paste(install$stdout, install$stderr))
  }
  out <- run_trace_script(c('writexl::write_xlsx(data.frame(a = 1), "specs.xlsx")',
    'x <- readxl::read_excel("specs.xlsx")'), dir, c(R_LIBS = lib))
  expect_identical(out$status, 0L, info = out$stderr)
  path <- paste0(normalizePath(dir, winslash = "/", mustWork = TRUE), "/specs.xlsx")
  lines <- strsplit(out$stderr, "\n", fixed = TRUE)[[1]]
  expect_equal(sum(lines == paste0("Created: ", path, " (1 rows, 1 variables)")), 1L)
  expect_equal(sum(lines == paste0("Read: ", path, " (1 rows, 1 variables)")), 1L)
})

test_that("R text writers trace RTF files and preserve console output", {
  dir <- bs_tmpdir()
  out <- run_trace_script(c(
    'writeLines(c("{\\\\rtf1", "}"), "t_ae.rtf")',
    'con <- file("t_con.rtf", "w"); writeLines("{\\\\rtf1}", con); close(con)',
    'cat("{\\\\rtf1}", file = "t_cat.rtf")',
    'cat("console\\n"); message("m"); cat("x", file = "notes.log")',
    'writeLines("temporary", file.path(tempdir(), "scratch.rtf"))'), dir)
  expect_identical(out$status, 0L, info = out$stderr)
  paths <- paste0(normalizePath(dir, winslash = "/", mustWork = TRUE), "/",
    c("t_ae.rtf", "t_con.rtf", "t_cat.rtf"))
  lines <- strsplit(out$stderr, "\n", fixed = TRUE)[[1]]
  for (path in paths) expect_equal(sum(lines == paste0("Created: ", path)), 1L)
  expect_false(grepl("notes.log", out$stderr, fixed = TRUE))
  expect_false(grepl("scratch.rtf", out$stderr, fixed = TRUE))
  expect_equal(sum(lines == "m"), 1L)
  expect_match(out$stdout, "console\n", fixed = TRUE)
  bs_write_text(file.path(dir, "trace-test.log"), out$stderr)
  program <- bs_scan_study(dir, language = "r")[[1]]
  expect_identical(program$ods_outputs, lapply(paths, function(path) list(kind = "rtf", path = path)))
  expect_true(all(paste0("OUTPUT.", basename(paths)) %in% names(program$writes)))
})
