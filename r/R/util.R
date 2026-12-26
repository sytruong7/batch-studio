# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - small Python-compatible helpers.
#
# The R engine is a line-for-line port of the Python edition (python/*.py);
# these helpers reproduce the Python built-ins whose exact behaviour shows up
# in replies: truthiness, int(), str.strip(), os.path / pathlib on POSIX and
# Windows, shlex, and ISO timestamps.

bs_is_windows <- function() identical(.Platform$OS.type, "windows")

# Inherit the OS block untouched unless a child needs explicit overrides.
bs_child_env <- function(extra = character(0), current = Sys.getenv(), windows = bs_is_windows()) {
  if (!length(extra)) return(NULL)
  dropped <- character(0)
  clean <- function(values) {
    keys <- names(values)
    if (is.null(keys)) keys <- rep("", length(values))
    invalid <- is.na(keys) | !nzchar(keys) | grepl("=", keys, fixed = TRUE) | is.na(values)
    dropped <<- c(dropped, keys[invalid])
    setNames(as.character(values[!invalid]), keys[!invalid])
  }
  current <- clean(current)
  extra <- clean(extra)
  if (length(dropped)) {
    bs_log("Dropped ", length(dropped), " invalid environment entries: ",
           paste(encodeString(dropped, quote = '"'), collapse = ", "))
  }
  keys <- if (windows) toupper(names(current)) else names(current)
  overrides <- if (windows) toupper(names(extra)) else names(extra)
  c(current[!keys %in% overrides], extra)
}

# The library folders that R's own start script puts in front of LD_LIBRARY_PATH (Linux; "" elsewhere).
bs_r_library_prefix <- function(ldpaths = file.path(R.home("etc"), "ldpaths")) {
  if (bs_is_windows() || !file.exists(ldpaths)) return("")
  out <- tryCatch(processx::run("/bin/sh", c("-c", '. "$1"; printf %s "$LD_LIBRARY_PATH"', "sh", ldpaths),
                                env = c("current", LD_LIBRARY_PATH = "", R_HOME = R.home()),
                                timeout = 5, error_on_status = FALSE),
                  error = function(e) NULL)
  if (is.null(out) || !identical(out$status, 0L)) "" else out$stdout
}

# LD_LIBRARY_PATH as it was before R started. Programs that are not R must not get R's folders: a Python
# with its own libpython would load the system one instead and lose its packages. Empty when nothing changes.
bs_library_env <- function(current = Sys.getenv("LD_LIBRARY_PATH"), prefix = bs_r_library_prefix()) {
  if (!nzchar(current) || !nzchar(prefix)) return(character(0))
  cleaned <- current
  # Each nested Rscript (app, then worker) adds the folders once more.
  while (startsWith(paste0(cleaned, ":"), paste0(prefix, ":"))) cleaned <- substring(cleaned, nchar(prefix) + 2L)
  if (identical(cleaned, current)) character(0) else c(LD_LIBRARY_PATH = cleaned)
}

# ---------------------------------------------------------------------------
# Conditions: the Python exceptions the API maps to statuses
# ---------------------------------------------------------------------------

bs_condition <- function(class, message, ...) {
  structure(class = c(class, "error", "condition"),
            list(message = message, call = NULL, ...))
}

bs_http_error <- function(status, message, ...) {
  stop(bs_condition("bs_http_error", message, status = as.integer(status), extra = list(...)))
}
bs_value_error <- function(message) stop(bs_condition("bs_value_error", message))
bs_run_request_error <- function(message) stop(bs_condition(c("bs_run_request_error", "bs_value_error"), message))
bs_run_conflict <- function(active_id) {
  stop(bs_condition("bs_run_conflict", paste0("a run is already active for this study: ", active_id),
                    active_id = active_id))
}
bs_not_found <- function(message) stop(bs_condition("bs_not_found", message))
bs_permission <- function(message) stop(bs_condition("bs_permission", message))

# ---------------------------------------------------------------------------
# Python values
# ---------------------------------------------------------------------------

bs_truthy <- function(x) {
  if (is.null(x)) return(FALSE)
  if (is.list(x)) return(length(x) > 0)
  if (!length(x)) return(FALSE)
  if (length(x) > 1) return(TRUE)
  if (is.na(x)) return(FALSE)
  if (is.logical(x)) return(isTRUE(x))
  if (is.numeric(x)) return(x != 0)
  if (is.character(x)) return(nzchar(x))
  TRUE
}

