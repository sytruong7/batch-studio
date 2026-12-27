# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - SAS log classification for the log viewer
# and run status. Port of python/saslog.py, adapted from DoLoup.
# Same payloads; the per-line loop is replaced by vector
# operations and only continuation stitching uses the
# head positions.

BS_LOG_MAX_LINES <- 50000L
BS_LOG_MAX_LINE_CHARS <- 10000L
BS_LOG_CACHE_MAX <- 64L
BS_LOG_SUMMARY_CACHE_MAX <- 8192L
BS_LOG_MAX_ISSUES <- 500L
BS_LOG_HEAD_BYTES <- 4096L

BS_IGNORED_WARNING_PREFIX <- "WARNING: Unable to copy SASUSER registry to WORK registry."
BS_IGNORED_ERROR_SUBSTRING <- "ERROR: Errors printed on pages"
BS_EXEMPT_ERROR_PREFIX <- "ERROR: Insufficient authorization to access"
BS_ERROR_RE <- "(*UCP)^ERROR(?::|\\s+([0-9][0-9A-Za-z-]*)(?=\\s|:|$))"
BS_ERROR_NUMERIC_RE <- "(*UCP)^ERROR\\s+([0-9][0-9A-Za-z-]*)(?=\\s|:|$)"
# Python: \s+The SAS System\s+ - the lookarounds match the same lines without backtracking.
BS_SAS_SYSTEM_RE <- "(*UCP)(?<=\\s)The SAS System(?=\\s)"
BS_STEP_BOUNDARY_RE <- "(*UCP)^(\\d+)(\\s+)\\*\\*\\*"
BS_ECHO_STEP_RE <- "(*UCP)(?i)^\\d+\\s+(?:data|proc)\\b"
BS_REAL_TIME_RE <- "(*UCP)(?i)\\breal\\s+time\\b\\s*(.+?)\\s*$"
BS_ERROR_FLAG_RE <- "(*UCP)(?i)_error_\\s*=\\s*1\\b"
BS_PUT_ERROR_RE <- "(*UCP)(?i)%put\\s+error:"
BS_RTF_OUTPUT_RE <- "(*UCP)(?i)^NOTE: Writing (?:TAGSETS\\.)?RTF Body file:\\s*(.*)$"
BS_PDF_OUTPUT_RE <- "(*UCP)(?i)^NOTE: Writing ODS PDF output to DISK:\\s+(.+)$"

# DoLoup NOTABLE_NOTE_SEARCH_STRINGS -> SAS-01..SAS-16 (order is the id)
BS_NOTABLE_NOTES <- list(
  c("uninit", "Uninitialized variable"),
  c("invalid", "Invalid argument"),
  c("mathematical operations could not", "Mathematical operation failure"),
  c("division by zero", "Division by zero"),
  c("values have been converted to", "Type conversion"),
  c("merge statement", "Merge repeat BY values"),
  c("more than one data set with repeats", "Merge repeat BY values"),
  c("observations with duplicate key values were deleted", "Duplicate key deletion"),
  c("not resolved", "Unresolved symbolic reference"),
  c("will be lost", "Precision loss on conversion"),
  c("truncated", "Truncated record"),
  c("lost card", "Lost card in input"),
  c("past the end of the line", "Past end of line"),
  c("has 0 obs", "Empty dataset \u2014 zero observations"),
  c("is empty", "Empty dataset"),
  c("no observ", "No observations")
)
BS_NOTABLE_PATTERNS <- vapply(BS_NOTABLE_NOTES, `[[`, character(1), 1)
BS_NOTABLE_LABELS <- vapply(BS_NOTABLE_NOTES, `[[`, character(1), 2)
BS_NOTABLE_IDS <- sprintf("SAS-%02d", seq_along(BS_NOTABLE_NOTES))



.bs_log_cache <- new.env(parent = emptyenv())
.bs_log_cache$entries <- list()
.bs_log_cache$counter <- c(full = 0L, incremental = 0L)
.bs_log_summary_cache <- new.env(parent = emptyenv())
.bs_log_summary_cache$entries <- new.env(hash = TRUE, parent = emptyenv())
.bs_log_summary_cache$order <- character(0)

# ---------------------------------------------------------------------------
# Line tests (vectorised)
# ---------------------------------------------------------------------------

# Python's str.isspace() / \s, split into a fast byte-mode pass for ASCII
# lines and a (*UCP) pass for lines that hold any non-ASCII character.
BS_WS <- "[ \\t\\n\\r\\x0b\\x0c\\x1c-\\x1f]"
BS_WIDE <- "[^\\x00-\\x7f]"

