# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# store.R (Python test_launcher.py corrupt-JSON case, store parts of test_api.py).

test_that("a busy or half-written JSON file is read again and never set aside", {
  path <- file.path(bs_tmpdir(), "busy.json")
  bs_write_json(path, list(a = 1L))
  env <- environment(bs_read_json)
  original <- env$bs_read_text
  withr::defer(assign("bs_read_text", original, envir = env))
  calls <- 0L
  assign("bs_read_text", function(...) {
    calls <<- calls + 1L
    if (calls == 1L) stop("cannot open the connection")
    if (calls == 2L) return("{\"a\"")
    original(...)
  }, envir = env)
  expect_identical(bs_read_json(path, NULL), list(a = 1L))
  expect_identical(calls, 3L)
  assign("bs_read_text", function(...) stop("cannot open the connection"), envir = env)
  expect_identical(bs_read_json(path, "default"), "default")
  expect_true(file.exists(path))
})

test_that("a corrupt JSON file is set aside and the default returned", {
  tmp <- bs_tmpdir()
  path <- file.path(tmp, "settings.json")
  bs_write_text(path, "{not json")
  expect_identical(bs_read_json(path, list(ok = 1L)), list(ok = 1L))
  expect_true(any(startsWith(list.files(tmp), "settings.json.corrupt-")))
  expect_identical(bs_read_json(file.path(tmp, "missing.json"), "default"), "default")
})

test_that("atomic writes leave no temp files and replace in place", {
  tmp <- bs_tmpdir()
  path <- file.path(tmp, "deep", "x.json")
  bs_write_json(path, list(a = 1L))
  bs_write_json(path, list(a = 2L, b = bs_arr("one")))
  expect_identical(list.files(dirname(path)), "x.json")
  expect_identical(bs_from_json(bs_read_text(path)), list(a = 2L, b = list("one")))
})

test_that("settings keep known keys only and clamp maxWorkers to 1-16", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = NA))
  out <- bs_save_settings(list(maxWorkers = 40L, unknown = 1L, sasOptions = "-memsize 4G"))
  expect_identical(out$maxWorkers, 16L)
  expect_null(out$unknown)
  expect_identical(names(out), names(BS_DEFAULT_SETTINGS))
  expect_identical(bs_save_settings(list(maxWorkers = "0"))$maxWorkers, 1L)
  withr::local_envvar(c(BATCH_STUDIO_SAS_CMD = "/opt/sas/sas"))
  expect_identical(bs_load_settings()$sasExecutable, "/opt/sas/sas")
})

test_that("settings reject invalid values without writing", {
  ctx <- bs_test_ctx()
  bs_save_settings(list(timeoutMinutes = 2))
  path <- file.path(bs_data_dir(), "settings.json")
  before <- bs_read_text(path)
  for (value in list("soon", -1, TRUE)) {
    expect_error(bs_save_settings(list(maxWorkers = 4, timeoutMinutes = value)),
                 "Timeout must be 0 or more minutes")
    expect_identical(bs_read_text(path), before)
  }
  reply <- bs_call(ctx, "POST", "/api/config/settings", list(timeoutMinutes = "soon"))
  expect_identical(reply$status, 400L)
  expect_identical(reply$body$error, "Timeout must be 0 or more minutes")
  expect_identical(bs_read_text(path), before)
  expect_error(bs_save_settings(list(sasExecutable = 4)), "sasExecutable must be text")
  expect_identical(bs_read_text(path), before)
  expect_equal(bs_save_settings(list(timeoutMinutes = "5"))$timeoutMinutes, 5)
  expect_equal(bs_read_json(path, list())$timeoutMinutes, 5)
})

test_that("recent studies are de-duplicated, newest first, capped at 20", {
  bs_test_ctx()
  for (i in 1:25) bs_remember_study(sprintf("/s/study%02d", i))
  bs_remember_study("/s/study03")
  rows <- bs_recent_studies()
  expect_length(rows, 20L)
  expect_identical(rows[[1]]$root, "/s/study03")
  expect_identical(rows[[1]]$name, "study03")
  expect_identical(sum(vapply(rows, function(r) r$root == "/s/study03", logical(1))), 1L)
})

