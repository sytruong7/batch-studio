# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - SAS dependency engine.
# Port of python/sasdeps.py, adapted from DoLoup's Data Flow and dependency ordering.
# Same evidence, edges, cycles,
# order and waves as the Python edition, including its known limits.
#
# Parity notes:
#   * every regex is PCRE with (*UCP), so \w \s \b \d are Unicode like Python's re;
#   * statement splitting runs on bytes and is vectorised (no per-character loop);
#   * sorts use method = "radix" (code-point order, never the locale);
#   * Tarjan is iterative with an explicit work stack; Kahn picks the ready
#     component with the smallest (class, group, position, qc, name) key.

BS_SYSTEM_LIBREFS <- c("WORK", "SASHELP", "SASUSER", "MAPS", "MAPSGFK", "MAPSSAS", "WEBWORK")
BS_DS_NAME <- "[A-Za-z_][A-Za-z0-9_]{0,31}"
BS_DS_REF <- paste0(BS_DS_NAME, "(?:\\.", BS_DS_NAME, ")?")
BS_TWO_LEVEL <- paste0("(", BS_DS_NAME, ")\\.(", BS_DS_NAME, ")")
BS_DEFAULT_SETUP_NAMES <- c("setup.sas", "autoexec.sas")
BS_SKIP_DIRS <- c("debug", ".batchstudio", "_to_delete", "__pycache__", ".git")
BS_DATASET_EXTS <- c("csv", "tsv", "rds", "rda", "rdata", "xpt", "sas7bdat", "parquet", "feather",
                     "pkl", "pickle", "dta", "sav", "por", "xlsx", "xls", "json")
BS_OUTPUT_EXTS <- c("rtf")
BS_CODE_IO_FUNCTIONS <- list(
  r = list(
    read = "readRDS|read_sas|read_xpt|read_parquet|read\\.csv|read_csv|load|fread|read\\.table|read\\.delim|read\\.csv2|read_delim|read_dta|read_sav|read_excel|read_xlsx|read_xls|read\\.xlsx",
    write = "saveRDS|write_sas|write_xpt|write_parquet|write\\.csv|write_csv|save|fwrite|write\\.table|write\\.csv2|write_delim|write_dta|write_sav|write_xlsx|write\\.xlsx"),
  python = list(
    read = "read_sas|read_xport|read_parquet|read_csv|read_pickle|pyreadstat\\.read_\\w+|read_excel|read_feather",
    write = "to_parquet|to_csv|to_pickle|pyreadstat\\.write_\\w+|to_excel|to_feather"))
BS_OPTION_KEYWORDS <- c("END", "NOBS", "POINT", "KEY", "INDSNAME", "CUROBS", "OPEN", "_NULL_",
                        "_LAST_", "_DATA_", "VIEW", "PGM")

bs_rx <- function(...) paste0("(*UCP)", ...)

BS_LOG_PATTERNS <- list(
  read = bs_rx("(?i)^NOTE: There (?:were|was) \\d+ observations? read from the data set ", BS_TWO_LEVEL),
  write = bs_rx("(?i)^NOTE: The data set ", BS_TWO_LEVEL, " has \\d+ observations? and \\d+ variables?"),
  sql = bs_rx("(?i)^NOTE: Table ", BS_TWO_LEVEL, " created, with \\d+ rows? and \\d+ columns?"),
  append = bs_rx("(?i)^NOTE: Appending ", BS_TWO_LEVEL, " to ", BS_TWO_LEVEL, "\\."),
  copy = bs_rx("(?i)^NOTE: Copying ", BS_TWO_LEVEL, " to ", BS_TWO_LEVEL),
  libref = bs_rx("(?i)^NOTE: Libref (", BS_DS_NAME, ") was successfully assigned as follows:"),
  physical = bs_rx("(?i)^\\s*Physical Name:\\s*(.+?)\\s*$"),
  rtf = bs_rx("(?i)^NOTE: Writing (?:TAGSETS\\.)?RTF Body file:\\s*(.*)$"),
  pdf = bs_rx("(?i)^NOTE: Writing ODS PDF output to DISK:\\s+(.+)$")
)

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

# SAS echoes source with a leading line number.
bs_strip_line_number <- function(line) {
  sub("(*UCP)^\\d+\\s+", "", line, perl = TRUE)
}

# Comparable folder path: forward slashes, no trailing slash, lower case (posixpath.normpath).
bs_norm_path <- function(raw) {
  text <- bs_strip(bs_strip(as.character(raw)), "'\"")
  text <- gsub("\\", "/", text, fixed = TRUE)
  if (!nzchar(text)) return("")
  unc <- startsWith(text, "//")
  text <- gsub("\\", "/", bs_normpath(text), fixed = TRUE)
  if (unc && !startsWith(text, "//")) text <- paste0("/", text)
  tolower(sub("/+$", "", text))
}

bs_ref <- function(libref, member, physical = "") {
  key <- if (nzchar(physical)) paste0(physical, "/", tolower(member)) else paste0(libref, ".", member)
  list(libref = libref, member = member, physical = physical, key = key,
       label = paste0(libref, ".", member))
}

bs_file_ref <- function(value) {
  name <- bs_path_name(gsub("\\", "/", value, fixed = TRUE))
  ref <- bs_ref("FILE", tolower(name))
  ref$label <- name
  ref
}

bs_new_deps <- function(name, path) {
  d <- new.env(parent = emptyenv())
  d$name <- name
  d$path <- path
  d$reads <- list()
  d$writes <- list()
  d$io_line <- integer(0)
  d$io_kind <- character(0)
  d$io_label <- character(0)
  d$io_key <- character(0)
  d$log_path <- ""
  d$log_used <- FALSE
  d$log_state <- "none"
  d$warnings <- character(0)
  d$ods_outputs <- list()
  d
}

bs_deps_add <- function(d, kind, ref, source, line) {
  if (ref$libref %in% BS_SYSTEM_LIBREFS || !nzchar(ref$member) ||
      (toupper(ref$libref) == "DICTIONARY" && toupper(ref$member) %in% c("TABLES", "COLUMNS"))) return(invisible())
  if (source == "source") {
    d$io_line <- c(d$io_line, as.integer(line))
    d$io_kind <- c(d$io_kind, kind)
    d$io_label <- c(d$io_label, ref$label)
    d$io_key <- c(d$io_key, ref$key)
  }
  bucket <- if (kind == "read") "reads" else "writes"
  b <- d[[bucket]]
  ev <- b[[ref$key]]
  if (is.null(ev)) {
    b[[ref$key]] <- list(label = ref$label, key = ref$key, libref = ref$libref,
                         sources = source, line = as.integer(line))
  } else if (!source %in% ev$sources) {
    b[[ref$key]]$sources <- c(ev$sources, source)
  }
  d[[bucket]] <- b
  invisible()
}

bs_deps_list <- function(d) {
  list(name = d$name, path = d$path, reads = d$reads, writes = d$writes,
       io = list(line = d$io_line, kind = d$io_kind, label = d$io_label, key = d$io_key),
       log_path = d$log_path, log_used = d$log_used, log_state = d$log_state,
       warnings = d$warnings, ods_outputs = d$ods_outputs)
}