BS_HEAD_PREFILTER <- paste0("^(?:[0-9]+", BS_WS, "*|", BS_WS, "+)?(?:ERROR|WARNING:|NOTE:)")

bs_is_wide <- function(x) grepl(BS_WIDE, x, perl = TRUE, useBytes = TRUE)

# Lines starting with whitespace (raw[:1].isspace()).
bs_starts_space <- function(x, wide = bs_is_wide(x)) {
  out <- grepl(paste0("^", BS_WS), x, perl = TRUE, useBytes = TRUE)
  if (any(wide)) out[wide] <- grepl("(*UCP)^\\s", x[wide], perl = TRUE)
  out
}

# Whitespace-only or empty lines (not raw.strip()).
bs_is_blank <- function(x, wide = bs_is_wide(x)) {
  out <- grepl(paste0("^", BS_WS, "*$"), x, perl = TRUE, useBytes = TRUE)
  if (any(wide)) out[wide] <- !grepl("(*UCP)\\S", x[wide], perl = TRUE)
  out
}

bs_lstrip_fast <- function(x, wide = bs_is_wide(x)) {
  lead <- !wide & grepl(paste0("^", BS_WS), x, perl = TRUE, useBytes = TRUE)
  if (any(lead)) x[lead] <- sub(paste0("^", BS_WS, "+"), "", x[lead], perl = TRUE, useBytes = TRUE)
  if (any(wide)) x[wide] <- bs_lstrip(x[wide])
  x
}

# strip_number: "^\d+\s*" removed when the line starts with a digit.
bs_log_strip_number <- function(x, wide = bs_is_wide(x)) {
  x <- as.character(x)
  dig <- !wide & grepl("^[0-9]", x, perl = TRUE, useBytes = TRUE)
  if (any(dig)) x[dig] <- sub(paste0("^[0-9]+", BS_WS, "*"), "", x[dig], perl = TRUE, useBytes = TRUE)
  if (any(wide)) x[wide] <- sub("(*UCP)^\\d+\\s*", "", x[wide], perl = TRUE)
  x
}

bs_log_is_error_text <- function(text) {
  out <- startsWith(text, "ERROR")
  if (any(out)) out[out] <- grepl(BS_ERROR_RE, text[out], perl = TRUE)
  out
}

bs_log_is_error <- function(line) bs_log_is_error_text(bs_lstrip_fast(bs_log_strip_number(line)))
bs_log_is_warning <- function(line) startsWith(bs_lstrip_fast(bs_log_strip_number(line)), "WARNING:")
bs_log_is_note <- function(line) startsWith(bs_lstrip_fast(bs_log_strip_number(line)), "NOTE:")

bs_log_error_code <- function(line) {
  text <- bs_lstrip_fast(bs_log_strip_number(line))
  g <- bs_re_search(BS_ERROR_NUMERIC_RE, text)
  if (is.null(g)) NULL else g[2]
}

# list of (start0, end0, criterionId, condition) for a NOTE line; empty otherwise.
bs_notable_matches <- function(line) {
  if (!bs_log_is_note(line)) return(list())
  lower <- tolower(line)
  out <- list()
  for (k in seq_along(BS_NOTABLE_PATTERNS)) {
    p <- regexpr(BS_NOTABLE_PATTERNS[k], lower, fixed = TRUE)
    if (p > 0L) out[[length(out) + 1L]] <- list(start = p - 1L, end = p - 1L + nchar(BS_NOTABLE_PATTERNS[k]),
                                                id = BS_NOTABLE_IDS[k], condition = BS_NOTABLE_LABELS[k])
  }
  out
}

# ('ERROR'|'WARNING'|'', exemption reason) for a vector of lines.
bs_actionable_kind <- function(lines) {
  text <- bs_lstrip_fast(bs_log_strip_number(lines))
  kind <- character(length(text))
  reason <- character(length(text))
  open <- nzchar(text)
  set_reason <- function(mask, why) {
    hit <- open & mask
    reason[hit] <<- why
    open[hit] <<- FALSE
  }
  set_reason(grepl(BS_PUT_ERROR_RE, text, perl = TRUE), "%put ERROR: echo")
  set_reason(startsWith(text, BS_EXEMPT_ERROR_PREFIX), "exempt: insufficient authorization")
  set_reason(grepl(paste0("(?i)\\Q", BS_IGNORED_ERROR_SUBSTRING, "\\E"), text, perl = TRUE), "ignored: errors printed on pages")
  set_reason(startsWith(text, BS_IGNORED_WARNING_PREFIX), "ignored: SASUSER registry warning")
  has_error <- bs_log_is_error(text) | grepl(BS_ERROR_FLAG_RE, text, perl = TRUE)
  warn <- grepl("(?<!\")WARNING:", text, perl = TRUE)
  kind[open & has_error] <- "ERROR"
  kind[open & !has_error & warn] <- "WARNING"
  list(kind = kind, reason = reason)
}