test_that("study maps lower-case their keys", {
  root <- bs_tmpdir()
  bs_write_json(bs_study_file(root, "classes.json"), list(`ADSL.sas` = "tlf", `x.SAS` = "other"))
  expect_identical(bs_load_study_map(root, "classes.json"), list(adsl.sas = "tlf", x.sas = "other"))
})

test_that("Python path helpers: normpath, relpath, parent, with_suffix", {
  expect_identical(bs_normpath("/a/./b/../c//d/", windows = FALSE), "/a/c/d")
  expect_identical(bs_normpath("//srv/x/../y", windows = FALSE), "//srv/y")
  expect_identical(bs_normpath("///a", windows = FALSE), "/a")
  expect_identical(bs_normpath("C:/Studies/../X\\y\\", windows = TRUE), "C:\\X\\y")
  expect_identical(bs_normpath("\\\\server\\share\\a\\..\\b", windows = TRUE), "\\\\server\\share\\b")
  expect_identical(bs_relpath("/r/pgm/adam", "/r", windows = FALSE), "pgm/adam")
  expect_identical(bs_relpath("/r", "/r", windows = FALSE), ".")
  expect_identical(bs_path_parent("/r/pgm/adam/adsl.sas", windows = FALSE), "/r/pgm/adam")
  expect_identical(bs_path_parent("/", windows = FALSE), "/")
  expect_identical(bs_with_suffix("/r/a.b.sas", ".log", windows = FALSE), "/r/a.b.log")
  expect_identical(bs_shlex_split("'/usr/bin/python 3' x\\ y \"a \\\"b\\\"\"", posix = TRUE), c("/usr/bin/python 3", "x y", "a \"b\""))
  expect_identical(bs_shlex_split("\"C:\\Program Files\\sas.exe\" -x", posix = FALSE), c("\"C:\\Program Files\\sas.exe\"", "-x"))
  expect_identical(bs_shlex_quote("/a b/it's"), "'/a b/it'\"'\"'s'")
  expect_identical(bs_list2cmdline(c("C:\\Program Files\\x.exe", "a\"b", "", "c\\\\")), "\"C:\\Program Files\\x.exe\" a\\\"b \"\" c\\\\")
})

test_that("R and Python settings persist and respect interpreter overrides", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = NA, BATCH_STUDIO_PYTHON_CMD = NA))
  expect_identical(bs_load_settings()$rExecutable, bs_detect_rscript())
  expect_identical(bs_load_settings()$pythonExecutable, bs_detect_python())
  bs_save_settings(list(rOptions = "--vanilla", pythonOptions = "-O"))
  expect_identical(bs_load_settings()$rOptions, "--vanilla")
  expect_identical(bs_load_settings()$pythonOptions, "-O")
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = "/opt/Rscript", BATCH_STUDIO_PYTHON_CMD = "/opt/python3"))
  expect_identical(bs_load_settings()$rExecutable, "/opt/Rscript")
  expect_identical(bs_load_settings()$pythonExecutable, "/opt/python3")
})

test_that("study language defaults safely and validates saved values", {
  root <- bs_tmpdir()
  expect_identical(bs_study_language(root), "sas")
  bs_save_study_language(root, "r")
  expect_identical(bs_study_language(root), "r")
  expect_error(bs_save_study_language(root, "cobol"), "language")
  for (value in list(list(language = "cobol"), list(language = list("r", "sas")), list(), "r")) {
    bs_write_json(bs_study_file(root, "language.json"), value)
    expect_identical(bs_study_language(root), "sas")
  }
})