bs_ev_source <- function(ev) if (length(ev$sources) > 1L) "both" else ev$sources[1]

bs_writes_librefs <- function(p) unique(vapply(p$writes, function(ev) ev$libref, character(1)))

# ---------------------------------------------------------------------------
# 1. Log evidence
# ---------------------------------------------------------------------------

# str.splitlines() boundaries; the Unicode part keeps the pattern in UTF-8 mode.
BS_LINE_BREAKS <- paste0("\\r\\n|[\\n\\r\\x0b\\x0c\\x1c\\x1d\\x1e", "\u0085\u2028\u2029", "]")

bs_splitlines <- function(text) {
  if (!nzchar(text)) return(character(0))
  out <- strsplit(text, BS_LINE_BREAKS, perl = TRUE)[[1]]
  Encoding(out) <- "UTF-8"
  out
}

bs_match_groups <- function(pattern, x) {
  # regexpr over a vector -> list(hit = logical, groups = character matrix)
  m <- regexpr(pattern, x, perl = TRUE)
  hit <- m > 0L
  cs <- attr(m, "capture.start")
  cl <- attr(m, "capture.length")
  groups <- matrix(NA_character_, nrow = length(x), ncol = if (is.null(cs)) 0L else ncol(cs))
  if (any(hit) && ncol(groups)) {
    for (g in seq_len(ncol(groups))) {
      ok <- hit & cs[, g] > 0L
      groups[ok, g] <- substring(x[ok], cs[ok, g], cs[ok, g] + cl[ok, g] - 1L)
    }
  }
  list(hit = hit, groups = groups)
}

# Add LOG evidence. Librefs resolve to the latest assignment above the NOTE.
bs_parse_log <- function(log_text, d) {
  lines <- bs_splitlines(log_text)
  if (!length(lines)) return(invisible())
  line <- bs_strip(bs_strip_line_number(lines))
  keep <- nzchar(line) & (startsWith(toupper(substr(line, 1, 5)), "NOTE:") |
                            grepl("Physical Name:", line, ignore.case = TRUE, fixed = FALSE))
  idx <- which(keep)
  if (!length(idx)) return(invisible())
  x <- line[idx]
  m <- lapply(BS_LOG_PATTERNS, bs_match_groups, x = x)
  any_hit <- Reduce(`|`, lapply(m, `[[`, "hit"))
  librefs <- character(0)
  pending <- ""
  ref_of <- function(lib, mem) {
    lib <- toupper(lib)
    phys <- if (lib %in% names(librefs)) librefs[[lib]] else ""
    bs_ref(lib, toupper(mem), phys)
  }
  for (j in which(any_hit)) {
    number <- idx[j]
    if (m$libref$hit[j]) {
      pending <- toupper(m$libref$groups[j, 1])
      next
    }
    if (nzchar(pending) && m$physical$hit[j]) {
      librefs[[pending]] <- bs_norm_path(m$physical$groups[j, 1])
      pending <- ""
      next
    }
    done <- FALSE
    for (kind in c("read", "write", "sql")) {
      if (m[[kind]]$hit[j]) {
        g <- m[[kind]]$groups[j, ]
        bs_deps_add(d, if (kind == "read") "read" else "write", ref_of(g[1], g[2]), "log", number)
        done <- TRUE
        break
      }
    }
    if (done) next
    for (kind in c("append", "copy")) {
      if (m[[kind]]$hit[j]) {
        g <- m[[kind]]$groups[j, ]
        bs_deps_add(d, "read", ref_of(g[1], g[2]), "log", number)
        bs_deps_add(d, "write", ref_of(g[3], g[4]), "log", number)
        done <- TRUE
        break
      }
    }
    if (done) next
    for (kind in c("rtf", "pdf")) {
      if (m[[kind]]$hit[j]) {
        path <- bs_strip(m[[kind]]$groups[j, 1])
        if (!nzchar(path) && number < length(lines)) path <- bs_strip(bs_strip_line_number(lines[number + 1L]))
        path <- bs_strip(bs_rstrip(path, ")."))
        if (kind == "rtf" && nzchar(path)) {
          if (!grepl("\\.rtf$", path, ignore.case = TRUE, perl = TRUE) && number < length(lines) &&
              grepl("(*UCP)^\\s", lines[number + 1L], perl = TRUE)) {
            path <- paste0(path, bs_strip(bs_strip_line_number(lines[number + 1L])))
          }
          label <- bs_path_name(gsub("\\", "/", path, fixed = TRUE))
          ref <- bs_ref("OUTPUT", tolower(label))
          ref$label <- label
          bs_deps_add(d, "write", ref, "log", number)
        }
        if (nzchar(path)) d$ods_outputs[[length(d$ods_outputs) + 1L]] <- list(kind = kind, path = path)
        break
      }
    }
  }
  invisible()
}

# ---------------------------------------------------------------------------
# 2. Source evidence
# ---------------------------------------------------------------------------


bs_blank_ranges <- function(raw, starts, ends) {
  if (!length(starts)) return(raw)
  idx <- unlist(mapply(seq.int, starts, ends, SIMPLIFY = FALSE), use.names = FALSE)
  idx <- idx[raw[idx] != as.raw(0x0a)]
  raw[idx] <- as.raw(0x20)
  raw
}

# Split SAS source into statements (on semicolons outside quotes).
# Returns list(line = <int>, stmt = <chr>).
bs_split_statements <- function(source) {
  text <- enc2utf8(source)
  raw <- charToRaw(text)
  n <- length(raw)
  if (!n) return(list(line = integer(0), stmt = character(0)))
  # block comments, blanked keeping newlines
  m <- gregexpr("(?s)/\\*.*?\\*/", text, perl = TRUE, useBytes = TRUE)[[1]]
  if (m[1] > 0L) {
    raw <- bs_blank_ranges(raw, as.integer(m), as.integer(m) + attr(m, "match.length") - 1L)
    text <- rawToChar(raw)
  }
  # statement comments: (^|;)(\s*%?\*[^;]*;) - blank group 2
  m <- gregexpr("(?m)(^|;)(\\s*%?\\*[^;]*;)", text, perl = TRUE, useBytes = TRUE)[[1]]
  if (m[1] > 0L) {
    cs <- attr(m, "capture.start")[, 2]
    cl <- attr(m, "capture.length")[, 2]
    raw <- bs_blank_ranges(raw, cs, cs + cl - 1L)
    text <- rawToChar(raw)
  }
  # quotes and semicolons, left to right (an unclosed quote runs to the end)
  m <- gregexpr("'[^']*(?:'|\\z)|\"[^\"]*(?:\"|\\z)|;", text, perl = TRUE, useBytes = TRUE)[[1]]
  if (m[1] < 0L) return(list(line = integer(0), stmt = character(0)))
  semis <- as.integer(m)[attr(m, "match.length") == 1L & raw[pmax(1L, as.integer(m))] == as.raw(0x3b)]
  if (!length(semis)) return(list(line = integer(0), stmt = character(0)))
  seg_start <- c(1L, semis[-length(semis)] + 1L)
  seg_end <- semis - 1L
  b <- as.integer(raw)
  is_space <- b == 32L | (b >= 9L & b <= 13L) | (b >= 28L & b <= 31L)
  v <- seq_len(n)
  v[is_space] <- n + 1L
  nxt <- rev(cummin(rev(v)))
  first <- nxt[pmin(seg_start, n)]
  keep <- first <= seg_end
  if (!any(keep)) return(list(line = integer(0), stmt = character(0)))
  first <- first[keep]
  seg_end <- seg_end[keep]
  nl_cum <- cumsum(raw == as.raw(0x0a))
  line <- ifelse(first > 1L, nl_cum[pmax(first - 1L, 1L)], 0L) + 1L
  btext <- rawToChar(raw)
  Encoding(btext) <- "bytes"                       # byte offsets, whatever the characters
  stmts <- substring(btext, first, seg_end)
  Encoding(stmts) <- "UTF-8"
  wide <- grepl("[^\\x00-\\x7f]", stmts, perl = TRUE, useBytes = TRUE)
  narrow <- !wide
  stmts[narrow] <- gsub("[ \\t\\n\\r\\x0b\\x0c\\x1c-\\x1f]+", " ",
                        sub("[ \\t\\n\\r\\x0b\\x0c\\x1c-\\x1f]+$", "", stmts[narrow], perl = TRUE, useBytes = TRUE),
                        perl = TRUE, useBytes = TRUE)
  if (any(wide)) stmts[wide] <- bs_squash(stmts[wide])
  ok <- nzchar(stmts)
  list(line = as.integer(line[ok]), stmt = stmts[ok])
}