# ---------------------------------------------------------------------------
# Analysis: one pass over a log, resumable after an append
# ---------------------------------------------------------------------------

bs_log_new <- function() {
  a <- new.env(parent = emptyenv())
  a$levels <- character(0)
  a$heads <- list(error = integer(0), warning = integer(0), note = integer(0))
  a$cont_head <- integer(0)
  a$cont_line <- integer(0)
  a$flagged <- integer(0)
  # notable spans, flat: line, start (0-based), end, criterion id - one row per hit
  a$sp_n <- integer(0)
  a$sp_s <- integer(0)
  a$sp_e <- integer(0)
  a$sp_id <- character(0)
  a$act <- list(ERROR = integer(0), WARNING = integer(0))
  a$exempted_n <- integer(0)
  a$exempted_reason <- character(0)
  a$rt_n <- integer(0)
  a$rt_value <- character(0)
  a$out_n <- integer(0)
  a$outputs <- list()
  a$resume <- 0L
  a
}

# Forget everything from 1-based line start+1 on.
bs_log_truncate <- function(a, start) {
  cut <- start + 1L
  a$levels <- a$levels[seq_len(start)]
  a$heads <- lapply(a$heads, function(v) v[v < cut])
  a$act <- lapply(a$act, function(v) v[v < cut])
  a$flagged <- a$flagged[a$flagged < cut]
  keep <- a$cont_head < cut
  a$cont_head <- a$cont_head[keep]
  a$cont_line <- a$cont_line[keep]
  keep <- a$sp_n < cut
  a$sp_n <- a$sp_n[keep]
  a$sp_s <- a$sp_s[keep]
  a$sp_e <- a$sp_e[keep]
  a$sp_id <- a$sp_id[keep]
  keep <- a$exempted_n < cut
  a$exempted_n <- a$exempted_n[keep]
  a$exempted_reason <- a$exempted_reason[keep]
  keep <- a$rt_n < cut
  a$rt_n <- a$rt_n[keep]
  a$rt_value <- a$rt_value[keep]
  keep <- a$out_n < cut
  a$out_n <- a$out_n[keep]
  a$outputs <- a$outputs[keep]
  invisible(a)
}