test_that("Rscript defaults use the running installation and preserve saved options", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = NA))
  expected <- bs_default_rscript()
  if (grepl("(*UCP)\\s", expected, perl = TRUE)) expected <- paste0('"', expected, '"')
  expect_identical(bs_load_settings()$rExecutable, expected)
  expect_identical(bs_load_settings()$rOptions, bs_default_r_options(as.character(getRversion())))
  expect_identical(bs_detect_rscript(bin = "/nonexistent", which = "/usr/bin/Rscript"), "/usr/bin/Rscript")
  expect_identical(bs_detect_rscript(bin = "/nonexistent", which = ""), "Rscript")
  bin <- file.path(bs_tmpdir(), "R with spaces", "bin")
  dir.create(bin, recursive = TRUE)
  executable <- file.path(bin, if (bs_is_windows()) "Rscript.exe" else "Rscript")
  file.create(executable)
  detected <- bs_detect_rscript(bin = bin, which = "")
  expect_identical(detected, paste0('"', executable, '"'))
  expect_length(bs_split_command(detected), 1L)
  expect_identical(gsub('^"|"$', "", bs_split_command(detected), perl = TRUE), executable)
  for (old in c("", "Rscript")) {
    bs_save_settings(list(rExecutable = old, rOptions = ""))
    expect_identical(bs_load_settings()$rExecutable, expected)
    expect_identical(bs_load_settings()$rOptions, bs_default_r_options(as.character(getRversion())))
  }
  bs_save_settings(list(rExecutable = "/opt/R/bin/Rscript", rOptions = "--vanilla"))
  expect_identical(bs_load_settings()$rExecutable, "/opt/R/bin/Rscript")
  expect_identical(bs_load_settings()$rOptions, "--vanilla")
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = "/x/Rscript"))
  expect_identical(bs_load_settings()$rExecutable, "/x/Rscript")
})


test_that("detected R info is returned by GET but is never saved", {
  ctx <- bs_test_ctx()
  reply <- bs_call(ctx, "GET", "/api/config/settings")
  expect_identical(reply$status, 200L)
  expect_identical(reply$body$rInfo, bs_r_info())
  expect_true(reply$body$rInfo$found)
  bs_call(ctx, "POST", "/api/config/settings", list(rInfo = list(version = "fake")))
  stored <- bs_read_json(file.path(bs_data_dir(), "settings.json"), list())
  expect_null(stored$rInfo)
  expect_identical(names(stored), names(BS_DEFAULT_SETTINGS))
})

test_that("Windows Python detection skips Store placeholders and uses the launcher", {
  alias <- "C:\\Users\\sample\\AppData\\Local\\Microsoft\\WINDOWSAPPS\\python3.EXE"
  launcher <- "C:\\Windows\\py.exe"
  path <- "C:\\Installed Python\\python.exe"
  run <- function(command, args, timeout, error_on_status) {
    expect_identical(command, launcher)
    expect_identical(args, c("-3", "-c", "import sys; print(sys.executable)"))
    expect_equal(timeout, 5)
    expect_false(error_on_status)
    list(status = 0L, stdout = paste0(path, "\n"))
  }
  expect_identical(bs_detect_python(alias, alias, windows = TRUE, launcher = launcher, run = run), paste0('"', path, '"'))
  expect_identical(bs_detect_python("/usr/bin/python3", "/opt/python", windows = FALSE), "/usr/bin/python3")
})

test_that("Python detection defaults, quoting, and overrides match R settings behaviour", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_PYTHON_CMD = NA))
  expect_identical(bs_detect_python("/usr/bin/python3", ""), "/usr/bin/python3")
  expect_identical(bs_detect_python("/usr/bin/python3", "/other/python"), "/usr/bin/python3")
  expect_identical(bs_detect_python("", "/opt/py/bin/python"), "/opt/py/bin/python")
  expect_identical(bs_detect_python("", "", windows = FALSE), "python3")
  detected <- bs_detect_python("/opt/Python with spaces/python3", "")
  expect_identical(detected, '"/opt/Python with spaces/python3"')
  expect_length(bs_split_command(detected), 1L)
  expect_identical(gsub('^"|"$', "", bs_split_command(detected), perl = TRUE), "/opt/Python with spaces/python3")
  expect_identical(bs_load_settings()$pythonOptions, bs_default_python_options(bs_python_version(bs_detect_python())))
  expect_identical(bs_load_settings()$pythonExecutable, bs_detect_python())
  for (old in c("", "python3")) {
    bs_save_settings(list(pythonExecutable = old, pythonOptions = ""))
    expect_identical(bs_load_settings()$pythonExecutable, bs_detect_python())
    expect_identical(bs_load_settings()$pythonOptions, bs_default_python_options(bs_python_version(bs_detect_python())))
  }
  bs_save_settings(list(pythonExecutable = "/opt/conda/bin/python", pythonOptions = "-O"))
  expect_identical(bs_load_settings()$pythonExecutable, "/opt/conda/bin/python")
  expect_identical(bs_load_settings()$pythonOptions, "-O")
  withr::local_envvar(c(BATCH_STUDIO_PYTHON_CMD = "/x/python"))
  expect_identical(bs_load_settings()$pythonExecutable, "/x/python")
})