# Remove (keep=...) style option lists so only dataset names remain.
bs_strip_dataset_options <- function(text) {
  repeat {
    nxt <- gsub("\\([^()]*\\)", "", text, perl = TRUE)
    if (identical(nxt, text)) break
    text <- nxt
  }
  text <- gsub(")", "", text, fixed = TRUE)
  sub("\\(.*$", "", text, perl = TRUE)
}

BS_DATASET_TOKEN <- bs_rx("(?<![\\w.&])", BS_DS_REF, "(?![\\w.])")

bs_dataset_names <- function(text) {
  text <- gsub(bs_rx("\\b\\w+\\s*=\\s*\\S+"), " ", bs_strip_dataset_options(text), perl = TRUE)
  toks <- regmatches(text, gregexpr(BS_DATASET_TOKEN, text, perl = TRUE))[[1]]
  toks[!toupper(toks) %in% BS_OPTION_KEYWORDS]
}

bs_resolve_macro_vars <- function(text, macro_vars) {
  if (!grepl("&", text, fixed = TRUE)) return(text)
  bs_gsub_fn(bs_rx("&(\\w+)\\.?"), text, function(full, g) {
    key <- toupper(g[1])
    if (key %in% names(macro_vars)) macro_vars[[key]] else full
  })
}

BS_FROM_RE <- bs_rx("(?i)\\b(?:from|join)\\s+(", BS_DS_REF, ")(?:\\s*\\([^)]*\\))?(?:\\s+(?:as\\s+)?\\w+)?",
                    "((?:\\s*,\\s*", BS_DS_REF, "(?:\\s*\\([^)]*\\))?(?:\\s+(?:as\\s+)?\\w+)?)*)")
BS_UNRESOLVED_HEADS <- c("data", "set", "merge", "update", "modify", "proc", "create",
                         "insert", "output", "select", "from")

# Add SOURCE evidence to d and return the libref map the program defines.
bs_parse_source <- function(source, d, shared_librefs = character(0)) {
  librefs <- shared_librefs
  macro_vars <- character(0)
  step <- ""
  ref_of <- function(token) {
    dot <- regexpr("\\.[^.]*$", token)
    if (dot > 0L) {
      lib <- substring(token, 1L, dot - 1L)
      mem <- substring(token, dot + 1L)
    } else {
      lib <- ""
      mem <- token
    }
    lib <- toupper(if (nzchar(lib)) lib else "WORK")
    phys <- if (lib %in% names(librefs)) librefs[[lib]] else ""
    bs_ref(lib, toupper(mem), phys)
  }
  st <- bs_split_statements(source)
  for (i in seq_along(st$stmt)) {
    line <- st$line[i]
    stmt <- bs_resolve_macro_vars(st$stmt[i], macro_vars)
    sp <- regexpr(" ", stmt, fixed = TRUE)
    head_raw <- if (sp > 0L) substring(stmt, 1L, sp - 1L) else stmt
    head <- tolower(head_raw)
    rest <- bs_strip(substring(stmt, nchar(head) + 1L))

    if (head == "%let") {
      g <- bs_re_search(bs_rx("^(\\w+)\\s*=\\s*(.*)$"), rest)
      if (!is.null(g)) macro_vars[[toupper(g[2])]] <- bs_strip(bs_strip(g[3]), "'\"")
      next
    }
    if (head == "libname") {
      g <- bs_re_search(bs_rx("^(", BS_DS_NAME, ")\\s+(?:\\w+\\s+)?(['\"])(.+?)\\2"), rest)
      if (!is.null(g)) {
        librefs[[toupper(g[2])]] <- bs_norm_path(g[4])
      } else if (grepl(bs_rx("^", BS_DS_NAME, "\\s+(?:\\w+\\s+)?\\("), rest, perl = TRUE)) {
        first_word <- strsplit(bs_strip(rest), "(*UCP)\\s+", perl = TRUE)[[1]][1]
        d$warnings <- c(d$warnings, sprintf("line %d: concatenated libref not resolved: %s", line, toupper(first_word)))
      }
      next
    }
    if (grepl("&", stmt, fixed = TRUE) && head %in% BS_UNRESOLVED_HEADS) {
      d$warnings <- c(d$warnings, sprintf("line %d: unresolved macro reference, not parsed: %s", line, substr(stmt, 1L, 80L)))
      next
    }
    if (grepl(bs_rx("(?i)^(run|quit)(\\s+cancel)?$"), stmt, perl = TRUE)) {
      step <- ""
      next
    }
    if (head == "data" && step != "sql") {
      step <- "data"
      for (name in bs_dataset_names(rest)) bs_deps_add(d, "write", ref_of(name), "source", line)
      next
    }
    if (head == "proc") {
      sp2 <- regexpr(" ", rest, fixed = TRUE)
      proc_name <- tolower(if (sp2 > 0L) substring(rest, 1L, sp2 - 1L) else rest)
      step <- if (proc_name == "sql") "sql" else paste0("proc:", proc_name)
      options <- substring(rest, nchar(proc_name) + 1L)
      data_in <- bs_re_search(bs_rx("(?i)\\bdata\\s*=\\s*(", BS_DS_REF, ")"), options)
      data_out <- bs_re_search(bs_rx("(?i)\\bout\\s*=\\s*(", BS_DS_REF, ")"), options)
      base <- bs_re_search(bs_rx("(?i)\\bbase\\s*=\\s*(", BS_DS_REF, ")"), options)
      if (!is.null(data_in)) bs_deps_add(d, "read", ref_of(data_in[2]), "source", line)
      if (!is.null(base)) {
        bs_deps_add(d, "read", ref_of(base[2]), "source", line)
        bs_deps_add(d, "write", ref_of(base[2]), "source", line)
      }
      if (!is.null(data_out)) {
        bs_deps_add(d, "write", ref_of(data_out[2]), "source", line)
      } else if (proc_name == "sort" && !is.null(data_in)) {
        bs_deps_add(d, "write", ref_of(data_in[2]), "source", line)
      }
      next
    }
    if (step == "data" && head %in% c("set", "merge", "update", "modify")) {
      for (name in bs_dataset_names(rest)) bs_deps_add(d, "read", ref_of(name), "source", line)
      next
    }
    if (startsWith(step, "proc") && head %in% c("output", "tables", "table")) {
      g <- bs_re_search(bs_rx("(?i)\\bout\\s*=\\s*(", BS_DS_REF, ")"), rest)
      if (!is.null(g)) bs_deps_add(d, "write", ref_of(g[2]), "source", line)
      next
    }
    if (step == "sql") {
      target <- bs_re_search(bs_rx("(?i)^(?:create\\s+table|insert\\s+into)\\s+(", BS_DS_REF, ")"), stmt)
      if (!is.null(target)) bs_deps_add(d, "write", ref_of(target[2]), "source", line)
      m <- gregexpr(BS_FROM_RE, stmt, perl = TRUE)[[1]]
      if (m[1] > 0L) {
        cs <- attr(m, "capture.start")
        cl <- attr(m, "capture.length")
        for (k in seq_along(m)) {
          first <- substring(stmt, cs[k, 1], cs[k, 1] + cl[k, 1] - 1L)
          more <- if (cl[k, 2] > 0L) substring(stmt, cs[k, 2], cs[k, 2] + cl[k, 2] - 1L) else ""
          names_k <- c(first, bs_re_findall(bs_rx(",\\s*(", BS_DS_REF, ")"), more))
          for (name in names_k) {
            if (!tolower(name) %in% c("select", "where", "connection")) {
              bs_deps_add(d, "read", ref_of(name), "source", line)
            }
          }
        }
      }
    }
  }
  librefs
}

