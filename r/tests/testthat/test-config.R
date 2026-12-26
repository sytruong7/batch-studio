# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Configuration and the data folder (Python test_launcher.py data-dir case).

test_that("default data dir per OS", {
  win <- bs_default_data_dir("Windows", c(LOCALAPPDATA = "C:/x"), "/home/u")
  expect_identical(basename(win), "Batch Studio")
  expect_identical(dirname(win), "C:/x")
  expect_identical(bs_default_data_dir("Darwin", c(), "/Users/u"), "/Users/u/Library/Application Support/Batch Studio")
  expect_identical(bs_default_data_dir("Linux", c(XDG_DATA_HOME = "/xdg"), "/home/u"), "/xdg/Batch Studio")
  expect_identical(bs_default_data_dir("Linux", c(XDG_DATA_HOME = "relative"), "/home/u"), "/home/u/.local/share/Batch Studio")
})

test_that("an option beats the environment, which beats the default", {
  withr::local_envvar(c(BATCH_STUDIO_ENGINE = "python"))
  withr::local_options(list(batch_studio.engine = NULL))
  expect_identical(bs_opt("engine", "r"), "python")
  withr::local_options(list(batch_studio.engine = "auto"))
  expect_identical(bs_opt("engine", "r"), "auto")
  withr::local_envvar(c(BATCH_STUDIO_ENGINE = NA))
  withr::local_options(list(batch_studio.engine = NULL))
  expect_identical(bs_opt("engine", "r"), "r")
})

test_that("server roots drop folders that do not exist", {
  keep <- bs_tmpdir()
  cfg <- bs_load_config(list(engine = "r", data_dir = file.path(keep, "data"),
                             server_roots = paste(keep, file.path(keep, "missing"), sep = .Platform$path.sep)),
                        app_dir = bs_test_app_dir)
  expect_identical(cfg$server_roots, keep)
  expect_identical(cfg$dropped_roots, file.path(keep, "missing"))
})

test_that("flags and lists parse", {
  expect_true(bs_flag("yes"))
  expect_false(bs_flag("FALSE"))
  expect_true(bs_flag(NULL, TRUE))
  expect_identical(bs_split_list("jdoe, asmith,,"), c("jdoe", "asmith"))
  expect_error(bs_load_config(list(engine = "java"), app_dir = bs_test_app_dir), "engine must be")
})

test_that("auto falls back to r when Python is missing; python fails loudly", {
  cfg <- bs_load_config(list(engine = "auto", python = "/no/such/python", data_dir = file.path(bs_tmpdir(), "d"),
                             scheduler = FALSE), app_dir = bs_test_app_dir)
  ctx <- bs_context(cfg)
  bs_engine_init(ctx)
  expect_identical(ctx$engine, "r")
  cfg$engine <- "python"
  ctx2 <- bs_context(cfg)
  expect_error(bs_engine_init(ctx2), "needs reticulate and Python")
})