bs_log_feed <- function(a, lines, complete) {
  start <- min(a$resume, length(a$levels))
  bs_log_truncate(a, start)
  total <- length(lines)
  if (total <= start) {
    a$resume <- min(total, complete)
    return(invisible(a))
  }
  n <- seq.int(start + 1L, total)
  raw <- lines[n]
  m <- length(raw)
  wide <- bs_is_wide(raw)
  # Only lines that can be heads need their stripped text: a byte-mode
  # prefilter finds them (strip_number + lstrip, then ERROR / WARNING: / NOTE:).
  maybe <- wide | grepl(BS_HEAD_PREFILTER, raw, perl = TRUE, useBytes = TRUE)
  hidx <- which(maybe)
  text <- character(m)
  text[hidx] <- bs_lstrip_fast(bs_log_strip_number(raw[hidx], wide[hidx]), wide[hidx])
  first <- substr(text, 1L, 1L)
  kind <- character(m)
  e <- first == "E"
  if (any(e)) kind[e][bs_log_is_error_text(text[e])] <- "error"
  w <- first == "W" & !nzchar(kind)
  if (any(w)) kind[w][startsWith(text[w], "WARNING:")] <- "warning"
  nt <- first == "N" & !nzchar(kind)
  if (any(nt)) kind[nt][startsWith(text[nt], "NOTE:")] <- "note"
  is_head <- nzchar(kind)
  starts_ws <- bs_starts_space(raw, wide)
  blank <- !nzchar(raw)
  if (any(starts_ws)) blank[starts_ws] <- bs_is_blank(raw[starts_ws], wide[starts_ws])
  cand <- !is_head & (blank | starts_ws)
  breaker <- !is_head & !cand
  j <- seq_len(m)
  lh <- cummax(ifelse(is_head, j, 0L))
  lb <- cummax(ifelse(breaker, j, 0L))
  is_cont <- cand & lh > lb

  levels <- character(m)
  levels[is_head] <- kind[is_head]
  note_idx <- which(kind == "note")
  flagged_local <- integer(0)
  if (length(note_idx)) {
    lower <- tolower(raw[note_idx])
    pos <- vapply(BS_NOTABLE_PATTERNS, function(p) as.integer(regexpr(p, lower, fixed = TRUE)),
                  integer(length(note_idx)), USE.NAMES = FALSE)
    if (!is.matrix(pos)) pos <- matrix(pos, nrow = length(note_idx))
    hit <- rowSums(pos > 0L) > 0L
    levels[note_idx] <- ifelse(hit, "note_flagged", "note")
    if (any(hit)) {
      ij <- which(pos > 0L, arr.ind = TRUE)
      ij <- ij[order(ij[, 1], ij[, 2], method = "radix"), , drop = FALSE]
      p0 <- pos[ij] - 1L
      a$sp_n <- c(a$sp_n, n[note_idx[ij[, 1]]])
      a$sp_s <- c(a$sp_s, p0)
      a$sp_e <- c(a$sp_e, p0 + nchar(BS_NOTABLE_PATTERNS)[ij[, 2]])
      a$sp_id <- c(a$sp_id, BS_NOTABLE_IDS[ij[, 2]])
    }
    flagged_local <- n[note_idx[hit]]
    writing <- note_idx[startsWith(text[note_idx], "NOTE: Writing")]
    for (i in writing) {
      for (spec in list(c(BS_RTF_OUTPUT_RE, "rtf"), c(BS_PDF_OUTPUT_RE, "pdf"))) {
        g <- bs_re_search(spec[1], text[i])
        if (!is.null(g)) {
          path <- bs_strip(g[2])
          if (!nzchar(path) && n[i] < total) path <- bs_strip(bs_log_strip_number(lines[n[i] + 1L]))
          path <- bs_strip(bs_rstrip(path, ")."))
          if (nzchar(path)) {
            a$out_n <- c(a$out_n, n[i])
            a$outputs[[length(a$outputs) + 1L]] <- list(kind = spec[2], path = path, exists = bs_is_file(path))
          }
        }
      }
    }
  }
  if (any(is_cont)) levels[is_cont] <- levels[lh[is_cont]]
  plain <- !is_head & !is_cont
  if (any(plain)) {
    sys <- plain & grepl("The SAS System", raw, fixed = TRUE)
    if (any(sys)) sys[sys] <- grepl(BS_SAS_SYSTEM_RE, raw[sys], perl = TRUE)
    levels[plain] <- ifelse(sys[plain], "sas_system", "plain")
  }
  for (k in c("error", "warning", "note")) a$heads[[k]] <- c(a$heads[[k]], n[kind == k])
  real_cont <- is_cont & !blank
  if (any(real_cont)) {
    a$cont_head <- c(a$cont_head, n[lh[real_cont]])
    a$cont_line <- c(a$cont_line, n[real_cont])
  }
  a$flagged <- c(a$flagged, flagged_local)

  act_cand <- grepl("ERROR", raw, fixed = TRUE) | grepl("WARNING:", raw, fixed = TRUE)
  under <- !act_cand & grepl("_", raw, fixed = TRUE)
  if (any(under)) act_cand[under] <- grepl(BS_ERROR_FLAG_RE, raw[under], perl = TRUE)
  if (any(act_cand)) {
    ak <- bs_actionable_kind(raw[act_cand])
    nn <- n[act_cand]
    a$act$ERROR <- c(a$act$ERROR, nn[ak$kind == "ERROR"])
    a$act$WARNING <- c(a$act$WARNING, nn[ak$kind == "WARNING"])
    ex <- !nzchar(ak$kind) & nzchar(ak$reason)
    a$exempted_n <- c(a$exempted_n, nn[ex])
    a$exempted_reason <- c(a$exempted_reason, ak$reason[ex])
  }
  rt <- which(grepl("real time", raw, fixed = TRUE))
  if (length(rt)) {
    rx <- regexpr(BS_REAL_TIME_RE, raw[rt], perl = TRUE)
    ok <- rx > 0L
    if (any(ok)) {
      cs <- attr(rx, "capture.start")[ok, 1]
      cl <- attr(rx, "capture.length")[ok, 1]
      a$rt_n <- c(a$rt_n, n[rt[ok]])
      a$rt_value <- c(a$rt_value, bs_strip(substring(raw[rt[ok]], cs, cs + cl - 1L)))
    }
  }
  a$levels <- c(a$levels, levels)
  last_head_index <- if (lh[m] > lb[m]) n[lh[m]] - 1L else -1L
  resume <- if (last_head_index >= 0L) last_head_index else total
  a$resume <- as.integer(min(resume, complete))
  invisible(a)
}