# ---------------------------------------------------------------------------
# 3. Study scan, with a parse cache (02 · B7)
# ---------------------------------------------------------------------------

.bs_deps_cache <- new.env(parent = emptyenv())
.bs_deps_cache$entries <- new.env(hash = TRUE, parent = emptyenv())
.bs_deps_cache$order <- character(0)
.bs_deps_cache$parse_count <- 0L
BS_DEPS_CACHE_MAX <- 8192L

bs_clear_deps_cache <- function() {
  .bs_deps_cache$entries <- new.env(hash = TRUE, parent = emptyenv())
  .bs_deps_cache$order <- character(0)
  invisible()
}

bs_sig <- function(path, size, mtime) {
  if (is.null(path) || !nzchar(path)) return("|0|0")
  if (is.na(size)) return(paste0(path, "|0|0"))
  paste0(path, "|", format(size, scientific = FALSE), "|", sprintf("%.6f", as.numeric(mtime)))
}

bs_stat_sig <- function(path) {
  if (is.null(path) || !nzchar(path)) return("|0|0")
  info <- file.info(path, extra_cols = FALSE)
  bs_sig(path, info$size, info$mtime)
}

bs_is_file <- function(path) file.exists(path) & !dir.exists(path)

# <base>.log beside the program, then debug/<base>.log - DoLoup's two tiers.
bs_find_log <- function(program) {
  sep <- bs_sep()
  candidates <- c(bs_with_suffix(program, ".log"),
                  paste0(bs_path_parent(program), sep, "debug", sep, bs_path_stem(bs_path_name(program)), ".log"))
  for (cand in candidates) if (bs_is_file(cand)) return(cand)
  NULL
}

bs_is_link <- function(path) nzchar(Sys.readlink(path))

bs_dir_candidates <- function(names) {
  output <- "\\.(log|lst|rtf|pdf|txt|csv|xpt|sas7bdat|sas7bcat|xlsx|xls|docx|doc|png|jpg|html|htm|out|rds|rda|rdata|parquet|json|xml|zip|gz)$"
  names[!startsWith(names, ".") & !tolower(names) %in% BS_SKIP_DIRS & !grepl(output, names, ignore.case = TRUE, perl = TRUE)]
}

bs_match_names <- function(want, entries, windows = bs_is_windows()) {
  if (windows) match(tolower(want), tolower(entries)) else match(want, entries)
}

bs_list_study <- function(root, language = "sas") {
  sep <- bs_sep()
  out <- list()
  visited <- new.env(hash = TRUE, parent = emptyenv())
  walk <- function(dir, depth = 0L) {
    if (depth > 64L) {
      bs_log("Skipped folder beyond scan depth 64: ", dir)
      return(invisible(NULL))
    }
    canonical <- normalizePath(dir, winslash = "/", mustWork = FALSE)
    if (bs_is_windows()) canonical <- tolower(canonical)
    if (!nzchar(canonical) || exists(canonical, envir = visited, inherits = FALSE)) return(invisible(NULL))
    assign(canonical, TRUE, envir = visited)
    entries <- list.files(dir, all.files = TRUE, no.. = TRUE)
    if (!length(entries)) return()
    full_paths <- function(names) {
      if (!length(names)) return(character(0))
      if (endsWith(dir, sep)) paste0(dir, names) else paste0(dir, sep, names)
    }
    extension <- switch(language, sas = "\\.sas$", r = "\\.r$", python = "\\.py$")
    scripts <- entries[grepl(extension, entries, ignore.case = TRUE, perl = TRUE)]
    candidates <- bs_dir_candidates(entries)
    stat_names <- unique(c(scripts, candidates))
    info <- file.info(full_paths(stat_names), extra_cols = FALSE)
    script_info <- info[match(scripts, stat_names), , drop = FALSE]
    files <- scripts[!is.na(script_info$isdir) & !script_info$isdir]
    files <- files[bs_order_lower(files)]
    if (length(files)) {
      paths <- full_paths(files)
      program_info <- info[match(files, stat_names), , drop = FALSE]
      want <- paste0(tools::file_path_sans_ext(files), ".log")
      sibling <- !is.na(bs_match_names(want, entries))
      logs <- rep(NA_character_, length(files))
      sizes <- mtimes <- rep(NA_real_, length(files))
      # Preserve the candidate spelling used by bs_find_log, including debug.
      logs[sibling] <- vapply(paths[sibling], bs_with_suffix, character(1), suffix = ".log")
      debug <- paste0(bs_path_parent(paths[1]), sep, "debug")
      debug_entries <- NULL
      find_debug <- function(at) {
        if (!length(at) || is.na(bs_match_names("debug", entries))) return(integer(0))
        if (is.null(debug_entries)) debug_entries <<- list.files(debug, all.files = TRUE, no.. = TRUE)
        at[!is.na(bs_match_names(want[at], debug_entries))]
      }
      found <- find_debug(which(!sibling))
      logs[found] <- paste0(debug, sep, want[found])
      present <- which(!is.na(logs))
      if (length(present)) {
        log_info <- file.info(logs[present], extra_cols = FALSE)
        valid <- !is.na(log_info$isdir) & !log_info$isdir
        sizes[present[valid]] <- log_info$size[valid]
        mtimes[present[valid]] <- as.numeric(log_info$mtime[valid])
        invalid <- present[!valid]
        logs[invalid] <- NA_character_
        # A sibling named .log may be a directory; try debug in that case too.
        fallback <- find_debug(invalid[sibling[invalid]])
        if (length(fallback)) {
          debug_paths <- paste0(debug, sep, want[fallback])
          log_info <- file.info(debug_paths, extra_cols = FALSE)
          valid <- !is.na(log_info$isdir) & !log_info$isdir
          at <- fallback[valid]
          logs[at] <- debug_paths[valid]
          sizes[at] <- log_info$size[valid]
          mtimes[at] <- as.numeric(log_info$mtime[valid])
        }
      }
      out[[length(out) + 1L]] <<- data.frame(path = paths, size = program_info$size,
        mtime = as.numeric(program_info$mtime), log = logs, log_size = sizes,
        log_mtime = mtimes, stringsAsFactors = FALSE)
    }
    dir_info <- info[match(candidates, stat_names), , drop = FALSE]
    dirs <- bs_sort_str(candidates[!is.na(dir_info$isdir) & dir_info$isdir])
    for (sub in dirs) {
      path <- full_paths(sub)
      if (!bs_is_link(path)) walk(path, depth + 1L)
    }
  }
  walk(root)
  if (!length(out)) return(data.frame(path = character(0), size = numeric(0), mtime = numeric(0),
    log = character(0), log_size = numeric(0), log_mtime = numeric(0)))
  result <- do.call(rbind, out)
  rownames(result) <- NULL
  result
}

