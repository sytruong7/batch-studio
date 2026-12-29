# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - scheduled runs.
# Port of python/scheduler.py (recurrence fields, validation and summary
# wording from DoLoup). Every schedule carries
# nextRunAt and fires when now >= nextRunAt; missed and overlapping firings
# are recorded in its history.
#
# Firing runs on later::later inside the app process (no threads), re-armed by
# every tick and by bs_scheduler_poke() after an edit. A firing lock file
# (schedules/<hash>.<id>.<due>.firing, exclusive create) makes sure exactly one
# R process fires each due time when several serve the app.
#
# Times: like Python's datetime.now().astimezone(), a time is an instant plus
# the fixed UTC offset in force at "now" - list(epoch, off, tzname).

BS_WEEKDAYS <- c("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
BS_FULL_DAY <- c(Sun = "Sunday", Mon = "Monday", Tue = "Tuesday", Wed = "Wednesday",
                 Thu = "Thursday", Fri = "Friday", Sat = "Saturday")
BS_MONTHS <- c("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")
BS_SCHED_MAX_SLEEP <- 30
BS_SCHED_HISTORY_KEEP <- 50L

# ---------------------------------------------------------------------------
# Fixed-offset datetimes
# ---------------------------------------------------------------------------

bs_offset_seconds <- function(z) {
  sign <- if (startsWith(z, "-")) -1 else 1
  digits <- gsub("[^0-9]", "", z)
  sign * (as.numeric(substr(digits, 1, 2)) * 3600 + as.numeric(substr(digits, 3, 4)) * 60)
}

bs_local_now <- function() {
  t <- Sys.time()
  list(epoch = as.numeric(t), off = bs_offset_seconds(format(t, "%z")), tzname = format(t, "%Z"))
}

# A local wall time "YYYY-MM-DD HH:MM[:SS]" read in the process time zone.
bs_dt_local <- function(text) {
  t <- as.POSIXct(text, format = if (nchar(text) > 16) "%Y-%m-%dT%H:%M:%S" else "%Y-%m-%dT%H:%M")
  list(epoch = as.numeric(t), off = bs_offset_seconds(format(t, "%z")), tzname = format(t, "%Z"))
}

bs_dt_at <- function(day, time_value, off) {
  wall <- as.numeric(as.POSIXct(paste0(day, " ", time_value, ":00"), tz = "UTC", format = "%Y-%m-%d %H:%M:%S"))
  list(epoch = wall - off, off = off, tzname = "")
}

bs_dt_iso <- function(dt) {
  local <- floor(dt$epoch + dt$off + 1e-6)
  off <- dt$off
  sign <- if (off < 0) "-" else "+"
  off <- abs(off)
  paste0(format(as.POSIXct(local, origin = "1970-01-01", tz = "UTC"), "%Y-%m-%dT%H:%M:%S"),
         sprintf("%s%02d:%02d", sign, as.integer(off %/% 3600), as.integer((off %% 3600) %/% 60)))
}

bs_dt_date <- function(dt) as.Date(floor((dt$epoch + dt$off) / 86400), origin = "1970-01-01")

# datetime.fromisoformat for the values isoformat() writes.
bs_dt_parse <- function(text) {
  m <- regmatches(text, regexec("^(\\d{4}-\\d{2}-\\d{2})[T ](\\d{2}:\\d{2}(?::\\d{2})?)(\\.\\d+)?([+-]\\d{2}:?\\d{2}|Z)?$",
                                text, perl = TRUE))[[1]]
  if (!length(m)) bs_value_error(sprintf("Invalid isoformat string: '%s'", text))
  time_value <- if (nchar(m[3]) == 5L) paste0(m[3], ":00") else m[3]
  frac <- if (nzchar(m[4])) as.numeric(m[4]) else 0
  if (!nzchar(m[5])) {
    t <- as.POSIXct(paste(m[2], time_value), format = "%Y-%m-%d %H:%M:%S")
    return(list(epoch = as.numeric(t) + frac, off = bs_offset_seconds(format(t, "%z")), tzname = ""))
  }
  off <- if (m[5] == "Z") 0 else bs_offset_seconds(m[5])
  wall <- as.numeric(as.POSIXct(paste(m[2], time_value), tz = "UTC", format = "%Y-%m-%d %H:%M:%S"))
  list(epoch = wall - off + frac, off = off, tzname = "")
}

# ---------------------------------------------------------------------------
# Wording (DoLoup, word for word)
# ---------------------------------------------------------------------------

bs_ordinal <- function(day) {
  day <- max(1L, bs_py_int(bs_or(day, 1L)))
  suffix <- if (day %% 100 >= 10 && day %% 100 <= 20) "th" else switch(as.character(day %% 10), "1" = "st", "2" = "nd", "3" = "rd", "th")
  paste0(day, suffix)
}

bs_time_label <- function(value) {
  parts <- strsplit(bs_py_str(value), ":", fixed = TRUE)[[1]]
  parts <- c(parts[1], if (length(parts) > 1L) paste(parts[-1], collapse = ":") else NULL)
  ok <- length(parts) == 2L && all(grepl("^\\s*[+-]?[0-9]+\\s*$", parts))
  if (ok) { hour <- as.integer(parts[1]); minute <- as.integer(parts[2]) } else { hour <- 2L; minute <- 0L }
  h12 <- hour %% 12
  if (h12 == 0) h12 <- 12
  sprintf("%d:%02d %s", as.integer(h12), minute, if (hour < 12) "AM" else "PM")
}

bs_join_words <- function(items) {
  if (length(items) <= 1L) return(paste(items, collapse = ""))
  if (length(items) == 2L) return(paste0(items[1], " and ", items[2]))
  paste0(paste(items[-length(items)], collapse = ", "), ", and ", items[length(items)])
}

bs_date_label <- function(value, year) {
  parts <- strsplit(value, "-", fixed = TRUE)[[1]]
  if (length(parts) != 3L || !all(grepl("^[0-9]+$", parts))) return(value)
  y <- as.integer(parts[1]); m <- as.integer(parts[2]); d <- as.integer(parts[3])
  if (year) sprintf("%s %d, %d", BS_MONTHS[m], d, y) else sprintf("%s %d", BS_MONTHS[m], d)
}

bs_sched_summary_text <- function(rec) {
  r <- if (bs_has(rec, "recurrence")) rec$recurrence else rec
  kind <- bs_or(r$type, "daily")
  when <- bs_time_label(bs_or(r$time, "02:00"))
  if (identical(kind, "weekly")) {
    days <- unlist(bs_or(r$daysOfWeek, list()))
    days <- unname(BS_FULL_DAY[days[days %in% names(BS_FULL_DAY)]])
    if (!length(days)) return("")
    base <- sprintf("Runs every %s at %s", bs_join_words(days), when)
  } else if (identical(kind, "monthly")) {
    base <- sprintf("Runs on the %s of every month at %s", bs_ordinal(bs_or(r$dayOfMonth, 1L)), when)
  } else {
    interval <- max(1L, bs_py_int(bs_or(r$interval, 1L)))
    if (interval > 1L) {
      base <- sprintf("Runs every %d days at %s", interval, when)
    } else if (bs_truthy(r$weekdaysOnly)) {
      base <- sprintf("Runs every weekday at %s", when)
    } else {
      base <- sprintf("Runs every day at %s", when)
    }
  }
  if (!bs_truthy(r$startDate)) return(base)
  base <- paste0(base, ", from ", bs_date_label(r$startDate, TRUE))
  if (bs_truthy(r$endDate)) base <- paste0(base, " to ", bs_date_label(r$endDate, TRUE))
  paste0(base, ".")
}

# ---------------------------------------------------------------------------
# Normalising and validating
# ---------------------------------------------------------------------------

bs_parse_date <- function(value, field, default) {
  raw <- bs_strip(bs_py_str(bs_or(value, "")))
  if (!nzchar(raw)) return(format(default, "%Y-%m-%d"))
  m <- regmatches(raw, regexec("^([0-9]{4})-(1[0-2]|0[1-9]|[1-9])-(3[01]|[12][0-9]|0[1-9]|[1-9]| [1-9])$", raw))[[1]]
  d <- if (length(m)) as.Date(sprintf("%s-%02d-%02d", m[2], as.integer(m[3]), as.integer(trimws(m[4]))), optional = TRUE) else NA
  if (is.na(d)) bs_value_error(sprintf("%s must be in YYYY-MM-DD format", field))
  format(d, "%Y-%m-%d")
}

bs_title3 <- function(x) {
  x <- substr(bs_strip(x), 1L, 3L)
  paste0(toupper(substr(x, 1L, 1L)), tolower(substr(x, 2L, 3L)))
}

# Validate a schedule from the UI. Errors carry DoLoup's messages.
bs_sched_normalize <- function(payload, now = NULL, existing = NULL) {
  now <- if (is.null(now)) bs_local_now() else now
  payload <- if (bs_is_obj(payload)) payload else list()
  rec_in <- if (bs_is_obj(bs_get(payload, "recurrence"))) payload$recurrence else payload
  kind <- tolower(bs_py_str(bs_or(bs_get(rec_in, "type"), bs_or(bs_get(rec_in, "scheduleType"), "daily"))))
  if (!kind %in% c("daily", "weekly", "monthly")) kind <- "daily"
  tm <- regmatches(bs_strip(bs_py_str(bs_or(bs_get(rec_in, "time"), "02:00"))),
                   regexec("^([0-9]{1,2}):([0-9]{2})$", bs_strip(bs_py_str(bs_or(bs_get(rec_in, "time"), "02:00")))))[[1]]
  if (!length(tm)) bs_value_error("time must be in HH:MM format")
  hour <- as.integer(tm[2]); minute <- as.integer(tm[3])
  if (hour > 23L || minute > 59L) bs_value_error("time must be a valid 24-hour time")
  time_value <- sprintf("%02d:%02d", hour, minute)
  interval <- max(1L, bs_py_int(bs_or(bs_get(rec_in, "interval"), 1L)))
  days_in <- vapply(bs_or(bs_get(rec_in, "daysOfWeek"), list()), function(d) bs_title3(bs_py_str(d)), character(1))
  days <- BS_WEEKDAYS[BS_WEEKDAYS %in% days_in]
  if (kind == "weekly" && !length(days)) bs_value_error("At least one day of week must be selected for a weekly schedule")
  today <- bs_dt_date(now)
  start <- bs_parse_date(bs_get(rec_in, "startDate"), "startDate", today)
  raw_end <- bs_strip(bs_py_str(bs_or(bs_get(rec_in, "endDate"), "")))
  end <- if (nzchar(raw_end)) bs_parse_date(raw_end, "endDate", today) else ""
  start_dt <- bs_dt_at(start, time_value, now$off)
  old <- if (is.list(existing)) bs_or(existing$recurrence, list()) else list()
  if (!identical(start, bs_get(old, "startDate")) || !identical(time_value, bs_get(old, "time"))) {
    if (start_dt$epoch <= now$epoch) bs_value_error("Start Date and Time must be after the current date and time")
  }
  if (nzchar(end)) {
    end_dt <- bs_dt_at(end, time_value, now$off)
    if (end_dt$epoch <= now$epoch) bs_value_error("End Date and Time must be after the current date and time")
    if (end_dt$epoch <= start_dt$epoch) bs_value_error("End Date must be after Start Date")
  }

  selection <- if (bs_is_obj(bs_get(payload, "selection"))) payload$selection else list()
  sel_mode <- bs_or(bs_get(selection, "mode"), if (bs_truthy(bs_get(payload, "programs"))) "programs" else "classes")
  if (!is.character(sel_mode) || !sel_mode %in% c("programs", "classes", "stale")) {
    bs_value_error("selection.mode must be programs, classes or stale")
  }
  programs <- vapply(bs_or(bs_get(selection, "programs"), bs_or(bs_get(payload, "programs"), list())), bs_py_str, character(1))
  classes <- tolower(vapply(bs_or(bs_get(selection, "classes"), list()), bs_py_str, character(1)))
  if (sel_mode == "programs" && !length(programs)) bs_value_error("Select at least one program for this schedule")
  if (sel_mode == "classes" && !length(classes)) bs_value_error("Select at least one class for this schedule")
  root <- bs_py_str(bs_or(bs_get(payload, "studyRoot"), bs_or(bs_get(existing, "studyRoot"), "")))
  if (!nzchar(root)) bs_value_error("studyRoot is required")
  options <- if (is.list(bs_get(payload, "options"))) payload$options else list()
  recurrence <- list(
    type = kind, interval = interval,
    weekdaysOnly = if (kind == "daily" && interval == 1L) bs_truthy(bs_get(rec_in, "weekdaysOnly")) else FALSE,
    daysOfWeek = if (kind == "weekly") bs_arr(days) else list(),
    dayOfMonth = if (kind == "monthly") max(1L, min(28L, bs_py_int(bs_or(bs_get(rec_in, "dayOfMonth"), 1L)))) else 1L,
    time = time_value, startDate = start, endDate = end,
    timezone = bs_py_str(bs_or(bs_get(rec_in, "timezone"), bs_or(now$tzname, "")))
  )
  missed <- bs_get(payload, "missedRunPolicy")
  rec <- list(
    id = bs_or(bs_get(existing, "id"), bs_or(bs_get(payload, "id"), paste0("s-", bs_hex(8)))),
    name = { nm <- bs_strip(bs_py_str(bs_or(bs_get(payload, "name"), ""))); if (nzchar(nm)) nm else "Scheduled run" },
    enabled = bs_truthy(if (bs_has(payload, "enabled")) payload$enabled else TRUE),
    studyRoot = root,
    recurrence = recurrence,
    selection = list(mode = sel_mode, programs = bs_arr(programs), classes = bs_arr(classes),
                     includeUpstream = bs_truthy(bs_get(selection, "includeUpstream")),
                     replanAtRun = bs_truthy(if (bs_has(selection, "replanAtRun")) selection$replanAtRun else TRUE)),
    options = list(executionMode = bs_or(bs_get(options, "executionMode"), "sequential"),
                   maxWorkers = bs_py_int(bs_or(bs_get(options, "maxWorkers"), 2L)),
                   failurePolicy = bs_or(bs_get(options, "failurePolicy"), "skip-dependents"),
                   productionOnly = bs_truthy(bs_get(options, "productionOnly"))),
    missedRunPolicy = if (is.character(missed) && length(missed) == 1L && missed %in% c("skip", "run-once")) missed else "skip",
    createdAt = bs_or(bs_get(existing, "createdAt"), bs_dt_iso(now)),
    user = bs_or(bs_get(payload, "user"), bs_or(bs_get(existing, "user"), bs_obj())),
    lastRunAt = if (bs_has(existing, "lastRunAt")) existing$lastRunAt else "",
    lastRunId = if (bs_has(existing, "lastRunId")) existing$lastRunId else "",
    history = if (bs_has(existing, "history")) existing$history else list()
  )
  rec$summaryText <- bs_sched_summary_text(rec)
  nxt <- bs_sched_next_fire(rec, now)
  rec$nextRunAt <- if (is.null(nxt)) "" else bs_dt_iso(nxt)
  rec
}

# ---------------------------------------------------------------------------
# Next fire time
# ---------------------------------------------------------------------------

bs_day_matches <- function(r, day, start) {
  if (identical(r$type, "weekly")) {
    wd <- as.POSIXlt(day)$wday
    return(BS_WEEKDAYS[wd + 1L] %in% unlist(r$daysOfWeek))
  }
  if (identical(r$type, "monthly")) return(as.integer(format(day, "%d")) == as.integer(r$dayOfMonth))
  if (bs_truthy(r$weekdaysOnly) && as.POSIXlt(day)$wday %in% c(0L, 6L)) return(FALSE)
  interval <- max(1L, as.integer(bs_or(r$interval, 1L)))
  as.integer(day - start) %% interval == 0L
}

# The first fire time strictly after `after`, or NULL past the end date.
bs_sched_next_fire <- function(rec, after) {
  r <- rec$recurrence
  start <- as.Date(r$startDate)
  day <- max(start, bs_dt_date(after))
  end <- if (bs_truthy(r$endDate)) as.Date(r$endDate) else {
    min(as.Date("9999-12-31"), day + max(366, as.numeric(bs_or(r$interval, 1L)) + 1) - 1)
  }
  while (day <= end) {
    candidate <- bs_dt_at(format(day, "%Y-%m-%d"), r$time, after$off)
    if (candidate$epoch > after$epoch && bs_day_matches(r, day, start)) return(candidate)
    day <- day + 1
  }
  NULL
}

# ---------------------------------------------------------------------------
# Storage (same files as the Python edition)
# ---------------------------------------------------------------------------

bs_sched_all_files <- function() {
  folder <- file.path(bs_data_dir(), "schedules")
  if (!dir.exists(folder)) return(character(0))
  files <- list.files(folder, pattern = "\\.json$", full.names = TRUE)
  files[order(basename(files), method = "radix")]
}

bs_sched_list <- function(root = NULL) {
  files <- if (!is.null(root) && nzchar(root)) bs_schedules_file(root) else bs_sched_all_files()
  out <- list()
  for (path in files) {
    data <- bs_read_json(path, list(schedules = list()))
    if (bs_is_obj(data)) out <- c(out, bs_or(data$schedules, list()))
  }
  out
}

bs_sched_save_root <- function(root, schedules) {
  bs_write_json(bs_schedules_file(root), list(schedules = schedules))
}

bs_sched_get <- function(schedule_id) {
  for (s in bs_sched_list()) if (identical(s$id, schedule_id)) return(s)
  NULL
}

bs_sched_save <- function(payload, now = NULL) {
  existing <- if (bs_truthy(bs_get(payload, "id"))) bs_sched_get(payload$id) else NULL
  rec <- bs_sched_normalize(payload, now, existing)
  rows <- Filter(function(s) !identical(s$id, rec$id), bs_sched_list(rec$studyRoot))
  bs_sched_save_root(rec$studyRoot, c(rows, list(rec)))
  rec
}

bs_sched_delete <- function(schedule_id) {
  rec <- bs_sched_get(schedule_id)
  if (is.null(rec)) return(FALSE)
  bs_sched_save_root(rec$studyRoot, Filter(function(s) !identical(s$id, schedule_id), bs_sched_list(rec$studyRoot)))
  TRUE
}

bs_sched_replace <- function(rec) {
  rows <- lapply(bs_sched_list(rec$studyRoot), function(s) if (identical(s$id, rec$id)) rec else s)
  bs_sched_save_root(rec$studyRoot, rows)
}

bs_sched_set_enabled <- function(schedule_id, enabled, now = NULL) {
  rec <- bs_sched_get(schedule_id)
  if (is.null(rec)) return(NULL)
  rec$enabled <- isTRUE(enabled)
  nxt <- if (isTRUE(enabled)) bs_sched_next_fire(rec, if (is.null(now)) bs_local_now() else now) else NULL
  rec$nextRunAt <- if (is.null(nxt)) "" else bs_dt_iso(nxt)
  bs_sched_replace(rec)
  rec
}

bs_sched_log <- function(rec, at, result, run_id = "", detail = "") {
  entry <- list(at = bs_dt_iso(at), result = result)
  if (nzchar(run_id)) entry$runId <- run_id
  if (nzchar(detail)) entry$detail <- detail
  history <- c(list(entry), bs_or(rec$history, list()))
  rec$history <- history[seq_len(min(length(history), BS_SCHED_HISTORY_KEEP))]
  rec
}

# ---------------------------------------------------------------------------
# Firing
# ---------------------------------------------------------------------------

bs_sched_firing_path <- function(rec, due) {
  stamp <- gsub("[^0-9A-Za-z]", "", due)
  file.path(bs_data_dir(), "schedules",
            sprintf("%s.%s.%s.firing", bs_study_hash(rec$studyRoot), rec$id, stamp))
}

# Remove firing locks older than a day.
bs_sched_clean_firing <- function() {
  folder <- file.path(bs_data_dir(), "schedules")
  if (!dir.exists(folder)) return(invisible())
  locks <- list.files(folder, pattern = "\\.firing$", full.names = TRUE)
  if (length(locks)) {
    age <- as.numeric(Sys.time()) - as.numeric(file.info(locks)$mtime)
    unlink(locks[!is.na(age) & age > 86400])
  }
  invisible()
}

# Fire one schedule (the start function must return a run id or raise).
# Returns the updated record, or NULL when another process holds the firing lock.
bs_sched_fire <- function(ctx, rec, now, start_fn = NULL) {
  due <- bs_or(rec$nextRunAt, "")
  if (nzchar(due) && !bs_exclusive_create(bs_sched_firing_path(rec, due), bs_dt_iso(now))) return(NULL)
  start_fn <- if (is.null(start_fn)) function(r) bs_scheduled_start(ctx, r) else start_fn
  out <- tryCatch(list(ok = TRUE, run_id = start_fn(rec)), error = function(e) list(ok = FALSE, err = e))
  if (out$ok) {
    rec <- bs_sched_log(rec, now, "started", out$run_id)
    rec$lastRunId <- out$run_id
  } else {
    active <- bs_or(out$err$active_id, "")
    rec <- bs_sched_log(rec, now, if (nzchar(active)) "skipped-overlap" else "failed", active,
                        substr(conditionMessage(out$err), 1L, 200L))
  }
  rec$lastRunAt <- bs_dt_iso(now)
  nxt <- bs_sched_next_fire(rec, now)
  rec$nextRunAt <- if (is.null(nxt)) "" else bs_dt_iso(nxt)
  rec
}

bs_sched_due <- function(rec, now) {
  due <- bs_or(rec$nextRunAt, "")
  bs_truthy(rec$enabled) && nzchar(due) && bs_dt_parse(due)$epoch <= now$epoch
}

# Record missed firings; run once when the schedule asks for it.
bs_scheduler_startup <- function(ctx, start_fn = NULL) {
  now <- ctx$clock()
  changed <- list()
  for (rec in bs_sched_list()) {
    if (!bs_sched_due(rec, now)) next
    rec <- bs_sched_log(rec, now, "missed", detail = paste0("was due ", rec$nextRunAt))
    if (identical(rec$missedRunPolicy, "run-once")) {
      fired <- bs_sched_fire(ctx, rec, now, start_fn)
      if (is.null(fired)) next
      rec <- fired
    } else {
      nxt <- bs_sched_next_fire(rec, now)
      rec$nextRunAt <- if (is.null(nxt)) "" else bs_dt_iso(nxt)
    }
    bs_sched_replace(rec)
    changed[[length(changed) + 1L]] <- rec
  }
  changed
}

bs_scheduler_tick <- function(ctx, start_fn = NULL) {
  now <- ctx$clock()
  fired <- list()
  for (rec in bs_sched_list()) {
    if (!bs_sched_due(rec, now)) next
    updated <- bs_sched_fire(ctx, rec, now, start_fn)
    if (is.null(updated)) next
    bs_sched_replace(updated)
    fired[[length(fired) + 1L]] <- updated
  }
  bs_sched_clean_firing()
  fired
}

bs_scheduler_seconds_to_next <- function(ctx) {
  now <- ctx$clock()
  dues <- vapply(Filter(function(s) bs_truthy(s$enabled) && bs_truthy(s$nextRunAt), bs_sched_list()),
                 function(s) bs_dt_parse(s$nextRunAt)$epoch, numeric(1))
  if (!length(dues)) return(BS_SCHED_MAX_SLEEP)
  max(0, min(BS_SCHED_MAX_SLEEP, min(dues) - now$epoch))
}

bs_scheduler_arm <- function(ctx, delay) {
  if (!is.null(ctx$later)) ctx$later()
  ctx$later <- later::later(function() {
    ctx$later <- NULL
    tryCatch(bs_scheduler_tick(ctx), error = function(e) bs_log("[scheduler] ", conditionMessage(e)))
    if (isTRUE(ctx$scheduler_on)) {
      wait <- tryCatch(bs_scheduler_seconds_to_next(ctx), error = function(e) BS_SCHED_MAX_SLEEP)
      bs_scheduler_arm(ctx, if (wait > 0) wait else 0.5)
    }
  }, delay = delay)
  invisible()
}

bs_scheduler_start <- function(ctx) {
  if (isTRUE(ctx$scheduler_on)) return(invisible())
  ctx$scheduler_on <- TRUE
  for (rec in bs_sched_list()) bs_allow_root(ctx, rec$studyRoot)
  tryCatch(bs_scheduler_startup(ctx), error = function(e) bs_log("[scheduler] ", conditionMessage(e)))
  wait <- tryCatch(bs_scheduler_seconds_to_next(ctx), error = function(e) BS_SCHED_MAX_SLEEP)
  bs_scheduler_arm(ctx, if (wait > 0) wait else 0.5)
  invisible()
}

bs_scheduler_stop <- function(ctx) {
  ctx$scheduler_on <- FALSE
  if (!is.null(ctx$later)) ctx$later()
  ctx$later <- NULL
  invisible()
}

# Wake the loop after an edit: tick now, then re-arm.
bs_scheduler_poke <- function(ctx) {
  if (isTRUE(ctx$scheduler_on)) bs_scheduler_arm(ctx, 0)
  invisible()
}

# Program names to run for a schedule, replanned at run time when asked.
bs_sched_resolve_selection <- function(rec, programs, plan_fn) {
  plan <- plan_fn(programs)
  sel <- rec$selection
  if (identical(sel$mode, "programs")) {
    wanted <- unlist(sel$programs)
    names_v <- if (bs_truthy(sel$replanAtRun)) plan$order[plan$order %in% wanted] else wanted[wanted %in% names(plan$classes)]
  } else if (identical(sel$mode, "classes")) {
    cls <- vapply(plan$order, function(n) plan$classes[[n]], character(1))
    names_v <- plan$order[cls %in% unlist(sel$classes)]
  } else {
    names_v <- bs_stale_programs(plan, programs)
  }
  if (bs_truthy(sel$includeUpstream)) {
    wanted <- unique(unlist(lapply(names_v, function(n) bs_upstream(plan, n))))
    names_v <- plan$order[plan$order %in% wanted]
  }
  names_v
}

bs_default_os <- function() if (bs_is_windows()) "windows" else "linux"

# OS scheduler export (shown to the user, never installed).
#   engine r:      "<Rscript>" "<app>/bs_cli.R" run --schedule <id>
#   engine python: the Python edition's command, unchanged
#   os "connect":  a Posit Connect scheduled-document snippet (R edition only)
bs_sched_os_command <- function(rec, target_os, run_cmd, cfg = NULL) {
  r <- rec$recurrence
  hm <- strsplit(r$time, ":", fixed = TRUE)[[1]]
  if (identical(target_os, "connect")) {
    app <- if (is.null(cfg)) getwd() else cfg$app_dir
    command <- paste0(
      "Sys.setenv(BATCH_STUDIO_DATA_DIR = ", deparse(bs_data_dir()), ")\n",
      "source(", deparse(file.path(app, "bs_cli.R")), ")\n",
      "status <- bs_cli_main(c(\"run\", \"--schedule\", ", deparse(rec$id), "))")
    notes <- paste0("Publish a Quarto or R Markdown document whose single R chunk is this snippet, ",
                    "then schedule it in Posit Connect for ", bs_sched_summary_text(rec),
                    " The rendered page is the run summary. Set BATCH_STUDIO_SCHEDULER=FALSE on the app ",
                    "so the schedule does not also fire in-app.")
    return(list(command = command, notes = notes, os = target_os))
  }
  if (identical(target_os, "windows")) {
    run <- paste0(paste0("\"", run_cmd$exe, "\""), " ", paste0("\"", run_cmd$script, "\""),
                  if (length(run_cmd$extra)) paste0(" ", paste(run_cmd$extra, collapse = " ")) else "",
                  " run --schedule ", rec$id)
    if (identical(r$type, "weekly")) {
      freq <- paste0("/SC WEEKLY /D ", paste(toupper(unlist(r$daysOfWeek)), collapse = ","))
    } else if (identical(r$type, "monthly")) {
      freq <- paste0("/SC MONTHLY /D ", r$dayOfMonth)
    } else if (bs_truthy(r$weekdaysOnly)) {
      freq <- "/SC WEEKLY /D MON,TUE,WED,THU,FRI"
    } else {
      freq <- paste0("/SC DAILY /MO ", r$interval)
    }
    start <- format(as.Date(r$startDate), "%m/%d/%Y")
    end <- if (bs_truthy(r$endDate)) paste0(" /ED ", format(as.Date(r$endDate), "%m/%d/%Y")) else ""
    task_name <- gsub('(*UCP)["<>|\\\\/:*?%[:cntrl:]]', "-", rec$name, perl = TRUE)
    if (!grepl("(*UCP)[^\\s-]", task_name, perl = TRUE)) task_name <- rec$id
    command <- sprintf("schtasks /Create /TN \"Batch Studio\\%s\" /TR \"%s\" %s /ST %s /SD %s%s",
                       task_name, gsub("\"", "\\\"", run, fixed = TRUE), freq, r$time, start, end)
    notes <- "Run in a Command Prompt as the user who should own the job."
  } else {
    if (identical(r$type, "weekly")) {
      dow <- paste(match(unlist(r$daysOfWeek), BS_WEEKDAYS) - 1L, collapse = ",")
      dom <- "*"
    } else if (identical(r$type, "monthly")) {
      dow <- "*"
      dom <- as.character(r$dayOfMonth)
    } else {
      dow <- if (bs_truthy(r$weekdaysOnly)) "1-5" else "*"
      dom <- if (as.integer(r$interval) == 1L) "*" else paste0("*/", r$interval)
    }
    run <- paste0(bs_shlex_quote(run_cmd$exe), " ", bs_shlex_quote(run_cmd$script),
                  if (length(run_cmd$extra)) paste0(" ", paste(vapply(run_cmd$extra, bs_shlex_quote, character(1)), collapse = " ")) else "",
                  " run --schedule ", rec$id)
    command <- sprintf("%d %d %s * %s %s", as.integer(hm[2]), as.integer(hm[1]), dom, dow, run)
    notes <- "Add this line with `crontab -e`."
    if (bs_truthy(r$endDate)) notes <- paste0(notes, " cron has no end date: remove the line after ", r$endDate, ".")
    notes <- paste0(notes, " Every-", r$interval, "-days uses day-of-month steps in cron.")
  }
  list(command = command, notes = notes, os = target_os)
}