# Python `a or b`
bs_or <- function(a, b) if (bs_truthy(a)) a else b

# dict.get(key, default)
bs_get <- function(x, key, default = NULL) {
  if (!is.list(x) || is.null(names(x)) || !(key %in% names(x))) return(default)
  x[[key]]
}

bs_has <- function(x, key) is.list(x) && !is.null(names(x)) && key %in% names(x)

# str(x) for scalars as Python prints them
bs_py_str <- function(x) {
  if (is.null(x)) return("None")
  if (is.logical(x)) return(if (isTRUE(x)) "True" else "False")
  if (is.integer(x)) return(as.character(x))
  if (is.double(x)) return(bs_num_json(x))
  as.character(x)
}

# int(x) with Python's errors
bs_py_int <- function(x) {
  if (is.null(x)) {
    bs_value_error("int() argument must be a string, a bytes-like object or a real number, not 'NoneType'")
  }
  if (is.list(x)) bs_value_error("int() argument must be a string, a bytes-like object or a real number, not 'list'")
  if (is.logical(x)) return(as.integer(isTRUE(x)))
  if (is.numeric(x)) {
    if (!is.finite(x)) bs_value_error("cannot convert float NaN or infinity to integer")
    return(as.integer(trunc(x)))
  }
  s <- as.character(x)
  if (!grepl("^\\s*[+-]?[0-9]+(_[0-9]+)*\\s*$", s, perl = TRUE)) {
    bs_value_error(sprintf("invalid literal for int() with base 10: '%s'", s))
  }
  as.integer(gsub("[_[:space:]]", "", s))
}

# float(x)
bs_py_float <- function(x) {
  if (is.logical(x)) return(as.numeric(isTRUE(x)))
  if (is.numeric(x)) return(as.numeric(x))
  s <- trimws(as.character(x))
  ok <- grepl("^[+-]?(([0-9]+[.]?[0-9]*|[.][0-9]+)([eE][+-]?[0-9]+)?|inf|infinity|nan)$", s,
              ignore.case = TRUE, perl = TRUE)
  if (!ok) bs_value_error(sprintf("could not convert string to float: '%s'", as.character(x)))
  as.numeric(s)
}

bs_strip <- function(x, chars = NULL) {
  if (is.null(chars)) return(gsub("(*UCP)^\\s+|\\s+$", "", x, perl = TRUE))
  cls <- paste0("[", gsub("([]\\\\^-])", "\\\\\\1", chars), "]+")
  gsub(paste0("^", cls, "|", cls, "$"), "", x, perl = TRUE)
}
bs_lstrip <- function(x) sub("(*UCP)^\\s+", "", x, perl = TRUE)
bs_rstrip <- function(x, chars = NULL) {
  if (is.null(chars)) return(sub("(*UCP)\\s+$", "", x, perl = TRUE))
  cls <- paste0("[", gsub("([]\\\\^-])", "\\\\\\1", chars), "]+$")
  sub(cls, "", x, perl = TRUE)
}

# " ".join(s.split())
bs_squash <- function(x) gsub("(*UCP)\\s+", " ", bs_strip(x), perl = TRUE)

# Code-point order, like Python's sorted() on str (Migrate's lesson).
bs_sort_str <- function(x) x[order(x, method = "radix")]
bs_order_lower <- function(x) order(tolower(x), method = "radix")

bs_comma <- function(n) formatC(as.integer(n), format = "d", big.mark = ",")

# Left-justify to a width in characters (sprintf pads bytes).
bs_ljust <- function(x, width) paste0(x, strrep(" ", pmax(0L, width - nchar(x))))

bs_hex <- function(n) paste(sample(c(0:9, letters[1:6]), n, replace = TRUE), collapse = "")

# ---------------------------------------------------------------------------
# Time (local, with a fixed UTC offset like datetime.now().astimezone())
# ---------------------------------------------------------------------------

bs_offset_text <- function(z) {          # "-0700" -> "-07:00"
  sub("^([+-][0-9]{2})([0-9]{2})$", "\\1:\\2", z)
}