bs_iter_programs <- function(root, language = "sas") bs_list_study(root, language)$path

bs_read_source <- function(path) bs_read_text(path, universal_newlines = TRUE)

# Collect deps for every .sas program under root; setup files are scanned
# first for shared librefs and are not themselves programs.
bs_scan_study <- function(root, use_logs = TRUE, setup_names = BS_DEFAULT_SETUP_NAMES, language = "sas", progress = NULL, paths = NULL, listing = NULL, log_progress = NULL) {
  if (!bs_valid_language(language)) bs_value_error("language must be sas, r or python")
  if (language != "sas") setup_names <- character(0)
  setup_names <- tolower(unlist(setup_names))
  if (is.null(listing) && is.null(paths)) listing <- bs_list_study(root, language)
  all_paths <- if (!is.null(listing)) listing$path else paths
  shared <- character(0)
  base_names <- bs_path_name(all_paths)
  for (k in seq_along(all_paths)) {
    if (tolower(base_names[k]) %in% setup_names) {
      d <- bs_new_deps(base_names[k], all_paths[k])
      shared <- bs_parse_source(bs_read_source(all_paths[k]), d, shared)
    }
  }
  shared_sig <- if (length(shared)) {
    o <- order(names(shared), method = "radix")
    digest::digest(paste(names(shared)[o], shared[o], sep = "=", collapse = "\n"), algo = "sha1", serialize = FALSE)
  } else "none"
  programs <- list()
  seen <- new.env(hash = TRUE, parent = emptyenv())
  lnames <- tolower(base_names)
  skip <- language == "sas" & (lnames %in% setup_names | grepl("autoexec", lnames, fixed = TRUE))
  # Find each program's log once up front so the log total is known before parsing.
  logs <- vector("list", length(all_paths))
  if (isTRUE(use_logs)) {
    for (k in which(!skip)) {
      logs[k] <- list(if (is.null(listing)) bs_find_log(all_paths[k]) else if (!is.na(listing$log[k])) listing$log[k] else NULL)
    }
  }
  has_log <- !vapply(logs, is.null, logical(1))
  logs_total <- sum(has_log)
  logs_done <- 0L
  if (!is.null(log_progress)) log_progress(0L, logs_total)
  for (k in seq_along(all_paths)) {
    path <- all_paths[k]
    if (skip[k]) {
      if (!is.null(progress)) progress(k, length(all_paths))
      next
    }
    mtimes <- NULL
    log <- logs[[k]]
    if (is.null(listing)) {
      program_sig <- bs_stat_sig(path)
      log_sig <- bs_stat_sig(log)
    } else {
      program_sig <- bs_sig(path, listing$size[k], listing$mtime[k])
      log_sig <- bs_sig(log, listing$log_size[k], listing$log_mtime[k])
      mtimes <- c(listing$log_mtime[k], listing$mtime[k])
    }
    key <- paste(program_sig, log_sig, shared_sig, isTRUE(use_logs), language, sep = "#")
    cached <- .bs_deps_cache$entries[[key]]
    if (is.null(cached)) {
      cached <- bs_parse_program(path, log, shared, language, mtimes = mtimes)
      .bs_deps_cache$entries[[key]] <- cached
      order <- c(.bs_deps_cache$order, key)
      if (length(order) > BS_DEPS_CACHE_MAX) {
        drop <- seq_len(length(order) - BS_DEPS_CACHE_MAX)
        rm(list = order[drop], envir = .bs_deps_cache$entries)
        order <- order[-drop]
      }
      .bs_deps_cache$order <- order
    }
    deps <- cached
    lower_name <- tolower(deps$name)
    count <- if (is.null(seen[[lower_name]])) 0L else seen[[lower_name]]
    seen[[lower_name]] <- count + 1L
    if (count) {
      deps$warnings <- c(deps$warnings, sprintf("duplicate program name in %s; keyed as %s",
                                                bs_path_parent(path), deps$name))
    }
    programs[[length(programs) + 1L]] <- deps
    if (has_log[k]) {
      logs_done <- logs_done + 1L
      if (!is.null(log_progress)) log_progress(logs_done, logs_total)
    }
    if (!is.null(progress)) progress(k, length(all_paths))
  }
  bs_disambiguate(programs)
}

