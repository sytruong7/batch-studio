#!/usr/bin/env Rscript
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# The R edition's parsers as the oracle for tools/engine_corpus.py.
#
#   Rscript tools/engine_oracle.R --r-app ../r
#
# Reads tests/parity/engine-inputs.json, runs the R edition's statement
# splitter, SAS source and log parsers, R/Python code I/O and console-log
# parsers, and log analysis on every input, and writes
# tests/parity/engine-corpus.json ({inputs, outputs}). Never hand-edit it.

args <- commandArgs(TRUE)
arg <- function(name, default = NULL) {
  i <- match(name, args)
  if (is.na(i) || i == length(args)) default else args[i + 1L]
}
file_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
here <- dirname(dirname(normalizePath(sub("^--file=", "", file_arg[1]))))
r_app <- normalizePath(arg("--r-app", file.path(dirname(here), "r")), mustWork = TRUE)
for (f in sort(list.files(file.path(r_app, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) {
  source(f, local = globalenv())
}
options(batch_studio.app_dir = r_app)

inputs_path <- file.path(here, "tests", "parity", "engine-inputs.json")
inputs <- jsonlite::fromJSON(inputs_path, simplifyVector = FALSE)

deps_out <- function(d) {
  bucket <- function(b) unname(lapply(b, function(ev) list(key = ev$key, label = ev$label, libref = ev$libref,
                                                           sources = bs_arr(ev$sources), line = ev$line)))
  list(reads = bucket(d$reads), writes = bucket(d$writes),
       io = lapply(seq_along(d$io_line), function(i) list(d$io_line[i], d$io_kind[i], d$io_label[i], d$io_key[i])),
       warnings = bs_arr(d$warnings), outputs = d$ods_outputs)
}

analysis_out <- function(res) {
  sp <- res$spans
  spans <- lapply(seq_along(sp$n), function(j) list(sp$n[j], sp$s[j], sp$e[j], sp$id[j]))
  list(levels = bs_arr(res$levels), spans = spans, counts = res$counts, actionable = res$actionable,
       issues = res$issues, exempted = res$exempted, realTime = res$realTime, outputs = res$outputs,
       lineNumbers = res$lineNumbers)
}

lines_of <- function(x) if (length(x)) vapply(x, function(s) s, character(1)) else character(0)

out <- list(statements = list(), sources = list(), logs = list(), analyses = list(), code_sources = list(),
            code_logs = list(), code_results = list())
for (text in inputs$sas_sources) {
  st <- bs_split_statements(text)
  out$statements[[length(out$statements) + 1L]] <- lapply(seq_along(st$stmt), function(i) list(st$line[i], st$stmt[i]))
  d <- bs_new_deps("p.sas", "/s/p.sas")
  librefs <- bs_parse_source(text, d, c(SHARED = "/shared"))
  res <- deps_out(d)
  keys <- bs_sort_str(names(librefs))
  res$librefs <- lapply(keys, function(k) list(k, unname(librefs[[k]])))
  out$sources[[length(out$sources) + 1L]] <- res
}
for (lines in inputs$sas_logs) {
  lines <- lines_of(lines)
  d <- bs_new_deps("p.sas", "/s/p.sas")
  bs_parse_log(paste(lines, collapse = "\n"), d)
  out$logs[[length(out$logs) + 1L]] <- deps_out(d)
  out$analyses[[length(out$analyses) + 1L]] <- analysis_out(bs_log_analyse(lines))
}
for (item in inputs$code_sources) {
  d <- bs_new_deps("p", "/s/p")
  bs_parse_code_io(item$text, d, item$language)
  out$code_sources[[length(out$code_sources) + 1L]] <- deps_out(d)
}
for (item in inputs$code_logs) {
  lines <- lines_of(item$lines)
  d <- bs_new_deps("p", "/s/p")
  bs_parse_code_log(paste(lines, collapse = "\n"), d)
  out$code_logs[[length(out$code_logs) + 1L]] <- deps_out(d)
  out$code_results[[length(out$code_results) + 1L]] <- analysis_out(bs_code_log_result(lines, item$language))
}
target <- file.path(here, "tests", "parity", "engine-corpus.json")
bs_write_text(target, bs_to_json(list(inputs = inputs, outputs = out)))
cat("wrote ", target, "\n", sep = "")
