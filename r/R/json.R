# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - JSON writing and reading.
#
# Pattern: Migrate Studio R edition, R/api_native.R ms_to_json / ms_from_json /
# ms_write_json_atomic (Copyright (c) 2026 Meta-Xceed, Inc., Apache-2.0).
#
# Why not jsonlite::toJSON: the Python edition's JSON shapes are the contract
# and auto_unbox cannot tell a one-element array
# from a scalar. The rules here:
#   * a list without names        -> array      (bs_arr(x) turns a vector into one)
#   * a list with names           -> object     (bs_obj() is an empty object {})
#   * an atomic vector, length 1  -> scalar; any other length -> array
#   * I(x) on an atomic vector    -> always an array
#   * NULL or NA                  -> null
#   * integer -> 3 ; double -> Python float repr (3.0, 0.5, 1e-05)
#   * strings are escaped like json.dumps(ensure_ascii=False)
# A data-frame-like "bs_rows" object (bs_rows()) is written column-wise, which
# keeps 50,000-line log payloads fast.

bs_arr <- function(x) {
  if (is.null(x)) return(list())
  if (is.list(x)) { names(x) <- NULL; return(x) }
  out <- as.list(x)
  names(out) <- NULL
  out
}

bs_obj <- function(...) {
  x <- list(...)
  if (!length(x)) return(structure(list(), names = character(0)))
  x
}

bs_is_obj <- function(x) is.list(x) && !is.null(names(x)) && !inherits(x, "bs_rows")

bs_rows <- function(...) structure(list(...), class = "bs_rows")

bs_json_escape <- function(x) {
  x <- enc2utf8(as.character(x))
  x <- gsub("\\", "\\\\", x, fixed = TRUE)
  x <- gsub("\"", "\\\"", x, fixed = TRUE)
  x <- gsub("\n", "\\n", x, fixed = TRUE)
  x <- gsub("\r", "\\r", x, fixed = TRUE)
  x <- gsub("\t", "\\t", x, fixed = TRUE)
  x <- gsub("\b", "\\b", x, fixed = TRUE)
  x <- gsub("\f", "\\f", x, fixed = TRUE)
  ctl <- grepl("[\001-\037]", x, useBytes = TRUE)
  if (any(ctl)) {
    x[ctl] <- vapply(x[ctl], function(s) {
      chars <- strsplit(s, "", fixed = TRUE)[[1]]
      codes <- vapply(chars, function(ch) utf8ToInt(ch)[1], integer(1))
      bad <- codes < 32L
      chars[bad] <- sprintf("\\u%04x", codes[bad])
      paste(chars, collapse = "")
    }, character(1), USE.NAMES = FALSE)
  }
  out <- paste0("\"", x, "\"")
  Encoding(out) <- "UTF-8"
  out
}

# Python float repr for doubles.
bs_num_json <- function(x) {
  out <- character(length(x))
  na <- is.na(x)
  out[na] <- "null"
  inf <- !na & is.infinite(x)
  out[inf & x > 0] <- "Infinity"
  out[inf & x < 0] <- "-Infinity"
  ok <- !na & !inf
  if (any(ok)) {
    v <- x[ok]
    s <- formatC(v, digits = 15, format = "g")
    bad <- as.numeric(s) != v
    if (any(bad)) s[bad] <- formatC(v[bad], digits = 17, format = "g")
    s <- trimws(s)
    s <- sub("e([+-])0*([0-9]+)$", "e\\1\\2", s)          # 1e-05 / 1e+16
    s <- sub("e([+-])([0-9])$", "e\\10\\2", s)             # Python keeps two digits
    whole <- !grepl("[.eEn]", s)
    s[whole] <- paste0(s[whole], ".0")
    out[ok] <- s
  }
  out
}

bs_atomic_json <- function(x) {
  if (is.factor(x)) x <- as.character(x)
  if (inherits(x, "AsIs")) x <- unclass(x)
  attributes(x) <- NULL
  na <- is.na(x)
  if (is.logical(x)) {
    out <- ifelse(x, "true", "false")
  } else if (is.integer(x)) {
    out <- as.character(x)
  } else if (is.double(x)) {
    return(bs_num_json(x))
  } else if (is.character(x)) {
    out <- bs_json_escape(x)
  } else {
    stop("cannot serialise ", class(x)[1], " to JSON")
  }
  if (any(na)) out[na] <- "null"
  out
}

bs_to_json <- function(x, pretty = FALSE) {
  if (pretty) return(bs_json_pretty(x, ""))
  bs_json_compact(x)
}

bs_json_compact <- function(x) {
  if (is.null(x)) return("null")
  if (inherits(x, "bs_rows")) return(bs_rows_json(x))
  if (is.list(x)) {
    if (!is.null(names(x))) {
      if (!length(x)) return("{}")
      parts <- vapply(x, bs_json_compact, character(1), USE.NAMES = FALSE)
      return(paste0("{", paste0(bs_json_escape(names(x)), ": ", parts, collapse = ", "), "}"))
    }
    if (!length(x)) return("[]")
    parts <- vapply(x, bs_json_compact, character(1), USE.NAMES = FALSE)
    return(paste0("[", paste(parts, collapse = ", "), "]"))
  }
  vals <- bs_atomic_json(x)
  if (length(x) == 1L && !inherits(x, "AsIs")) return(vals)
  paste0("[", paste(vals, collapse = ", "), "]")
}