# [first, last] 1-based lines around an issue (index is 0-based).
bs_log_context <- function(lines, index) {
  start <- max(0L, index - 3L)
  lo <- max(-1L, index - 30L) + 1L
  if (index >= lo) {
    js <- seq.int(index, lo)
    raw <- bs_lstrip_fast(lines[js + 1L])
    for (k in seq_along(js)) {
      g <- bs_re_search(BS_STEP_BOUNDARY_RE, raw[k])
      if ((!is.null(g) && nchar(g[3]) == 9L) || grepl(BS_ECHO_STEP_RE, raw[k], perl = TRUE)) {
        start <- js[k]
        break
      }
    }
  }
  c(as.integer(start + 1L), as.integer(min(length(lines), index + 3L)))
}

# bs_log_context for many issues at once: one vectorised pass over the
# <= 30-line windows above every issue. Returns a 2-column integer matrix.
bs_log_contexts <- function(lines, index) {
  if (!length(index)) return(matrix(integer(0), 0L, 2L))
  lo <- pmax(-1L, index - 30L) + 1L
  len <- index - lo + 1L
  owner <- rep(seq_along(index), len)
  js <- unlist(lapply(seq_along(index), function(k) seq.int(index[k], lo[k])), use.names = FALSE)
  uniq <- unique(js)
  raw <- bs_lstrip_fast(lines[uniq + 1L])
  bm <- regexpr(BS_STEP_BOUNDARY_RE, raw, perl = TRUE)
  g2 <- attr(bm, "capture.length")[, 2]
  flag <- (bm > 0L & g2 == 9L) | grepl(BS_ECHO_STEP_RE, raw, perl = TRUE)
  hit <- flag[match(js, uniq)]
  start <- pmax(0L, index - 3L)
  first_hit <- tapply(seq_along(js), owner, function(ix) { h <- ix[hit[ix]]; if (length(h)) js[h[1]] else NA_integer_ })
  found <- !is.na(first_hit)
  start[as.integer(names(first_hit))[found]] <- as.integer(first_hit[found])
  cbind(as.integer(start + 1L), as.integer(pmin(length(lines), index + 3L)))
}

bs_log_result <- function(a, lines) {
  error_heads <- a$heads$error
  warning_heads <- a$heads$warning
  act_lines <- c(a$act$ERROR, a$act$WARNING)
  cap <- function(v) v[seq_len(min(length(v), BS_LOG_MAX_ISSUES))]
  mn <- c(cap(error_heads), cap(warning_heads), cap(a$flagged))
  mk <- c(rep("error", length(cap(error_heads))), rep("warning", length(cap(warning_heads))),
          rep("notable", length(cap(a$flagged))))
  o <- order(mn, mk, method = "radix")
  mn <- mn[o]
  mk <- mk[o]
  keep <- seq_len(min(length(mn), BS_LOG_MAX_ISSUES))
  sel <- a$cont_head %in% mn[keep]
  cont_by <- split(a$cont_line[sel], a$cont_head[sel])
  is_act <- mn[keep] %in% act_lines
  ew <- keep[mk[keep] != "notable"]
  ctx <- bs_log_contexts(lines, mn[ew] - 1L)
  ctx_of <- vector("list", length(keep))
  for (k in seq_along(ew)) ctx_of[[ew[k]]] <- ctx[k, ]
  issues <- lapply(keep, function(i) {
    n <- mn[i]
    raw <- lines[n]
    if (mk[i] == "notable") {
      hits <- bs_notable_matches(raw)
      ids <- vapply(hits, `[[`, character(1), "id")
      return(list(kind = "notable", line = n, text = bs_rstrip(raw),
                  criterion = if (length(hits)) hits[[1]]$id else "",
                  condition = if (length(hits)) hits[[1]]$condition else "",
                  criteria = bs_arr(bs_sort_str(unique(ids))), context = I(c(n, n))))
    }
    cont <- cont_by[[as.character(n)]]
    list(kind = mk[i], line = n, text = bs_rstrip(raw),
         code = if (mk[i] == "error") bs_log_error_code(raw) else NULL,
         continuation = bs_arr(bs_strip(lines[cont])),
         context = I(ctx_of[[i]]),
         actionable = is_act[i])
  })
  ex_keep <- seq_len(min(200L, length(a$exempted_n)))
  list(
    levels = a$levels, spans = list(n = a$sp_n, s = a$sp_s, e = a$sp_e, id = a$sp_id),
    counts = list(errors = length(error_heads), warnings = length(warning_heads),
                  notes = length(a$heads$note), notable = length(a$flagged)),
    actionable = list(errors = length(a$act$ERROR), warnings = length(a$act$WARNING)),
    issues = issues,
    exempted = lapply(ex_keep, function(i) list(line = a$exempted_n[i], reason = a$exempted_reason[i])),
    realTime = if (length(a$rt_value)) a$rt_value[length(a$rt_value)] else "",
    outputs = a$outputs,
    lineNumbers = list(error = I(error_heads), warning = I(warning_heads),
                       note = I(a$heads$note), notable = I(a$flagged))
  )
}

