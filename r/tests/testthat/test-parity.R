# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Golden-output parity with the Python edition. The goldens in
# tests/parity were written by tools/make_parity_goldens.py; never hand-edit them.

BS_CASES <- c("xyz101", "xyz101-after-run", "cycle", "macro-and-sql", "big-log", "rewritten-log", "schedules")

for (case in BS_CASES) {
  local({
    case <- case
    test_that(paste("parity under engine r:", case), {
      skip_on_os("windows")  # The goldens hold macOS/Linux paths, quoting and SAS options.
      tmp <- bs_tmpdir()
      problems <- bs_parity_replay(case, "r", tmp)
      expect(length(problems) == 0L, paste(c("", problems), collapse = "\n"))
    })
  })
}

for (case in BS_CASES) {
  local({
    case <- case
    test_that(paste("parity under engine python:", case), {
      skip_on_os("windows")
      skip_if_not(bs_py_ok(), "reticulate or Python 3.9+ is not available")
      tmp <- bs_tmpdir()
      problems <- bs_parity_replay(case, "python", tmp)
      expect(length(problems) == 0L, paste(c("", problems), collapse = "\n"))
    })
  })
}

test_that("study_hash matches Python for every golden path", {
  golden <- jsonlite::fromJSON(file.path(BS_PARITY, "study-hash.json"), simplifyVector = FALSE)
  for (case in golden$pure) {
    expect_identical(bs_study_hash(case$path, windows = isTRUE(case$windows)), case$hash, info = case$path)
  }
})

test_that("schedule maths match Python: normalize, summary text and six next fires", {
  golden <- jsonlite::fromJSON(file.path(BS_PARITY, "schedules.json"), simplifyVector = FALSE)
  withr::local_envvar(c(TZ = golden$tz))
  for (case in golden$pure) {
    now <- bs_dt_local(case$now)
    rec <- bs_sched_normalize(case$payload, now)
    expect_identical(rec$summaryText, case$summaryText, info = case$name)
    expect_identical(rec$nextRunAt, case$nextRunAt, info = case$name)
    recurrence <- bs_from_json(bs_to_json(rec$recurrence))
    recurrence$timezone <- "<tz>"
    expect_null(bs_json_diff(recurrence, case$recurrence), info = case$name)
    fires <- character(0)
    cursor <- now
    for (i in 1:6) {
      cursor <- bs_sched_next_fire(rec, cursor)
      if (is.null(cursor)) break
      fires <- c(fires, bs_dt_iso(cursor))
    }
    expect_identical(fires, unlist(case$fires), info = case$name)
  }
})


test_that("instrumented export parity still detects command, directory and order changes", {
  original <- paste(c("#!/bin/sh", "set -u", "cd /study && sas -sysin a.sas || echo failed", "cd /study && sas -sysin b.sas || echo failed"), collapse = "\n")
  instrumented <- paste(c("#!/bin/sh", "set -u", "bs_finished=0", "cd /study && sas -sysin a.sas", "bs_exit=$?", "cd /study && sas -sysin b.sas"), collapse = "\n")
  expect_identical(bs_parity_export_contract(original), bs_parity_export_contract(instrumented))
  expect_false(identical(bs_parity_export_contract(original), bs_parity_export_contract(sub("b.sas", "c.sas", instrumented, fixed = TRUE))))
  expect_false(identical(bs_parity_export_contract(original), bs_parity_export_contract(sub("/study", "/wrong", instrumented, fixed = TRUE))))
  reversed <- paste(c("#!/bin/sh", "set -u", "cd /study && sas -sysin b.sas", "cd /study && sas -sysin a.sas"), collapse = "\n")
  expect_false(identical(bs_parity_export_contract(original), bs_parity_export_contract(reversed)))
})