bs_json_pretty <- function(x, indent) {
  inner <- paste0(indent, "  ")
  if (is.null(x)) return("null")
  if (inherits(x, "bs_rows")) x <- bs_rows_as_list(x)
  if (is.list(x)) {
    if (!is.null(names(x))) {
      if (!length(x)) return("{}")
      parts <- vapply(x, bs_json_pretty, character(1), indent = inner, USE.NAMES = FALSE)
      return(paste0("{\n", paste0(inner, bs_json_escape(names(x)), ": ", parts, collapse = ",\n"),
                    "\n", indent, "}"))
    }
    if (!length(x)) return("[]")
    parts <- vapply(x, bs_json_pretty, character(1), indent = inner, USE.NAMES = FALSE)
    return(paste0("[\n", paste0(inner, parts, collapse = ",\n"), "\n", indent, "]"))
  }
  vals <- bs_atomic_json(x)
  if (length(x) == 1L && !inherits(x, "AsIs")) return(vals)
  if (!length(vals)) return("[]")
  paste0("[\n", paste0(inner, vals, collapse = ",\n"), "\n", indent, "]")
}

# bs_rows(n = <int>, t = <chr>, l = <chr>, cut = <lgl or NULL>, spans = <list or NULL>)
# -> [{"n": 1, "t": "...", "l": "plain"}, ...]; NA / NULL entries in optional
# columns leave the key out of that row.
bs_rows_json <- function(x) {
  cols <- unclass(x)
  n <- max(vapply(cols, length, integer(1)), 0L)
  if (!n) return("[]")
  body <- character(n)
  first <- TRUE
  for (key in names(cols)) {
    col <- cols[[key]]
    if (is.list(col)) {
      present <- !vapply(col, is.null, logical(1))
      vals <- character(n)
      vals[present] <- vapply(col[present], bs_json_compact, character(1))
    } else {
      present <- !is.na(col)
      if (is.logical(col)) present <- present & col
      vals <- bs_atomic_json(col)
    }
    sep <- if (first) "" else ", "
    body[present] <- paste0(body[present], sep, bs_json_escape(key), ": ", vals[present])
    first <- FALSE
  }
  paste0("[", paste0("{", body, "}", collapse = ", "), "]")
}

bs_rows_as_list <- function(x) {
  cols <- unclass(x)
  n <- max(vapply(cols, length, integer(1)), 0L)
  lapply(seq_len(n), function(i) {
    row <- list()
    for (key in names(cols)) {
      col <- cols[[key]]
      v <- if (is.list(col)) col[[i]] else col[i]
      if (is.null(v) || (!is.list(v) && length(v) == 1L && is.na(v))) next
      if (is.logical(v) && !isTRUE(v)) next
      row[[key]] <- v
    }
    row
  })
}

bs_from_json <- function(text) {
  if (is.raw(text)) text <- rawToChar(text)
  jsonlite::fromJSON(text, simplifyVector = FALSE)
}

# Read a whole file as UTF-8 text (invalid bytes become U+FFFD, NUL bytes too).
bs_read_text <- function(path, universal_newlines = FALSE) {
  size <- file.info(path, extra_cols = FALSE)$size
  raw <- readBin(path, "raw", n = max(size, 0) + 1)
  bs_decode_utf8(raw, universal_newlines)
}

bs_decode_utf8 <- function(raw, universal_newlines = FALSE) {
  if (!length(raw)) return("")
  if (any(raw == as.raw(0))) raw[raw == as.raw(0)] <- as.raw(0x3f)
  text <- rawToChar(raw)
  Encoding(text) <- "UTF-8"
  if (!validUTF8(text)) {
    text <- iconv(text, from = "UTF-8", to = "UTF-8", sub = "\uFFFD")
    Encoding(text) <- "UTF-8"
  }
  if (universal_newlines && grepl("\r", text, fixed = TRUE)) {
    text <- gsub("\r\n", "\n", text, fixed = TRUE)
    text <- gsub("\r", "\n", text, fixed = TRUE)
  }
  text
}

bs_write_text <- function(path, text) {
  con <- file(path, open = "wb")
  on.exit(close(con))
  writeBin(charToRaw(enc2utf8(text)), con)
  invisible(path)
}

# Atomic: <name>.<pid>.<rand>.tmp, then rename; copy when rename fails
# (another volume, or Windows refusing to replace).
bs_write_json_atomic <- function(path, payload, pretty = TRUE) {
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  tmp <- paste0(path, ".", Sys.getpid(), ".", sprintf("%08x", sample.int(.Machine$integer.max, 1)), ".tmp")
  bs_write_text(tmp, paste0(bs_to_json(payload, pretty = pretty)))
  ok <- tryCatch(file.rename(tmp, path), warning = function(w) FALSE)
  if (!ok) {
    ok <- file.copy(tmp, path, overwrite = TRUE)
    unlink(tmp)
    if (!ok) stop("could not write ", path)
  }
  invisible(path)
}
