# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
test_that("exit sends its reply before stopping the server or closing the session", {
  for (stop_server in c(TRUE, FALSE)) {
    session <- fake_session("exit-test")
    calls <- character(0)
    session$sendCustomMessage <- function(type, message) {
      expect_identical(type, "bs-exited")
      expect_identical(message, list(stopped = stop_server))
      calls <<- c(calls, "message")
    }
    session$onFlushed <- function(fn, once) {
      expect_true(once)
      calls <<- c(calls, "flushed")
      fn()
    }
    session$close <- function() calls <<- c(calls, "close")
    stop_app <- function() calls <<- c(calls, "stop")
    bs_exit_session(session, stop_server, stop_app = stop_app)
    expect_identical(calls, c("message", "flushed", if (stop_server) "stop" else "close"))
  }
})