test_that("Python info is response-only and does not alter Python engine selection", {
  ctx <- bs_test_ctx()
  reply <- bs_call(ctx, "GET", "/api/config/settings")
  expect_identical(reply$status, 200L)
  expect_identical(reply$body$pyInfo, bs_python_info())
  expect_identical(bs_python_info()$found, file.exists(sub('^"(.*)"$', "\\1", bs_detect_python(), perl = TRUE)))
  saved <- bs_save_settings(list(pyInfo = list(python = "fake")))
  expect_null(saved$pyInfo)
  expect_null(bs_read_json(file.path(bs_data_dir(), "settings.json"), list())$pyInfo)
  withr::local_options(batch_studio.python = "/custom/engine/python")
  expect_identical(bs_load_config()$python, "/custom/engine/python")
})

test_that("Python version parsing and option tiers support older interpreters", {
  for (version in c("3.11.4", "3.6.15", "2.7.18", "3.7")) {
    expect_identical(bs_parse_python_version(paste0("Python ", version, "\n")), version)
  }
  expect_identical(bs_parse_python_version("garbage"), "")
  modern <- "-u -X dev -W always -X tracemalloc=25"
  middle <- "-u -W always -X tracemalloc=25"
  expect_identical(bs_default_python_options("3.11.4"), modern)
  expect_identical(bs_default_python_options("3.7.0"), modern)
  expect_identical(bs_default_python_options("3.6.15"), middle)
  expect_identical(bs_default_python_options("3.4.0"), middle)
  expect_identical(bs_default_python_options("3.3.7"), "-u -W always")
  expect_identical(bs_default_python_options("2.7.18"), "-u -W always")
  expect_identical(bs_default_python_options(""), middle)
})

test_that("Python version probing reads both streams and caches success and failure per path", {
  calls <- 0L
  exe <- file.path(bs_tmpdir(), "Python with spaces", "python")
  fake <- function(command, args, timeout, error_on_status) {
    calls <<- calls + 1L
    expect_identical(command, exe)
    expect_identical(args, "--version")
    expect_identical(timeout, 5)
    expect_false(error_on_status)
    list(stdout = "", stderr = "Python 2.7.18\n")
  }
  expect_identical(bs_python_version(paste0('"', exe, '"'), run = fake), "2.7.18")
  expect_identical(bs_python_version(exe, run = fake), "2.7.18")
  expect_identical(calls, 1L)
  other <- file.path(bs_tmpdir(), "python")
  expect_identical(bs_python_version(other, run = function(...) list(stdout = "Python 3.11.4", stderr = "")), "3.11.4")
  failed <- file.path(bs_tmpdir(), "missing-python")
  errors <- 0L
  fail <- function(...) { errors <<- errors + 1L; stop("timed out") }
  expect_identical(bs_python_version(failed, run = fail), "")
  expect_identical(bs_python_version(failed, run = fail), "")
  expect_identical(errors, 1L)
})

