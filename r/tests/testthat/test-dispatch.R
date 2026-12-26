# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# The dispatcher and bs_handle_request (including large replies).

test_that("api/version answers with the edition and engine", {
  ctx <- bs_test_ctx()
  r <- bs_call(ctx, "GET", "/api/version")
  expect_identical(r$status, 200L)
  expect_identical(r$body$edition, "r-shiny")
  expect_identical(r$body$engine, "r")
  expect_identical(r$body$version, BS_VERSION)
  expect_identical(r$body$dataDir, bs_data_dir())
})

test_that("api/version offers the bundled sample study unless server roots exclude it", {
  sample <- file.path(bs_test_app_dir, "sample")
  expect_true(dir.exists(sample))
  ctx <- bs_test_ctx()
  expect_identical(bs_call(ctx, "GET", "/api/version")$body$sampleRoot, bs_norm_root(sample))
  ctx <- bs_test_ctx(server_roots = bs_tmpdir())
  expect_identical(bs_call(ctx, "GET", "/api/version")$body$sampleRoot, "")
})

test_that("api/whoami prefers session$user", {
  ctx <- bs_test_ctx()
  r <- bs_call(ctx, "GET", "/api/whoami", session = fake_session("jdoe"))
  expect_identical(r$body$id, "jdoe")
  expect_identical(r$body$source, "session")
  r <- bs_call(ctx, "GET", "api/whoami")
  expect_identical(r$body$source, "os")
})

test_that("api/whoami reads a configured proxy header", {
  withr::local_options(list(batch_studio.user_header = NULL))
  withr::local_envvar(c(BATCH_STUDIO_USER_HEADER = "X-Remote-User"))
  ctx <- bs_test_ctx()
  whoami <- function(session) bs_call(ctx, "GET", "/api/whoami", session = session)$body
  request <- list(HTTP_X_REMOTE_USER = " jdoe ")

  who <- whoami(fake_session(request = request))
  expect_identical(who$id, "jdoe")
  expect_identical(who$source, "session")
  expect_identical(whoami(fake_session("alice", request = request))$id, "alice")
  expect_identical(whoami(fake_session(request = list(HTTP_X_OTHER = "jdoe")))$source, "os")
  expect_identical(whoami(fake_session(request = list(HTTP_X_REMOTE_USER = "  ")))$source, "os")

  Sys.unsetenv("BATCH_STUDIO_USER_HEADER")
  expect_identical(whoami(fake_session(request = request))$source, "os")
})

test_that("access-denied replies match the Python edition", {
  reply <- bs_access_denied_reply("7", "jdoe")
  expect_identical(reply$status, 403L)
  expect_identical(reply$id, "7")
  error <- "jdoe is not allowed to use Batch Studio on this server."
  expect_identical(bs_from_json(reply$json), list(
    ok = FALSE, error = error, accessDenied = TRUE, title = "Access denied",
    message = paste(error, "Ask an administrator to add you.")
  ))
})

test_that("run routes overwrite attribution before the Python engine branch", {
  ctx <- bs_test_ctx()
  ctx$engine <- "python"
  root <- bs_temp_study()
  bs_allow_root(ctx, root)
  env <- environment(bs_route_runs)
  original <- get("bs_py_run_start", envir = env)
  captured <- NULL
  assign("bs_py_run_start", function(ctx, body, session) {
    captured <<- body
    bs_reply_json(201, list(runId = "r-test"))
  }, envir = env)
  withr::defer(assign("bs_py_run_start", original, envir = env))
  reply <- bs_call(ctx, "POST", "/api/runs", list(root = root, user = list(id = "mallory")), session = fake_session("jdoe"))
  expect_identical(reply$status, 201L)
  expect_identical(captured$user$id, "jdoe")
  expect_identical(captured$user$source, "session")
})

test_that("an unknown route is 404 with the Python wording", {
  ctx <- bs_test_ctx()
  r <- bs_call(ctx, "GET", "/api/nothing")
  expect_identical(r$status, 404L)
  expect_identical(r$body, list(ok = FALSE, error = "unknown endpoint GET /api/nothing"))
})

test_that("an R error inside a handler becomes a 500 JSON reply", {
  ctx <- bs_test_ctx()
  env <- environment(bs_route_native)
  original <- env$bs_recent_studies
  assign("bs_recent_studies", function() stop("disk on fire"), envir = env)
  withr::defer(assign("bs_recent_studies", original, envir = env))
  r <- bs_call(ctx, "GET", "/api/studies")
  expect_identical(r$status, 500L)
  expect_identical(r$body$error, "disk on fire")
})