# Literal file arguments and simple path bindings, with original source lines.
bs_parse_code_io <- function(source, d, language) {
  quoted <- "(?:\"(?:\\\\.|[^\"\\\\])*\"|'(?:\\\\.|[^'\\\\])*')"
  args <- paste0("(?<args>\\((?:[^()\"'#]|", quoted, "|(?&args))*\\))")
  prefix <- "(?:[A-Za-z_][\\w.]*(?:::|\\.))?"
  identifier <- if (language == "r") "(?:[A-Za-z_]|\\.(?![0-9]))[\\w.]*" else "[A-Za-z_]\\w*"
  functions <- BS_CODE_IO_FUNCTIONS[[language]]
  lines <- strsplit(source, "\n", fixed = TRUE)[[1]]
  lines <- gsub(bs_rx(quoted, "(*SKIP)(*F)|#.*$"), "", lines, perl = TRUE)
  text <- paste(lines, collapse = "\n")
  line_starts <- c(1L, cumsum(nchar(lines) + 1L) + 1L)
  # Record bindings in source order; a later non-literal assignment invalidates
  # an earlier literal. Calls never borrow values assigned further down the file.
  bindings <- list()
  assignment <- bs_rx(quoted, "(*SKIP)(*F)|(?:^|[;\n])\\h*", identifier, "\\h*(?:<-|=(?!=))\\h*")
  matches <- gregexpr(assignment, text, perl = TRUE)[[1]]
  for (j in which(matches > 0L)) {
    head <- substr(text, matches[j], matches[j] + attr(matches, "match.length")[j] - 1L)
    name <- sub(bs_rx("^[;\n]?\\h*(", identifier, ")\\h*(?:<-|=)\\h*$"), "\\1", head, perl = TRUE)
    rhs <- substring(text, matches[j] + attr(matches, "match.length")[j])
    literal <- regmatches(rhs, regexpr(paste0("^", quoted), rhs, perl = TRUE))
    value <- NULL
    if (length(literal) && nzchar(literal) &&
        grepl("^\\h*(?:[;\n]|$)", substring(rhs, nchar(literal) + 1L), perl = TRUE)) {
      value <- substring(literal, 2L, nchar(literal) - 1L)
    }
    bindings[[length(bindings) + 1L]] <- list(name = name, at = matches[j], value = value)
  }
  split_args <- function(inner) {
    chars <- strsplit(inner, "", fixed = TRUE)[[1]]
    quote <- ""; escaped <- FALSE; depth <- 0L; start <- 1L; parts <- character(0)
    for (i in seq_along(chars)) {
      ch <- chars[i]
      if (nzchar(quote)) {
        if (escaped) escaped <- FALSE
        else if (ch == "\\") escaped <- TRUE
        else if (ch == quote) quote <- ""
      } else if (ch %in% c("'", '"')) quote <- ch
      else if (ch %in% c("(", "[", "{")) depth <- depth + 1L
      else if (ch %in% c(")", "]", "}")) depth <- depth - 1L
      else if (ch == "," && depth == 0L) {
        parts <- c(parts, substr(inner, start, i - 1L)); start <- i + 1L
      }
    }
    c(parts, substring(inner, start))
  }
  for (kind in names(functions)) {
    pattern <- bs_rx(quoted, "(*SKIP)(*F)|(?<![\\w.])", prefix, "(?:", functions[[kind]], ")\\s*", args)
    positions <- gregexpr(pattern, text, perl = TRUE)[[1]]
    calls <- regmatches(text, list(positions))[[1]]
    for (j in which(positions > 0L)) {
      call <- calls[j]
      inner <- substring(call, regexpr("(", call, fixed = TRUE)[1] + 1L, nchar(call) - 1L)
      values <- character(0)
      for (argument in split_args(inner)) {
        argument <- trimws(sub(bs_rx("^\\s*", identifier, "\\s*=(?!=)\\s*"), "", argument, perl = TRUE))
        if (grepl(paste0("^", quoted, "$"), argument, perl = TRUE)) {
          values <- c(values, substring(argument, 2L, nchar(argument) - 1L))
        } else if (grepl(bs_rx("^", identifier, "$"), argument, perl = TRUE)) {
          known <- Filter(function(b) b$name == argument && b$at < positions[j], bindings)
          if (length(known)) values <- c(values, known[[length(known)]]$value)
        }
      }
      if (!length(values)) next
      paths <- values[tolower(tools::file_ext(values)) %in% BS_DATASET_EXTS]
      if (!length(paths)) next
      value <- paths[1]
      value <- gsub("\\", "/", value, fixed = TRUE)
      if (nzchar(bs_path_name(value))) {
        ref <- bs_file_ref(value)
        bs_deps_add(d, kind, ref, "source", findInterval(positions[j], line_starts))
      }
    }
  }
  invisible(d)
}

bs_code_log_output <- function(line) {
  pattern <- bs_rx("^\\s*Created:\\s+(.+?)(\\s+\\(\\d+ rows?, \\d+ variables?\\))?\\s*$")
  match <- regmatches(line, regexec(pattern, line, perl = TRUE))[[1]]
  if (!length(match)) return(NULL)
  path <- gsub("\\", "/", match[2], fixed = TRUE)
  ext <- tolower(tools::file_ext(bs_path_name(path)))
  if (!ext %in% BS_OUTPUT_EXTS) return(NULL)
  list(kind = ext, path = path)
}

bs_parse_code_log <- function(log_text, d) {
  lines <- strsplit(log_text, "\n", fixed = TRUE)[[1]]
  pattern <- bs_rx("^\\s*(Read|Created):\\s+(.+?)(\\s+\\(\\d+ rows?, \\d+ variables?\\))?\\s*$")
  for (i in seq_along(lines)) {
    match <- regmatches(lines[i], regexec(pattern, lines[i], perl = TRUE))[[1]]
    if (!length(match)) next
    path <- gsub("\\", "/", match[3], fixed = TRUE)
    if (grepl("(?i)/[^/]+/Meta/[^/]+\\.rds$", path, perl = TRUE)) next
    output <- bs_code_log_output(lines[i])
    if (!is.null(output)) {
      label <- bs_path_name(output$path)
      ref <- bs_ref("OUTPUT", tolower(label))
      ref$label <- label
      bs_deps_add(d, "write", ref, "log", i)
      if (!any(vapply(d$ods_outputs, identical, logical(1), output))) {
        d$ods_outputs[[length(d$ods_outputs) + 1L]] <- output
      }
      next
    }
    label <- bs_path_name(path)
    if (!tolower(tools::file_ext(label)) %in% BS_DATASET_EXTS) next
    ref <- bs_file_ref(path)
    bs_deps_add(d, if (match[2] == "Read") "read" else "write", ref, "log", i)
  }
  invisible(d)
}

bs_parse_program <- function(path, log, shared, language = "sas", mtimes = NULL) {
  .bs_deps_cache$parse_count <- .bs_deps_cache$parse_count + 1L
  d <- bs_new_deps(bs_path_name(path), path)
  if (language == "sas") bs_parse_source(bs_read_source(path), d, shared)
  else bs_parse_code_io(bs_read_source(path), d, language)
  if (!is.null(log)) {
    d$log_path <- log
    d$log_used <- TRUE
    d$log_state <- "current"
    if (is.null(mtimes)) mtimes <- as.numeric(file.info(c(log, path), extra_cols = FALSE)$mtime)
    if (mtimes[1] < mtimes[2]) {
      d$log_state <- "stale"
      d$warnings <- c(d$warnings, "log is older than the program; log evidence may be stale")
    }
    if (language == "sas") bs_parse_log(bs_read_source(log), d)
    else bs_parse_code_log(bs_read_source(log), d)
  }
  bs_deps_list(d)
}

# Two programs with one file name in different folders get folder-qualified names.
bs_disambiguate <- function(programs) {
  lower <- vapply(programs, function(p) tolower(p$name), character(1))
  counts <- table(lower)
  for (i in seq_along(programs)) {
    if (counts[[lower[i]]] > 1L) {
      programs[[i]]$name <- paste0(bs_path_name(bs_path_parent(programs[[i]]$path)), "/", programs[[i]]$name)
    }
  }
  programs
}