test_that("fresh Python options follow the executable version and saved choices stay intact", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_PYTHON_CMD = NA))
  env <- environment(bs_load_settings)
  original <- env$bs_python_version
  seen <- character(0)
  assign("bs_python_version", function(exe, ...) { seen <<- c(seen, exe); "3.6.15" }, envir = env)
  withr::defer(assign("bs_python_version", original, envir = env))
  expect_true("pythonOptions" %in% names(BS_DEFAULT_SETTINGS))
  expect_null(BS_DEFAULT_SETTINGS$pythonOptions)
  expect_identical(bs_load_settings()$pythonOptions, "-u -W always -X tracemalloc=25")
  bs_write_json(file.path(bs_data_dir(), "settings.json"), list(pythonOptions = NULL))
  expect_identical(bs_load_settings()$pythonOptions, "-u -W always -X tracemalloc=25")
  withr::local_envvar(c(BATCH_STUDIO_PYTHON_CMD = '"/custom/Python with spaces/python" -E'))
  expect_identical(bs_load_settings()$pythonOptions, "-u -W always -X tracemalloc=25")
  expect_identical(tail(seen, 1L), "/custom/Python with spaces/python")
  for (value in c("-u", "-O", "  -O  ")) {
    bs_save_settings(list(pythonOptions = value))
    expect_identical(bs_load_settings()$pythonOptions, value)
  }
  info <- bs_python_info()
  expect_identical(info$version, "3.6.15")
  expect_identical(info$defaultOptions, "-u -W always -X tracemalloc=25")
})


test_that("blank Python options use version defaults and are stored as null", {
  bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_PYTHON_CMD = NA))
  env <- environment(bs_load_settings)
  original <- env$bs_python_version
  version <- "3.6.15"
  assign("bs_python_version", function(...) version, envir = env)
  withr::defer(assign("bs_python_version", original, envir = env))
  file <- file.path(bs_data_dir(), "settings.json")
  default <- "-u -W always -X tracemalloc=25"
  for (blank in c("", "   ", "\t\n")) {
    bs_save_settings(list(pythonOptions = blank))
    expect_null(bs_read_json(file, bs_obj())$pythonOptions)
    expect_identical(bs_load_settings()$pythonOptions, default)
  }
  for (blank in c("", "   ")) {
    bs_write_json(file, list(pythonOptions = blank))
    expect_identical(bs_load_settings()$pythonOptions, default)
  }
  version <- "3.11.4"
  bs_write_json(file, list(pythonOptions = ""))
  expect_identical(bs_load_settings()$pythonOptions, "-u -X dev -W always -X tracemalloc=25")
  for (value in c("-O", "  -O  ")) {
    expect_identical(bs_save_settings(list(pythonOptions = value))$pythonOptions, value)
    expect_identical(bs_load_settings()$pythonOptions, value)
  }
})


test_that("Rscript versions select compatible default options", {
  expect_identical(bs_parse_r_version("Rscript (R) version 4.3.1 (2023-06-16)"), "4.3.1")
  expect_identical(bs_parse_r_version("R scripting front-end version 3.6.3"), "3.6.3")
  expect_identical(bs_parse_r_version("junk"), "")
  expect_identical(bs_default_r_options("4.3.1"), "--verbose --no-echo")
  expect_identical(bs_default_r_options("4.0.0"), "--verbose --no-echo")
  expect_identical(bs_default_r_options("3.6.3"), "--verbose --slave")
  expect_identical(bs_default_r_options(""), "--verbose --slave")
})

test_that("Rscript probes are cached and the running R does not spawn a process", {
  calls <- 0L
  exe <- file.path(bs_tmpdir(), "R with spaces", "bin", "Rscript")
  fake <- function(command, args, timeout, error_on_status) {
    calls <<- calls + 1L
    expect_identical(command, exe)
    expect_identical(args, "--version")
    expect_identical(timeout, 5)
    expect_false(error_on_status)
    list(stdout = "", stderr = "R scripting front-end version 3.6.3")
  }
  expect_identical(bs_rscript_version(paste0('"', exe, '"'), run = fake), "3.6.3")
  expect_identical(bs_rscript_version(exe, run = fake), "3.6.3")
  expect_identical(calls, 1L)
  expect_identical(bs_rscript_version(bs_default_rscript(), run = fake), as.character(getRversion()))
  expect_identical(calls, 1L)
  failed <- file.path(bs_tmpdir(), "missing-Rscript")
  errors <- 0L
  fail <- function(...) { errors <<- errors + 1L; stop("timeout") }
  expect_message(expect_identical(bs_rscript_version(failed, run = fail), ""), "timeout")
  expect_message(expect_identical(bs_rscript_version(failed, run = fail), ""), "timeout")
  expect_identical(errors, 2L)
  expect_message(expect_identical(bs_rscript_version(failed, run = function(...) {
    list(status = 1L, stdout = "", stderr = "probe failed")
  }), ""), "exit 1.*probe failed")
  expect_identical(bs_rscript_version(failed, run = function(...) {
    list(status = 0L, stdout = "Rscript (R) version 4.6.1", stderr = "")
  }), "4.6.1")
})