bs_log_analyse <- function(lines) {
  a <- bs_log_new()
  bs_log_feed(a, lines, length(lines))
  bs_log_result(a, lines)
}

bs_classify_lines <- function(lines) bs_log_analyse(lines)$levels

# ---------------------------------------------------------------------------
# Reading with an incremental cache
# ---------------------------------------------------------------------------

bs_read_rest <- function(con) {
  chunks <- list()
  repeat {
    chunk <- readBin(con, "raw", n = 4194304L)
    if (!length(chunk)) break
    chunks[[length(chunks) + 1L]] <- chunk
  }
  if (!length(chunks)) return(raw(0))
  unlist(chunks, use.names = FALSE)
}

# (lines, analysis, mtime), re-using the cache when the file grew.
bs_log_read <- function(path) {
  info <- file.info(path, extra_cols = FALSE)
  size <- info$size
  mtime <- as.numeric(info$mtime)
  entry <- .bs_log_cache$entries[[path]]
  if (!is.null(entry) && entry$size == size && entry$mtime == mtime) {
    return(list(lines = entry$all, analysis = entry$analysis, mtime = mtime))
  }
  grew <- !is.null(entry) && entry$size < size && entry$mtime <= mtime
  con <- file(path, open = "rb")
  on.exit(close(con))
  # A re-run overwrites the log, and a bigger, newer file is then not an
  # append. Only read incrementally when the cached head bytes are still the
  # file's head.
  incremental <- FALSE
  if (grew) {
    head_now <- readBin(con, "raw", n = length(entry$head))
    incremental <- identical(head_now, entry$head)
  }
  seek(con, if (incremental) entry$offset else 0)
  data <- bs_read_rest(con)
  if (incremental) {
    .bs_log_cache$counter[["incremental"]] <- .bs_log_cache$counter[["incremental"]] + 1L
    lines <- entry$lines
    analysis <- entry$analysis
    text <- paste0(entry$tail, bs_decode_utf8(data))
    offset <- entry$offset + length(data)
    head <- entry$head
  } else {
    .bs_log_cache$counter[["full"]] <- .bs_log_cache$counter[["full"]] + 1L
    lines <- character(0)
    analysis <- bs_log_new()
    text <- bs_decode_utf8(data)
    offset <- length(data)
    head <- data[seq_len(min(length(data), BS_LOG_HEAD_BYTES))]
  }
  Encoding(text) <- "UTF-8"
  if (!nzchar(text)) {
    parts <- character(0)
    tail <- ""
  } else {
    parts <- strsplit(text, "\n", fixed = TRUE)[[1]]
    if (endsWith(text, "\n")) {
      tail <- ""
    } else {
      tail <- parts[length(parts)]
      parts <- parts[-length(parts)]
    }
  }
  if (length(parts)) {
    cr <- endsWith(parts, "\r")
    if (any(cr)) parts[cr] <- substr(parts[cr], 1L, nchar(parts[cr]) - 1L)
  }
  lines <- c(lines, parts)
  complete <- length(lines)
  all_lines <- if (nzchar(tail)) c(lines, tail) else lines
  bs_log_feed(analysis, all_lines, complete)
  entries <- .bs_log_cache$entries
  entries[[path]] <- NULL
  entries[[path]] <- list(size = size, mtime = mtime, lines = lines, all = all_lines, offset = offset,
                          tail = tail, head = head, analysis = analysis)
  if (length(entries) > BS_LOG_CACHE_MAX) entries <- entries[(length(entries) - BS_LOG_CACHE_MAX + 1L):length(entries)]
  .bs_log_cache$entries <- entries
  list(lines = all_lines, analysis = analysis, mtime = mtime)
}