# ---------------------------------------------------------------------------
# 4. Graph and plan
# ---------------------------------------------------------------------------

# {(producer, consumer): {dataset label: evidence sources}}, vectorised:
# list(producer, consumer, label, log, source) - one row per (edge, dataset).
bs_build_edge_rows <- function(programs) {
  pnames <- vapply(programs, function(p) p$name, character(1))
  wk <- lapply(programs, function(p) names(p$writes))
  w_key <- unlist(wk, use.names = FALSE)
  w_prod <- rep(pnames, lengths(wk))
  rk <- lapply(programs, function(p) names(p$reads))
  r_key <- unlist(rk, use.names = FALSE)
  r_cons <- rep(pnames, lengths(rk))
  r_label <- unlist(lapply(programs, function(p) vapply(p$reads, function(ev) ev$label, character(1), USE.NAMES = FALSE)), use.names = FALSE)
  r_log <- unlist(lapply(programs, function(p) vapply(p$reads, function(ev) "log" %in% ev$sources, logical(1), USE.NAMES = FALSE)), use.names = FALSE)
  r_src <- unlist(lapply(programs, function(p) vapply(p$reads, function(ev) "source" %in% ev$sources, logical(1), USE.NAMES = FALSE)), use.names = FALSE)
  empty <- list(producer = character(0), consumer = character(0), label = character(0),
                log = logical(0), source = logical(0))
  if (!length(w_key) || !length(r_key)) return(empty)
  by_key <- split(seq_along(w_key), w_key)
  hits <- by_key[r_key]
  n_hits <- lengths(hits)
  ri <- rep(seq_along(r_key), n_hits)
  wi <- unlist(hits, use.names = FALSE)
  if (!length(ri)) return(empty)
  out <- list(producer = w_prod[wi], consumer = r_cons[ri], label = r_label[ri], log = r_log[ri], source = r_src[ri])
  keep <- out$producer != out$consumer          # update-in-place is not a dependency
  lapply(out, `[`, keep)
}

# Iterative Tarjan over integer node ids 1..n; adj: list of integer vectors
# (children sorted by position). Returns a list of integer vectors (sorted).
bs_strongly_connected <- function(n, adj) {
  index <- rep(NA_integer_, n)
  low <- integer(n)
  on_stack <- logical(n)
  stack <- integer(n)
  stack_pos <- integer(n)
  sp <- 0L
  result <- list()
  counter <- 0L
  work_node <- integer(n)
  work_pos <- integer(n)
  wp <- 0L
  for (root in seq_len(n)) {
    if (!is.na(index[root])) next
    index[root] <- counter; low[root] <- counter; counter <- counter + 1L
    sp <- sp + 1L; stack[sp] <- root; stack_pos[root] <- sp; on_stack[root] <- TRUE
    wp <- wp + 1L; work_node[wp] <- root; work_pos[wp] <- 0L
    while (wp > 0L) {
      node <- work_node[wp]
      children <- adj[[node]]
      advanced <- FALSE
      pos <- work_pos[wp]
      while (pos < length(children)) {
        pos <- pos + 1L
        child <- children[pos]
        if (is.na(index[child])) {
          work_pos[wp] <- pos
          index[child] <- counter; low[child] <- counter; counter <- counter + 1L
          sp <- sp + 1L; stack[sp] <- child; stack_pos[child] <- sp; on_stack[child] <- TRUE
          wp <- wp + 1L; work_node[wp] <- child; work_pos[wp] <- 0L
          advanced <- TRUE
          break
        }
        if (on_stack[child]) low[node] <- min(low[node], index[child])
      }
      if (advanced) next
      work_pos[wp] <- pos
      wp <- wp - 1L
      if (wp > 0L) {
        parent <- work_node[wp]
        low[parent] <- min(low[parent], low[node])
      }
      if (low[node] == index[node]) {
        top <- stack_pos[node]
        members <- stack[top:sp]
        on_stack[members] <- FALSE
        sp <- top - 1L
        result[[length(result) + 1L]] <- sort(members)
      }
    }
  }
  result
}

# Order the selected programs (default: all). Mirrors sasdeps.plan_run.
bs_plan_run <- function(programs, selected = NULL, mode = "dependency", manual_order = NULL,
                        domain_order = NULL, overrides = NULL, class_map = NULL) {
  all_names <- vapply(programs, function(p) p$name, character(1))
  sel <- if (is.null(selected)) all_names else as.character(unlist(selected))
  sel <- sel[sel %in% all_names]
  names_v <- sel[bs_order_lower(sel)]
  order_cfg <- if (is.null(domain_order)) bs_standard_domain_order() else domain_order
  uniq <- unique(names_v)          # duplicates in `selected` collapse like Python's dicts
  nn <- length(uniq)
  last_i <- if (anyDuplicated(names_v) == 0L) seq_len(nn) - 1L
            else vapply(uniq, function(n) max(which(names_v == n)) - 1L, integer(1), USE.NAMES = FALSE)
  progs <- programs[match(uniq, all_names)]
  short_v <- sub("^.*/", "", uniq)
  cc <- bs_classify_many(vapply(progs, function(p) p$path, character(1)),
                         lapply(progs, bs_writes_librefs), overrides, class_map)
  cls <- cc$cls
  src <- cc$src
  rk <- bs_rank_many(short_v, cls, order_cfg)
  grp <- rk$label
  rank_mat <- cbind(unname(BS_CLASS_ORDER[cls]), rk$rank, last_i)
  rank_pos <- integer(nn)
  if (nn) rank_pos[order(rank_mat[, 1], rank_mat[, 2], rank_mat[, 3], rank_mat[, 4], rank_mat[, 5], method = "radix")] <- seq_len(nn)

  er <- bs_build_edge_rows(programs)
  ep <- match(er$producer, uniq)
  ec <- match(er$consumer, uniq)
  keep <- !is.na(ep) & !is.na(ec)
  er <- lapply(er, `[`, keep)
  ep <- ep[keep]
  ec <- ec[keep]
  pair_key <- paste(ep, ec)
  pairs <- !duplicated(pair_key)
  pa <- ep[pairs]
  pc <- ec[pairs]
  adj <- if (nn) split(pc, factor(pa, levels = seq_len(nn))) else list()
  adj <- lapply(adj, function(v) sort(unique(v)))
  # Tarjan iterates the nodes in `names` order, which is uniq's order.
  components <- bs_strongly_connected(nn, adj)
  comp_of <- integer(nn)
  for (ci in seq_along(components)) comp_of[components[[ci]]] <- ci
  nc <- length(components)
  comp_key <- vapply(components, function(m) min(rank_pos[m]), integer(1))
  ca <- comp_of[pa]
  cb <- comp_of[pc]
  cross <- ca != cb & !duplicated(paste(ca, cb))
  comp_adj <- if (nc) split(cb[cross], factor(ca[cross], levels = seq_len(nc))) else list()
  indegree <- tabulate(cb[cross], nbins = nc)
  level <- integer(nc)
  ready <- which(indegree == 0L)
  dep_idx <- vector("list", nc)
  k_out <- 0L
  while (length(ready)) {
    k <- which.min(comp_key[ready])
    comp <- ready[k]
    ready <- ready[-k]
    members <- components[[comp]]
    k_out <- k_out + 1L
    dep_idx[[k_out]] <- members[order(rank_pos[members])]
    for (nxt in comp_adj[[comp]]) {
      level[nxt] <- max(level[nxt], level[comp] + 1L)
      indegree[nxt] <- indegree[nxt] - 1L
      if (indegree[nxt] == 0L) ready <- c(ready, nxt)
    }
  }
  dep_i <- unlist(dep_idx[seq_len(k_out)], use.names = FALSE)
  dep_order <- uniq[dep_i]
  wave_v <- as.integer(level[comp_of])
  wave_num <- wave_v[dep_i]
  waves <- unname(split(dep_order, factor(wave_num, levels = sort(unique(wave_num)))))
  if (!length(dep_order)) waves <- list()

  if (identical(mode, "class")) {
    order_v <- uniq[order(rank_pos)]
  } else if (identical(mode, "manual") && length(manual_order)) {
    mo <- as.character(unlist(manual_order))
    order_v <- mo[mo %in% uniq]
    order_v <- c(order_v, dep_order[!dep_order %in% order_v])
  } else {
    mode <- "dependency"
    order_v <- dep_order
  }
  produced <- unique(unlist(lapply(programs, function(p) names(p$writes)), use.names = FALSE))
  unproduced <- list()
  for (i in seq_len(nn)) {
    reads <- progs[[i]]$reads
    if (!length(reads)) next
    labels <- vapply(reads[!names(reads) %in% produced], function(ev) ev$label, character(1), USE.NAMES = FALSE)
    if (length(labels)) unproduced[[uniq[i]]] <- bs_sort_str(unique(labels))
  }
  edge_list <- list()
  if (length(pa)) {
    groups_e <- split(seq_along(pair_key), factor(pair_key, levels = pair_key[pairs]))
    o <- order(rank_pos[pa], rank_pos[pc], method = "radix")
    edge_list <- lapply(o, function(j) {
      rows <- groups_e[[j]]
      labels <- bs_sort_str(unique(er$label[rows]))
      has_log <- any(er$log[rows])
      has_src <- any(er$source[rows])
      a <- pa[j]
      b <- pc[j]
      list(producer = uniq[a], consumer = uniq[b], datasets = labels,
           evidence = if (has_log && has_src) "both" else if (has_log) "log" else "source",
           crossesClass = BS_CLASS_ORDER[[cls[a]]] > BS_CLASS_ORDER[[cls[b]]])
    })
  }
  cycles <- lapply(Filter(function(c) length(c) > 1L, components), function(c) uniq[c])
  as_named <- function(v) { out <- as.list(v); names(out) <- uniq; out }
  list(order = order_v, waves = waves, edges = edge_list, cycles = cycles,
       unproduced_inputs = unproduced, classes = as_named(cls), class_sources = as_named(src),
       groups = as_named(grp), wave_of = as_named(wave_v), mode = mode)
}