bs_now_iso <- function(time = Sys.time()) {
  paste0(format(time, "%Y-%m-%dT%H:%M:%S"), bs_offset_text(format(time, "%z")))
}

# time.strftime("%Y-%m-%dT%H:%M:%S%z") - no colon in the offset
bs_strftime_local <- function(time = Sys.time()) format(time, "%Y-%m-%dT%H:%M:%S%z")

# datetime.fromtimestamp(t, tz=utc).astimezone().isoformat(): microseconds when non-zero
bs_iso_from_epoch <- function(epoch) {
  t <- as.POSIXct(epoch, origin = "1970-01-01")
  micro <- round((epoch - floor(epoch)) * 1e6)
  base <- format(as.POSIXct(floor(epoch), origin = "1970-01-01"), "%Y-%m-%dT%H:%M:%S")
  frac <- if (micro > 0 && micro < 1e6) sprintf(".%06d", as.integer(micro)) else ""
  paste0(base, frac, bs_offset_text(format(t, "%z")))
}

# ---------------------------------------------------------------------------
# Paths: os.path (posixpath / ntpath) and pathlib, lexically
# ---------------------------------------------------------------------------

bs_sep <- function(windows = bs_is_windows()) if (windows) "\\" else "/"

bs_normpath <- function(p, windows = bs_is_windows()) {
  if (windows) return(bs_normpath_nt(p))
  vapply(p, function(path) {
    if (!nzchar(path)) return(".")
    initial <- if (startsWith(path, "/")) 1L else 0L
    if (initial && startsWith(path, "//") && !startsWith(path, "///")) initial <- 2L
    comps <- strsplit(path, "/", fixed = TRUE)[[1]]
    out <- character(0)
    for (comp in comps) {
      if (comp %in% c("", ".")) next
      if (comp != ".." || (!initial && !length(out)) || (length(out) && out[length(out)] == "..")) {
        out <- c(out, comp)
      } else if (length(out)) {
        out <- out[-length(out)]
      }
    }
    res <- paste(out, collapse = "/")
    if (initial) res <- paste0(strrep("/", initial), res)
    if (!nzchar(res)) "." else res
  }, character(1), USE.NAMES = FALSE)
}

bs_splitroot_nt <- function(p) {
  # returns c(drive, root, rest) like ntpath.splitroot
  if (startsWith(p, "\\\\")) {
    rest <- substring(p, 3)
    i <- regexpr("\\", rest, fixed = TRUE)
    if (i < 0) return(c(p, "", ""))
    server <- substring(rest, 1, i - 1)
    after <- substring(rest, i + 1)
    j <- regexpr("\\", after, fixed = TRUE)
    if (j < 0) return(c(paste0("\\\\", server, "\\", after), "", ""))
    share <- substring(after, 1, j - 1)
    return(c(paste0("\\\\", server, "\\", share), "\\", substring(after, j + 1)))
  }
  if (grepl("^[A-Za-z]:", p)) {
    drive <- substring(p, 1, 2)
    rest <- substring(p, 3)
    if (startsWith(rest, "\\")) return(c(drive, "\\", substring(rest, 2)))
    return(c(drive, "", rest))
  }
  if (startsWith(p, "\\")) return(c("", "\\", substring(p, 2)))
  c("", "", p)
}

bs_normpath_nt <- function(p) {
  vapply(p, function(path) {
    if (startsWith(path, "\\\\.\\") || startsWith(path, "\\\\?\\")) return(path)
    path <- gsub("/", "\\", path, fixed = TRUE)
    parts <- bs_splitroot_nt(path)
    prefix <- paste0(parts[1], parts[2])
    comps <- if (nzchar(parts[3])) strsplit(parts[3], "\\", fixed = TRUE)[[1]] else character(0)
    if (endsWith(parts[3], "\\")) comps <- c(comps, "")
    i <- 1L
    while (i <= length(comps)) {
      if (!nzchar(comps[i]) || comps[i] == ".") {
        comps <- comps[-i]
      } else if (comps[i] == "..") {
        if (i > 1L && comps[i - 1L] != "..") {
          comps <- comps[-c(i - 1L, i)]
          i <- i - 1L
        } else if (i == 1L && nzchar(parts[2])) {
          comps <- comps[-i]
        } else {
          i <- i + 1L
        }
      } else {
        i <- i + 1L
      }
    }
    if (!nzchar(prefix) && !length(comps)) comps <- "."
    paste0(prefix, paste(comps, collapse = "\\"))
  }, character(1), USE.NAMES = FALSE)
}