test_that("invalid JSON and non-object bodies are 400", {
  ctx <- bs_test_ctx()
  reply <- bs_handle_request(ctx, list(id = 1, method = "POST", path = "/api/scan", body = "{nope"))
  expect_identical(reply$status, 400L)
  expect_match(bs_from_json(reply$json)$error, "^Invalid JSON: ")
  reply <- bs_handle_request(ctx, list(id = 2, method = "POST", path = "/api/scan", body = "[1, 2]"))
  expect_identical(bs_from_json(reply$json)$error, "JSON body must be an object")
})

test_that("query strings follow parse_qs: last value wins, blanks dropped, + is a space", {
  q <- bs_parse_query("path=%2Fa%20b&tail=&x=1&x=2&name=a+b&flag")
  expect_identical(q, list(path = "/a b", x = "2", name = "a b"))
})

test_that("replies keep the request id; large replies go through a data object", {
  ctx <- bs_test_ctx()
  root <- file.path(bs_tmpdir(), "s")
  dir.create(root)
  bs_write_text(file.path(root, "run.sas"), "data x; run;\n")
  bs_write_text(file.path(root, "big.log"), paste0(paste(rep(strrep("x", 120), 12000), collapse = "\n"), "\n"))
  session <- fake_session()
  bs_call(ctx, "POST", "/api/scan", list(root = root))
  reply <- bs_handle_request(ctx, list(id = "big-1", method = "GET",
                                       path = paste0("/api/log?path=", utils::URLencode(file.path(root, "big.log"), reserved = TRUE)),
                                       body = NULL), session)
  expect_identical(reply$id, "big-1")
  expect_null(reply$json)
  expect_match(reply$href, "dataobj")
  obj <- session$objects[[1]]
  resp <- obj$filter(obj$data, NULL)
  expect_identical(resp$status, 200L)
  payload <- bs_from_json(resp$content)
  expect_identical(payload$lineCount, 12000L)
})

test_that("JSON shapes: one-element arrays stay arrays, empty objects stay objects, ints stay ints", {
  expect_identical(bs_to_json(list(a = bs_arr("x"), b = bs_obj(), c = 2L, d = 2, e = NULL, f = I(3L))),
                   "{\"a\": [\"x\"], \"b\": {}, \"c\": 2, \"d\": 2.0, \"e\": null, \"f\": [3]}")
  expect_identical(bs_to_json(list(0.5, 1e-5, 1e16, -0.0, NA)), "[0.5, 1e-05, 1e+16, -0.0, null]")
  expect_identical(bs_to_json(paste0("tab\there \"q\" \\ ", "\u00e9", "\001")),
                   paste0("\"tab\\there \\\"q\\\" \\\\ ", "\u00e9", "\\u0001\""))
  rows <- bs_rows(n = 1:2, t = c("a", "b"), cut = c(NA, TRUE), spans = list(NULL, list(list(0L, 1L, "SAS-01"))))
  expect_identical(bs_to_json(rows), "[{\"n\": 1, \"t\": \"a\"}, {\"n\": 2, \"t\": \"b\", \"cut\": true, \"spans\": [[0, 1, \"SAS-01\"]]}]")
})

test_that("release notes are served as Markdown by R for either engine", {
  ctx <- bs_test_ctx()
  for (engine in c("r", "python")) {
    ctx$engine <- engine
    reply <- bs_call(ctx, "GET", "/api/release-notes")
    expect_identical(reply$status, 200L)
    expect_match(reply$contentType, "^text/markdown")
    expect_match(reply$body, "## Beta 0.1", fixed = TRUE)
  }
  ctx$cfg$app_dir <- bs_tmpdir()
  missing <- bs_call(ctx, "GET", "/api/release-notes")
  expect_identical(missing$status, 404L)
  expect_identical(missing$body, list(error = "CHANGELOG.md not found"))
})

 test_that("program-info returns file metadata without changing the scan payload", {
  ctx <- bs_test_ctx()
  root <- file.path(bs_tmpdir(), "info")
  dir.create(root)
  file <- file.path(root, "dm.sas")
  bs_write_text(file, "data dm; run;\n")
  url <- paste0("/api/program-info?root=", utils::URLencode(root, reserved = TRUE))
  expect_identical(bs_call(ctx, "GET", url)$status, 403L)
  expect_identical(bs_call(ctx, "GET", "/api/program-info")$status, 400L)
  scan <- bs_call(ctx, "POST", "/api/scan", list(root = root))
  for (engine in c("r", "python")) {
    ctx$engine <- engine
    reply <- bs_call(ctx, "GET", url)
    expect_identical(reply$status, 200L)
    expect_length(reply$body$programs, length(scan$body$programs))
    p <- reply$body$programs[[1]]
    expect_identical(p$name, "dm.sas")
    expect_identical(bs_same_path(p$path), bs_same_path(file))
    expect_type(p$size, "integer")
    expect_gt(p$size, 0L)
    expect_true(nzchar(p$modifiedAt))
  }
  unlink(file)
  expect_null(bs_call(ctx, "GET", url)$body$programs[[1]]$size)
})