bs_same_cycle <- function(cycles, a, b) any(vapply(cycles, function(c) a %in% c && b %in% c, logical(1)))

# (consumer, producer) for each edge whose consumer comes first.
bs_plan_violations <- function(plan, manual_order = NULL) {
  ord <- if (is.null(manual_order)) plan$order else as.character(unlist(manual_order))
  position <- list()
  for (i in seq_along(ord)) position[[ord[i]]] <- i - 1L
  found <- list()
  for (e in plan$edges) {
    if (!is.null(position[[e$producer]]) && !is.null(position[[e$consumer]]) &&
        position[[e$consumer]] < position[[e$producer]] &&
        !bs_same_cycle(plan$cycles, e$producer, e$consumer)) {
      found[[length(found) + 1L]] <- c(e$consumer, e$producer)
    }
  }
  if (length(found)) {
    keys <- vapply(found, function(f) position[[f[1]]], integer(1))
    found <- found[order(keys, method = "radix")]
  }
  found
}

bs_plan_as_list <- function(plan) {
  list(
    mode = plan$mode,
    order = bs_arr(plan$order),
    waves = lapply(plan$waves, bs_arr),
    edges = lapply(plan$edges, function(e) list(producer = e$producer, consumer = e$consumer,
                                                 datasets = bs_arr(e$datasets), evidence = e$evidence,
                                                 crossesClass = e$crossesClass)),
    cycles = lapply(plan$cycles, bs_arr),
    externalInputs = if (length(plan$unproduced_inputs)) lapply(plan$unproduced_inputs, bs_arr) else bs_obj(),
    classes = if (length(plan$classes)) plan$classes else bs_obj(),
    classSources = if (length(plan$class_sources)) plan$class_sources else bs_obj(),
    groups = if (length(plan$groups)) plan$groups else bs_obj(),
    waveOf = if (length(plan$wave_of)) plan$wave_of else bs_obj(),
    violations = lapply(bs_plan_violations(plan), function(v) list(consumer = v[1], producer = v[2]))
  )
}

bs_reach <- function(adj, start) {
  seen <- character(0)
  stack <- start
  while (length(stack)) {
    node <- stack[length(stack)]
    stack <- stack[-length(stack)]
    if (!node %in% seen) {
      seen <- c(seen, node)
      stack <- c(stack, adj[[node]])
    }
  }
  seen
}

# start plus everything that consumes its outputs, in plan order.
bs_downstream <- function(plan, start) {
  adj <- list()
  for (e in plan$edges) adj[[e$producer]] <- union(adj[[e$producer]], e$consumer)
  reach <- bs_reach(adj, start)
  plan$order[plan$order %in% reach]
}

# start plus everything it depends on, in plan order.
bs_upstream <- function(plan, start) {
  adj <- list()
  for (e in plan$edges) adj[[e$consumer]] <- union(adj[[e$consumer]], e$producer)
  reach <- bs_reach(adj, start)
  plan$order[plan$order %in% reach]
}

# Programs to re-run: no log, program newer than its log, an upstream log
# newer than theirs, or an upstream program that is itself stale.
bs_stale_programs <- function(plan, programs) {
  by_name <- programs
  names(by_name) <- vapply(programs, function(p) p$name, character(1))
  stamp <- function(p) {
    if (!nzchar(p$log_path)) return(0)
    mt <- file.info(p$log_path, extra_cols = FALSE)$mtime
    if (is.na(mt)) 0 else as.numeric(mt)
  }
  stale <- character(0)
  for (name in plan$order) {
    prog <- by_name[[name]]
    if (!nzchar(prog$log_path) || prog$log_state == "stale") stale <- c(stale, name)
  }
  for (e in plan$edges) {
    if (stamp(by_name[[e$producer]]) > stamp(by_name[[e$consumer]])) stale <- c(stale, e$consumer)
  }
  changed <- TRUE
  while (changed) {
    changed <- FALSE
    for (e in plan$edges) {
      if (e$producer %in% stale && !e$consumer %in% stale) {
        stale <- c(stale, e$consumer)
        changed <- TRUE
      }
    }
  }
  plan$order[plan$order %in% stale]
}