bs_isabs <- function(p, windows = bs_is_windows()) {
  if (windows) {
    p <- gsub("/", "\\", p, fixed = TRUE)
    return(startsWith(p, "\\") | grepl("^[A-Za-z]:\\\\", p))
  }
  startsWith(p, "/")
}

bs_abspath <- function(p, windows = bs_is_windows()) {
  p <- as.character(p)
  rel <- !bs_isabs(p, windows)
  if (any(rel)) {
    cwd <- getwd()
    if (windows) cwd <- gsub("/", "\\", cwd, fixed = TRUE)
    p[rel] <- paste0(cwd, bs_sep(windows), p[rel])
  }
  bs_normpath(p, windows)
}

bs_normcase <- function(p, windows = bs_is_windows()) {
  if (windows) return(tolower(gsub("/", "\\", p, fixed = TRUE)))
  p
}

bs_expanduser <- function(p) {
  if (startsWith(p, "~")) return(path.expand(p))
  p
}

# os.path.realpath: resolve symlinks of the existing prefix, keep the rest.
bs_realpath <- function(p, windows = bs_is_windows()) {
  p <- bs_abspath(p, windows)
  sep <- bs_sep(windows)
  if (file.exists(p)) {
    out <- normalizePath(p, winslash = sep, mustWork = FALSE)
    return(out)
  }
  head <- p
  tail <- character(0)
  repeat {
    parent <- bs_path_parent(head, windows)
    tail <- c(bs_path_name(head, windows), tail)
    if (identical(parent, head) || !nzchar(parent)) return(p)
    head <- parent
    if (file.exists(head)) {
      base <- normalizePath(head, winslash = sep, mustWork = FALSE)
      return(bs_normpath(paste(c(base, tail), collapse = sep), windows))
    }
  }
}

bs_split_parts <- function(p, windows = bs_is_windows()) {
  pat <- if (windows) "[\\\\/]" else "/"
  parts <- strsplit(p, pat, perl = TRUE)[[1]]
  parts[nzchar(parts) & parts != "."]
}

# PurePath(p).name
bs_path_name <- function(p, windows = bs_is_windows()) {
  vapply(p, function(x) {
    parts <- bs_split_parts(x, windows)
    if (!length(parts)) return("")
    last <- parts[length(parts)]
    if (windows && length(parts) == 1L && grepl("^[A-Za-z]:$", last)) return("")
    last
  }, character(1), USE.NAMES = FALSE)
}

# PurePath(p).parent as str
bs_path_parent <- function(p, windows = bs_is_windows()) {
  vapply(p, function(x) {
    sep <- bs_sep(windows)
    if (windows) x <- gsub("/", "\\", x, fixed = TRUE)
    x <- bs_normpath(x, windows)
    if (windows) {
      parts <- bs_splitroot_nt(x)
      prefix <- paste0(parts[1], parts[2])
      comps <- if (nzchar(parts[3])) strsplit(parts[3], "\\", fixed = TRUE)[[1]] else character(0)
      if (length(comps) <= 1L) return(if (nzchar(prefix)) prefix else ".")
      return(paste0(prefix, paste(comps[-length(comps)], collapse = "\\")))
    }
    lead <- regmatches(x, regexpr("^/+", x))
    lead <- if (length(lead)) lead else ""
    comps <- strsplit(sub("^/+", "", x), "/", fixed = TRUE)[[1]]
    comps <- comps[nzchar(comps)]
    if (length(comps) <= 1L) return(if (nzchar(lead)) lead else ".")
    paste0(lead, paste(comps[-length(comps)], collapse = "/"))
  }, character(1), USE.NAMES = FALSE)
}

# PurePath(name).stem / .suffix
bs_path_stem <- function(name) {
  i <- regexpr("\\.[^.]*$", name)
  keep <- i <= 1L | i == nchar(name)
  out <- substring(name, 1L, i - 1L)
  out[keep] <- name[keep]
  out
}
bs_path_suffix <- function(name) {
  i <- regexpr("\\.[^.]*$", name)
  out <- substring(name, i)
  out[i <= 1L | i == nchar(name)] <- ""
  out
}

