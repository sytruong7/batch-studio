# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0

test_that("the request guard checks origin and host", {
  cfg <- list(guard = "local", allowed_hosts = "batch.example.org")
  check <- function(origin = NULL, host = "127.0.0.1:8840", config = cfg) {
    bs_request_allowed(list(HTTP_HOST = host, HTTP_ORIGIN = origin), config)
  }
  expect_false(check("https://other.example"))
  expect_false(check("null"))
  expect_false(check("http://127.0.0.1:8841"))
  expect_false(check(host = "other.example"))
  expect_false(check(host = NULL))
  expect_true(check("http://127.0.0.1:8840"))
  expect_true(check())
  expect_true(check("https://batch.example.org", "batch.example.org"))
  expect_true(check("https://batch.example.org"))
  expect_true(check("http://[::1]:8840", "[::1]:8840"))
  expect_true(check("https://app.example", "internal.example", list(guard = "", allowed_hosts = character())))
  origin_only <- list(guard = "origin", allowed_hosts = character())
  expect_true(check("http://desktop.example:8840", "desktop.example:8840", origin_only))
  expect_false(check("http://other.example:8840", "desktop.example:8840", origin_only))
})

test_that("another site cannot show the app in a frame, but a host can", {
  local <- list(guard = "local", allowed_hosts = character())
  check <- function(dest, site, config = local) {
    bs_request_allowed(list(HTTP_HOST = "127.0.0.1:8840", HTTP_SEC_FETCH_DEST = dest, HTTP_SEC_FETCH_SITE = site), config)
  }
  for (dest in c("iframe", "frame", "embed", "object")) expect_false(check(dest, "cross-site"))
  expect_true(check("iframe", "same-origin"))
  expect_true(check("iframe", "same-site"))
  expect_true(check("document", "cross-site"))
  expect_true(check("iframe", "cross-site", list(guard = "", allowed_hosts = character())))
})

test_that("the page carries the same security headers as the Python edition", {
  app <- function(guard) bs_with_headers(list(httpHandler = function(req) {
    if (identical(req, "page")) shiny::httpResponse(200L, "text/html", "x", list(Kept = "1"))
  }), list(guard = guard))
  headers <- app("local")$httpHandler("page")$headers
  expect_identical(headers[["X-Content-Type-Options"]], "nosniff")
  expect_identical(headers[["X-Frame-Options"]], "SAMEORIGIN")
  expect_identical(headers$Kept, "1")
  expect_null(app("")$httpHandler("page")$headers[["X-Frame-Options"]])
  expect_null(app("local")$httpHandler("other"))
})