test_that("R defaults follow the configured interpreter and migrate blanks and legacy defaults", {
  ctx <- bs_test_ctx()
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = NA))
  env <- environment(bs_load_settings)
  original <- env$bs_rscript_version
  version <- "4.3.1"
  seen <- character(0)
  assign("bs_rscript_version", function(exe, ...) { seen <<- c(seen, exe); version }, envir = env)
  withr::defer(assign("bs_rscript_version", original, envir = env))
  file <- file.path(bs_data_dir(), "settings.json")
  expect_null(BS_DEFAULT_SETTINGS$rOptions)
  for (value in c("", "  ", "--verbose --slave")) {
    bs_write_json(file, list(rExecutable = '"/custom/R with spaces/Rscript" --vanilla', rOptions = value))
    expect_identical(bs_load_settings()$rOptions, "--verbose --no-echo")
    expect_identical(tail(seen, 1L), "/custom/R with spaces/Rscript")
  }
  for (value in c("", "  ")) {
    bs_save_settings(list(rOptions = value))
    expect_null(bs_read_json(file, bs_obj())$rOptions)
    expect_identical(bs_load_settings()$rOptions, "--verbose --no-echo")
  }
  for (value in c("--vanilla", "  --vanilla  ")) {
    bs_save_settings(list(rOptions = value))
    expect_identical(bs_load_settings()$rOptions, value)
  }
  version <- "3.6.3"
  bs_save_settings(list(rOptions = ""))
  expect_identical(bs_load_settings()$rOptions, "--verbose --slave")
  info <- bs_call(ctx, "GET", "/api/config/settings")$body$rInfo
  expect_identical(info$rscriptVersion, "3.6.3")
  expect_identical(info$defaultOptions, "--verbose --slave")
  expect_identical(info$version, R.version.string)
  withr::local_envvar(c(BATCH_STUDIO_R_CMD = '"/override/Rscript" --quiet'))
  bs_load_settings()
  expect_identical(tail(seen, 1L), "/override/Rscript")
})

test_that("batch names are cleaned and preserved across recent-study updates", {
  bs_test_ctx()
  bs_remember_study("/s/a", "  Nightly SDTM\t")
  expect_identical(bs_recent_studies()[[1]]$name, "Nightly SDTM")
  bs_remember_study("/s/a")
  expect_identical(bs_recent_studies()[[1]]$name, "Nightly SDTM")
  expect_identical(bs_study_name("/s/a"), "Nightly SDTM")
  bs_remember_study("/s/b")
  expect_identical(bs_recent_studies()[[1]]$name, "b")
  bs_remember_study("/s/long", strrep("n", 100))
  expect_identical(nchar(bs_recent_studies()[[1]]$name), 80L)
  expect_identical(bs_study_name("/s/none"), "none")
  expect_identical(bs_clean_batch_name(" \nNight\tBatch\r "), "Night Batch")
  for (value in list(NULL, 1, list("name"), character(0), c("a", "b"), NA_character_)) {
    expect_identical(bs_clean_batch_name(value), "")
  }
  bs_remember_study("/s/a", " \t\n")
  expect_identical(bs_study_name("/s/a"), "Nightly SDTM")
})

test_that("a study can be taken off the recent list", {
  ctx <- bs_test_ctx()
  bs_remember_study("/a")
  bs_remember_study("/b")
  reply <- bs_call(ctx, "DELETE", "/api/studies?root=%2Fa")
  expect_identical(reply$status, 200L)
  expect_identical(vapply(bs_recent_studies(), `[[`, "", "root"), "/b")
  bs_forget_study("/b")
  expect_length(bs_recent_studies(), 0L)
})