# Path(p).with_suffix(s)
bs_with_suffix <- function(p, suffix, windows = bs_is_windows()) {
  vapply(p, function(x) {
    name <- bs_path_name(x, windows)
    stem <- bs_path_stem(name)
    parent <- bs_path_parent(x, windows)
    file <- paste0(stem, suffix)
    if (identical(parent, ".") && !startsWith(x, ".")) return(file)
    if (endsWith(parent, bs_sep(windows))) paste0(parent, file) else paste0(parent, bs_sep(windows), file)
  }, character(1), USE.NAMES = FALSE)
}

bs_path_join <- function(..., windows = bs_is_windows()) {
  parts <- c(...)
  sep <- bs_sep(windows)
  out <- parts[1]
  for (part in parts[-1]) {
    if (bs_isabs(part, windows)) { out <- part; next }
    out <- if (endsWith(out, sep) || endsWith(out, "/")) paste0(out, part) else paste0(out, sep, part)
  }
  out
}

# os.path.relpath(path, start)
bs_relpath <- function(path, start, windows = bs_is_windows()) {
  a <- bs_split_parts(bs_abspath(path, windows), windows)
  b <- bs_split_parts(bs_abspath(start, windows), windows)
  if (windows) { ca <- tolower(a); cb <- tolower(b) } else { ca <- a; cb <- b }
  i <- 0L
  while (i < min(length(a), length(b)) && ca[i + 1L] == cb[i + 1L]) i <- i + 1L
  rel <- c(rep("..", length(b) - i), if (i < length(a)) a[(i + 1L):length(a)] else character(0))
  if (!length(rel)) return(".")
  paste(rel, collapse = bs_sep(windows))
}

# ---------------------------------------------------------------------------
# shlex
# ---------------------------------------------------------------------------

bs_shlex_split <- function(s, posix = !bs_is_windows()) {
  chars <- strsplit(enc2utf8(s), "", fixed = TRUE)[[1]]
  tokens <- character(0)
  tok <- NULL
  i <- 1L
  n <- length(chars)
  ws <- c(" ", "\t", "\r", "\n")
  while (i <= n) {
    ch <- chars[i]
    if (ch %in% ws) {
      if (!is.null(tok)) { tokens <- c(tokens, tok); tok <- NULL }
      i <- i + 1L
      next
    }
    if (is.null(tok)) tok <- ""
    if (!posix) {
      if (ch %in% c("'", "\"") && !nzchar(tok)) {
        j <- i + 1L
        while (j <= n && chars[j] != ch) j <- j + 1L
        if (j > n) stop("No closing quotation")
        tokens <- c(tokens, paste(chars[i:j], collapse = ""))
        tok <- NULL
        i <- j + 1L
        next
      }
      tok <- paste0(tok, ch)
      i <- i + 1L
      next
    }
    if (ch == "\\") {
      if (i + 1L > n) stop("No escaped character")
      tok <- paste0(tok, chars[i + 1L])
      i <- i + 2L
      next
    }
    if (ch == "'") {
      j <- i + 1L
      while (j <= n && chars[j] != "'") j <- j + 1L
      if (j > n) stop("No closing quotation")
      if (j > i + 1L) tok <- paste0(tok, paste(chars[(i + 1L):(j - 1L)], collapse = ""))
      i <- j + 1L
      next
    }
    if (ch == "\"") {
      j <- i + 1L
      buf <- ""
      repeat {
        if (j > n) stop("No closing quotation")
        if (chars[j] == "\"") break
        if (chars[j] == "\\" && j + 1L <= n && chars[j + 1L] %in% c("\"", "\\")) {
          buf <- paste0(buf, chars[j + 1L])
          j <- j + 2L
          next
        }
        buf <- paste0(buf, chars[j])
        j <- j + 1L
      }
      tok <- paste0(tok, buf)
      i <- j + 1L
      next
    }
    tok <- paste0(tok, ch)
    i <- i + 1L
  }
  if (!is.null(tok)) tokens <- c(tokens, tok)
  tokens
}

bs_shlex_quote <- function(s) {
  if (!nzchar(s)) return("''")
  if (!grepl("[^A-Za-z0-9_@%+=:,./-]", s, perl = TRUE)) return(s)
  paste0("'", gsub("'", "'\"'\"'", s, fixed = TRUE), "'")
}