bs_log_clear_cache <- function() {
  .bs_log_cache$entries <- list()
  .bs_log_summary_cache$entries <- new.env(hash = TRUE, parent = emptyenv())
  .bs_log_summary_cache$order <- character(0)
  invisible()
}

# {counts, actionable, realTime, outputs} for run status. NULL when missing.
bs_cached_log_summary <- function(path, language, size = NULL, mtime = NULL) {
  if (is.null(path) || !nzchar(path)) return(NULL)
  if (is.null(size) || is.null(mtime)) {
    if (!bs_is_file(path)) return(NULL)
    info <- file.info(path, extra_cols = FALSE)
    size <- info$size
    mtime <- as.numeric(info$mtime)
  }
  entry <- .bs_log_summary_cache$entries[[path]]
  if (!is.null(entry) && identical(entry$language, language) && entry$size == size && entry$mtime == mtime) return(entry$summary)
  r <- bs_log_read(path)
  res <- if (language == "sas") bs_log_result(r$analysis, r$lines) else bs_code_log_result(r$lines, language)
  summary <- res[c("counts", "actionable", "realTime", "outputs")]
  .bs_log_summary_cache$entries[[path]] <- list(size = size, mtime = mtime, language = language, summary = summary)
  order <- c(.bs_log_summary_cache$order[.bs_log_summary_cache$order != path], path)
  if (length(order) > BS_LOG_SUMMARY_CACHE_MAX) {
    drop <- seq_len(length(order) - BS_LOG_SUMMARY_CACHE_MAX)
    rm(list = order[drop], envir = .bs_log_summary_cache$entries)
    order <- order[-drop]
  }
  .bs_log_summary_cache$order <- order
  summary
}

bs_log_summarize <- function(path, size = NULL, mtime = NULL) bs_cached_log_summary(path, "sas", size, mtime)

# R/Python console logs share the viewer payload, without SAS-specific rules.
bs_code_log_result <- function(lines, language) {
  levels <- rep("plain", length(lines))
  errors <- integer(0)
  warnings <- integer(0)
  notes <- integer(0)
  traceback <- 0L
  outputs <- list()
  for (i in seq_along(lines)) {
    line <- lines[i]
    output <- bs_code_log_output(line)
    if (!is.null(output) && !any(vapply(outputs, function(x) identical(x$path, output$path), logical(1)))) {
      output$exists <- bs_is_file(output$path)
      outputs[[length(outputs) + 1L]] <- output
    }
    if (language == "python") {
      if (startsWith(line, "Traceback")) {
        errors <- c(errors, i)
        traceback <- i
        levels[i] <- "error"
      } else if (grepl("(*UCP)^\\w+Error:", line, perl = TRUE)) {
        if (!traceback) errors <- c(errors, i)
        if (traceback) levels[seq.int(traceback, i)] <- "error"
        levels[i] <- "error"
        traceback <- 0L
      } else if (grepl("Warning:", line, fixed = TRUE)) {
        warnings <- c(warnings, i)
        levels[i] <- "warning"
      } else if (traceback) levels[i] <- "error"
    } else {
      if (grepl("^Error( in .+| during wrapup)?\\s*:", line, perl = TRUE)) {   # not "Error bars drawn"
        errors <- c(errors, i)
        levels[i] <- "error"
      } else if (startsWith(line, "Execution halted")) {
        if (!length(errors)) errors <- c(errors, i)
        levels[i] <- "error"
      } else if (startsWith(line, "Warning")) {
        warnings <- c(warnings, i)
        levels[i] <- "warning"
      }
    }
    if (!traceback && !levels[i] %in% c("error", "warning") &&
        grepl("(*UCP)^\\s*Created:\\s+\\S", line, perl = TRUE)) {
      levels[i] <- "note"
      notes <- c(notes, i)
    }
  }
  heads <- sort(c(errors, warnings), method = "radix")
  issues <- lapply(head(heads, BS_LOG_MAX_ISSUES), function(n) {
    list(kind = if (n %in% errors) "error" else "warning", line = as.integer(n), text = lines[n],
         code = NULL, continuation = list(), context = I(c(n, n)), actionable = TRUE)
  })
  list(levels = levels, spans = list(n = integer(0), s = integer(0), e = integer(0), id = character(0)),
       counts = list(errors = length(errors), warnings = length(warnings), notes = length(notes), notable = 0L),
       actionable = list(errors = length(errors), warnings = length(warnings)),
       issues = issues, exempted = list(), realTime = "", outputs = outputs,
       lineNumbers = list(error = I(errors), warning = I(warnings), note = I(notes), notable = I(integer(0))))
}

