# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
test_that("Windows setup includes the Batch Studio icon", {
  icon <- file.path(bs_test_app_dir, "assets", "batch-studio.ico")
  expect_true(file.exists(icon))
  expect_gt(file.size(icon), 0)
})

test_that("Windows setup targets the R edition", {
  cmd <- file.path(bs_test_app_dir, "setup.cmd")
  ps1 <- file.path(bs_test_app_dir, "setup.ps1")
  expect_true(file.exists(cmd))
  expect_true(file.exists(ps1))
  expect_match(paste(readLines(cmd), collapse = "\n"), "%~dp0setup.ps1", fixed = TRUE)
  setup <- paste(readLines(ps1), collapse = "\n")
  for (text in c("run_batch_studio.R", "assets\\batch-studio.ico", "tools\\check_env.R", "R-core", "4.2.3")) {
    expect_match(setup, text, fixed = TRUE)
  }
  expect_false(grepl("run_batch_studio.py", setup, fixed = TRUE))
})