# subprocess.list2cmdline
bs_list2cmdline <- function(args) {
  out <- character(0)
  for (arg in args) {
    needquote <- grepl("[ \t]", arg) || !nzchar(arg)
    chars <- strsplit(arg, "", fixed = TRUE)[[1]]
    res <- character(0)
    bs_buf <- 0L
    if (needquote) res <- c(res, "\"")
    for (ch in chars) {
      if (ch == "\\") {
        bs_buf <- bs_buf + 1L
      } else if (ch == "\"") {
        res <- c(res, strrep("\\", bs_buf * 2L), "\\\"")
        bs_buf <- 0L
      } else {
        if (bs_buf) { res <- c(res, strrep("\\", bs_buf)); bs_buf <- 0L }
        res <- c(res, ch)
      }
    }
    if (bs_buf) res <- c(res, strrep("\\", bs_buf))
    if (needquote) {
      res <- c(res, strrep("\\", bs_buf), "\"")
    }
    out <- c(out, paste(res, collapse = ""))
  }
  paste(out, collapse = " ")
}

# Python's re.sub with a function; fn gets the full match and the groups.
bs_gsub_fn <- function(pattern, text, fn, count = 0L) {
  m <- gregexpr(pattern, text, perl = TRUE)[[1]]
  if (m[1] == -1L) return(text)
  starts <- as.integer(m)
  lens <- attr(m, "match.length")
  k <- length(starts)
  if (count > 0L) k <- min(k, count)
  starts <- starts[seq_len(k)]
  lens <- lens[seq_len(k)]
  full <- substring(text, starts, starts + lens - 1L)
  cs <- attr(m, "capture.start")
  cl <- attr(m, "capture.length")
  ng <- if (is.null(cs)) 0L else ncol(cs)
  groups <- NULL
  if (ng) {
    cs <- cs[seq_len(k), , drop = FALSE]
    cl <- cl[seq_len(k), , drop = FALSE]
    groups <- matrix(substring(text, cs, cs + cl - 1L), nrow = k)
    groups[cs < 0L] <- NA_character_
  }
  repl <- vapply(seq_len(k), function(i) fn(full[i], if (ng) groups[i, ] else character(0)), character(1))
  gaps <- substring(text, c(1L, starts + lens), c(starts - 1L, nchar(text)))
  out <- paste(c(rbind(gaps[seq_len(k)], repl), gaps[k + 1L]), collapse = "")
  Encoding(out) <- "UTF-8"
  out
}

# First regex match (Python re.search / re.match) -> character vector of groups
# (element 1 = whole match) or NULL.
bs_re_search <- function(pattern, text, anchored = FALSE) {
  if (anchored && !startsWith(pattern, "^") && !startsWith(pattern, "(*UCP)^")) {
    pattern <- if (startsWith(pattern, "(*UCP)")) paste0("(*UCP)^(?:", substring(pattern, 7), ")")
               else paste0("^(?:", pattern, ")")
  }
  m <- regexpr(pattern, text, perl = TRUE)
  if (m[1] == -1L) return(NULL)
  full <- substr(text, m, m + attr(m, "match.length") - 1L)
  cs <- attr(m, "capture.start")
  cl <- attr(m, "capture.length")
  groups <- if (!is.null(cs) && length(cs)) {
    vapply(seq_along(cs), function(g) {
      if (cs[g] < 0L) return(NA_character_)
      substr(text, cs[g], cs[g] + cl[g] - 1L)
    }, character(1))
  } else character(0)
  c(full, groups)
}

# All matches (Python re.findall with one group -> group 1; none -> match)
bs_re_findall <- function(pattern, text, group = 1L) {
  m <- gregexpr(pattern, text, perl = TRUE)[[1]]
  if (m[1] == -1L) return(character(0))
  cs <- attr(m, "capture.start")
  cl <- attr(m, "capture.length")
  if (is.null(cs) || !length(cs) || group == 0L) {
    return(substring(text, m, m + attr(m, "match.length") - 1L))
  }
  starts <- cs[, group]
  lens <- cl[, group]
  out <- substring(text, starts, starts + lens - 1L)
  out[starts < 0L] <- ""
  out
}