bs_code_log_summary <- function(path, language, size = NULL, mtime = NULL) {
  bs_cached_log_summary(path, language, size, mtime)
}

BS_NOTABLE_CRITERIA_PAYLOAD <- lapply(seq_along(BS_NOTABLE_IDS), function(k) {
  list(criterionId = BS_NOTABLE_IDS[k], condition = BS_NOTABLE_LABELS[k], pattern = BS_NOTABLE_PATTERNS[k])
})

# The log viewer API payload.
bs_log_load <- function(path, tail = 0L, language = "sas") {
  tail <- as.integer(tail)
  payload <- list(found = FALSE, logPath = path, modifiedAt = "", lineCount = 0L,
                  counts = list(errors = 0L, warnings = 0L, notes = 0L, notable = 0L),
                  actionable = list(errors = 0L, warnings = 0L), issues = list(), lines = list(),
                  lineNumbers = list(error = list(), warning = list(), note = list(), notable = list()),
                  truncated = FALSE, truncationNote = "", outputs = list(), realTime = "",
                  exempted = list(), notableCriteria = BS_NOTABLE_CRITERIA_PAYLOAD, tail = tail)
  if (is.null(path) || !nzchar(path) || !bs_is_file(path)) {
    payload$message <- "No log is available for this program."
    return(payload)
  }
  r <- bs_log_read(path)
  lines <- r$lines
  res <- if (language == "sas") bs_log_result(r$analysis, lines) else bs_code_log_result(lines, language)
  if (language != "sas") payload$notableCriteria <- list()
  total <- length(lines)
  payload$found <- TRUE
  payload$lineCount <- total
  payload$modifiedAt <- bs_iso_from_epoch(r$mtime)
  for (k in c("counts", "actionable", "issues", "outputs", "realTime", "exempted", "lineNumbers")) {
    payload[k] <- list(res[[k]])
  }
  if (tail > 0L) {
    idx <- seq.int(max(0L, total - tail) + 1L, length.out = min(total, tail))
  } else if (total > BS_LOG_MAX_LINES) {
    head <- BS_LOG_MAX_LINES %/% 2L
    idx <- c(seq_len(head), seq.int(total - (BS_LOG_MAX_LINES - head) + 1L, total))
    payload$truncated <- TRUE
    payload$truncationNote <- sprintf("Displayed the first %s and last %s lines; %s middle lines are omitted.",
                                      bs_comma(head), bs_comma(BS_LOG_MAX_LINES - head), bs_comma(total - BS_LOG_MAX_LINES))
  } else {
    idx <- seq_len(total)
  }
  levels <- res$levels
  t <- lines[idx]
  l <- ifelse(idx <= length(levels), levels[pmin(idx, length(levels))], "plain")
  len <- nchar(t)
  cut <- len > BS_LOG_MAX_LINE_CHARS
  if (any(cut)) {
    t[cut] <- sprintf("%s ... [truncated, %s more characters]", substr(t[cut], 1L, BS_LOG_MAX_LINE_CHARS),
                      bs_comma(len[cut] - BS_LOG_MAX_LINE_CHARS))
    payload$truncated <- TRUE
    if (!nzchar(payload$truncationNote)) {
      payload$truncationNote <- sprintf("One or more log lines were truncated above %s characters.",
                                        bs_comma(BS_LOG_MAX_LINE_CHARS))
    }
  }
  sp <- res$spans
  span_col <- vector("list", length(idx))
  if (length(sp$n)) {
    take <- which(sp$n %in% idx)
    if (length(take)) {
      groups <- split(take, sp$n[take])
      slot <- match(as.integer(names(groups)), idx)
      for (k in seq_along(groups)) {
        g <- groups[[k]]
        span_col[[slot[k]]] <- lapply(g, function(j) list(sp$s[j], sp$e[j], sp$id[j]))
      }
    }
  }
  payload$lines <- bs_rows(n = as.integer(idx), t = t, l = l,
                           cut = ifelse(cut, TRUE, NA), spans = span_col)
  payload
}
