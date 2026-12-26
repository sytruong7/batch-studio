# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio (R Shiny edition) - program class and CDISC domain rank.
# Port of python/classify.py, adapted from DoLoup's classification and domain order.

BS_CLASSES <- c("sdtm", "adam", "tlf", "other")
BS_CLASS_ORDER <- c(sdtm = 0L, adam = 1L, tlf = 2L, other = 3L)
BS_CLASS_LABELS <- c(sdtm = "SDTM", adam = "ADaM", tlf = "TLF", other = "Other")

BS_STANDARD_GROUPS <- list(
  sdtm = list(
    list("Trial Design", c("TA", "TD", "TE", "TI", "TM", "TS", "TV")),
    list("Special-Purpose", c("DM", "CO", "SE", "SV")),
    list("Interventions", c("CM", "AG", "EC", "EX", "ML", "PR", "SU")),
    list("Events", c("AE", "BE", "CE", "DS", "DV", "HO", "MH")),
    list("Findings", c("BS", "CP", "CV", "DA", "DD", "EG", "FT", "GF", "IE", "IS", "LB", "MB",
                       "MI", "MK", "MS", "NV", "OE", "PC", "PE", "PP", "RE", "RP", "RS", "SC",
                       "SS", "TR", "TU", "UR", "VS")),
    list("Findings About", c("FA", "SR"))
  ),
  adam = list(
    list("ADSL - Subject-Level Analysis Dataset", c("ADSL")),
    list("BDS - Basic Data Structure", c("ADLB", "ADVS", "ADEG", "ADPE", "ADQS", "ADEFF", "ADRESP",
                                         "ADRS", "ADTR", "ADTU", "ADPC", "ADPP", "ADPD", "ADPRO",
                                         "ADSUMMARY", "ADPOOL", "ADTLF", "ADAM_BDS")),
    list("BDS-TTE - Basic Data Structure - Time-to-Event", c("ADTTE", "ADAM_TTE")),
    list("BDS-NCA - Basic Data Structure - Non-Compartmental Analysis", c("ADNCA")),
    list("BDS-POPPK - Basic Data Structure - Population PK", c("ADPPK", "ADPOPPK")),
    list("OCCDS - Occurrences Data Structure", c("ADCM", "ADMH", "ADPR", "ADSU", "ADDS", "ADEX",
                                                 "ADEC", "ADAM_OCCDS")),
    list("OCCDS-AE - Occurrences Data Structure - Adverse Events", c("ADAE")),
    list("ADaM Other - Other sponsor-defined ADaM datasets", c("ADAM_CUSTOM"))
  )
)
BS_SDTM_DOMAINS <- unlist(lapply(BS_STANDARD_GROUPS$sdtm, `[[`, 2))
BS_DEFAULT_CLASS_MAP <- list(sdtm = "sdtm", adam = "adam", tlf = "tlf", tfl = "tlf", tables = "tlf")
BS_DEFAULT_QC_PREFIXES <- c("v_", "qc_")
BS_UNKNOWN_GROUP <- 99L
BS_SECTION_KEYS <- list(
  sdtm = c("sdtm_domains", "sdtmDomains", "sdtm_sequence", "sdtmSequence"),
  adam = c("adam_datasets", "adamDatasets", "adam_sequence", "adamSequence")
)
BS_NAME_KEYS <- c("domain", "domainName", "dataset", "datasetName", "name")

# ---------------------------------------------------------------------------
# Class
# ---------------------------------------------------------------------------

bs_program_stem <- function(path_or_name) {
  bs_path_stem(bs_path_name(gsub("\\", "/", as.character(path_or_name), fixed = TRUE), windows = FALSE))
}

# PurePath(str(path).replace("\\", "/")).parts[:-1] (POSIX parts)
bs_path_dirs <- function(path) {
  p <- gsub("\\", "/", as.character(path), fixed = TRUE)
  parts <- strsplit(p, "/", fixed = TRUE)[[1]]
  parts <- parts[nzchar(parts) & parts != "."]
  if (startsWith(p, "/")) parts <- c("/", parts)
  if (length(parts) <= 1L) return(character(0))
  parts[-length(parts)]
}

# (class, source). First match wins: override, folder, name, output library, default.
bs_classify <- function(path, writes_librefs = character(0), overrides = NULL, class_map = NULL) {
  ov <- list()
  if (length(overrides)) {
    ov <- overrides
    names(ov) <- tolower(names(overrides))
  }
  name <- bs_path_name(gsub("\\", "/", path, fixed = TRUE), windows = FALSE)
  lname <- tolower(name)
  if (lname %in% names(ov) && bs_py_str(ov[[lname]]) %in% BS_CLASSES) {
    return(c(bs_py_str(ov[[lname]]), "override"))
  }
  cmap <- if (length(class_map)) class_map else BS_DEFAULT_CLASS_MAP
  fmap <- cmap
  names(fmap) <- tolower(names(cmap))
  parts <- tolower(bs_path_dirs(path))
  for (part in rev(parts)) {
    if (part %in% names(fmap)) {
      value <- bs_py_str(fmap[[part]])
      if (value %in% BS_CLASSES) return(c(value, "folder"))
    }
  }
  stem <- toupper(bs_strip_qc_prefix(bs_program_stem(name))$stem)
  if (startsWith(stem, "AD")) return(c("adam", "name"))
  if (grepl("^[TLFG]_", stem, perl = TRUE)) return(c("tlf", "name"))
  if (stem %in% BS_SDTM_DOMAINS || grepl("^SUPP[A-Z]{2}$", stem, perl = TRUE)) return(c("sdtm", "name"))
  libs <- toupper(as.character(writes_librefs))
  for (lib in c("SDTM", "ADAM")) {
    if (lib %in% libs) return(c(tolower(lib), "output"))
  }
  c("other", "default")
}

bs_strip_qc_prefix <- function(stem, prefixes = BS_DEFAULT_QC_PREFIXES) {
  for (prefix in prefixes) {
    if (startsWith(tolower(stem), tolower(prefix)) && nchar(stem) > nchar(prefix)) {
      return(list(stem = substring(stem, nchar(prefix) + 1L), qc = TRUE))
    }
  }
  list(stem = stem, qc = FALSE)
}

# ---------------------------------------------------------------------------
# Domain order configuration (DoLoup's domain_order.json shape)
# ---------------------------------------------------------------------------

bs_entry_name <- function(entry) {
  if (is.character(entry) && length(entry) == 1L) return(toupper(bs_strip(entry)))
  if (bs_is_obj(entry)) {
    for (key in BS_NAME_KEYS) {
      v <- bs_get(entry, key)
      if (!is.null(v) && bs_truthy(v) && nzchar(bs_strip(bs_py_str(v)))) return(toupper(bs_strip(bs_py_str(v))))
    }
  }
  ""
}

# Accept every alias DoLoup accepts; return {sdtm: [...], adam: [...], description}.
bs_normalize_domain_order <- function(payload) {
  if (!bs_is_obj(payload)) payload <- bs_obj()
  result <- list(sdtm = list(), adam = list())
  for (section in c("sdtm", "adam")) {
    rows <- list()
    for (k in BS_SECTION_KEYS[[section]]) {
      v <- bs_get(payload, k)
      if (is.list(v) && is.null(names(v))) { rows <- v; break }
    }
    seen <- character(0)
    out <- list()
    for (entry in rows) {
      name <- bs_entry_name(entry)
      if (!nzchar(name) || name %in% seen) next
      seen <- c(seen, name)
      group <- ""
      if (bs_is_obj(entry)) group <- bs_strip(bs_py_str(bs_or(bs_get(entry, "groupName"), bs_or(bs_get(entry, "category"), ""))))
      if (!nzchar(group)) group <- bs_standard_group(section, name)$name
      out[[length(out) + 1L]] <- list(name = name, groupName = group)
    }
    result[[section]] <- out
  }
  result$description <- bs_py_str(bs_or(bs_get(payload, "description"), ""))
  result
}

bs_standard_domain_order <- function() {
  out <- list()
  for (section in c("sdtm", "adam")) {
    rows <- list()
    for (g in BS_STANDARD_GROUPS[[section]]) {
      for (name in g[[2]]) rows[[length(rows) + 1L]] <- list(name = name, groupName = g[[1]])
    }
    out[[section]] <- rows
  }
  out
}

# <study>/.batchstudio/domain_order.json, else config/domain_order.json, else the CDISC standard.
bs_load_domain_order <- function(study_root = NULL, default_path = NULL) {
  candidates <- character(0)
  if (!is.null(study_root) && nzchar(study_root)) {
    candidates <- c(candidates, bs_path_join(study_root, ".batchstudio", "domain_order.json"))
  }
  if (!is.null(default_path) && nzchar(default_path)) candidates <- c(candidates, default_path)
  for (candidate in candidates) {
    if (file.exists(candidate) && !dir.exists(candidate)) {
      parsed <- tryCatch(bs_from_json(bs_read_text(candidate)), error = function(e) e)
      if (inherits(parsed, "error")) next
      order <- bs_normalize_domain_order(parsed)
      if (length(order$sdtm) || length(order$adam)) {
        order$source <- candidate
        return(order)
      }
    }
  }
  order <- bs_standard_domain_order()
  order$source <- "standard"
  order
}

bs_standard_group <- function(section, name) {
  groups <- BS_STANDARD_GROUPS[[section]]
  for (i in seq_along(groups)) {
    if (toupper(name) %in% groups[[i]][[2]]) return(list(index = i - 1L, name = groups[[i]][[1]]))
  }
  list(index = BS_UNKNOWN_GROUP, name = "")
}

bs_group_index <- function(section, group_name) {
  groups <- BS_STANDARD_GROUPS[[section]]
  for (i in seq_along(groups)) {
    if (tolower(groups[[i]][[1]]) == tolower(group_name)) return(i - 1L)
  }
  BS_UNKNOWN_GROUP - 1L
}

bs_base_name <- function(name, cls) {
  s <- bs_strip_qc_prefix(bs_program_stem(name))
  stem <- toupper(s$stem)
  if (cls == "sdtm" && grepl("^SUPP[A-Z]{2}$", stem, perl = TRUE)) return(list(stem = substring(stem, 5), qc = TRUE))
  list(stem = stem, qc = s$qc)
}

# (group, position, qc_flag) as an integer vector of length 3.
bs_domain_rank <- function(name, cls, order = NULL) {
  if (!cls %in% c("sdtm", "adam")) return(c(BS_UNKNOWN_GROUP, 0L, 0L))
  b <- bs_base_name(name, cls)
  rows <- (if (is.null(order)) bs_standard_domain_order() else order)[[cls]]
  for (position in seq_along(rows)) {
    row <- rows[[position]]
    if (identical(row$name, b$stem)) {
      group <- bs_group_index(cls, bs_or(row$groupName, ""))
      if (group >= BS_UNKNOWN_GROUP - 1L) group <- bs_standard_group(cls, b$stem)$index
      return(c(as.integer(group), position - 1L, as.integer(b$qc)))
    }
  }
  c(bs_standard_group(cls, b$stem)$index, 999L, as.integer(b$qc))
}

bs_group_label <- function(name, cls, order = NULL) {
  if (!cls %in% c("sdtm", "adam")) return(unname(if (cls %in% names(BS_CLASS_LABELS)) BS_CLASS_LABELS[[cls]] else "Program"))
  b <- bs_base_name(name, cls)
  rows <- (if (is.null(order)) bs_standard_domain_order() else order)[[cls]]
  for (row in rows) {
    if (identical(row$name, b$stem) && bs_truthy(row$groupName)) return(strsplit(row$groupName, " - ", fixed = TRUE)[[1]][1])
  }
  label <- bs_standard_group(cls, b$stem)$name
  if (nzchar(label)) strsplit(label, " - ", fixed = TRUE)[[1]][1] else BS_CLASS_LABELS[[cls]]
}

# ---------------------------------------------------------------------------
# Vectorised forms used by the planner (same rules as the scalar functions)
# ---------------------------------------------------------------------------

bs_stems_qc <- function(names_v, prefixes = BS_DEFAULT_QC_PREFIXES) {
  stem <- bs_path_stem(names_v)
  qc <- logical(length(stem))
  lower <- tolower(stem)
  for (prefix in prefixes) {
    hit <- !qc & startsWith(lower, tolower(prefix)) & nchar(stem) > nchar(prefix)
    stem[hit] <- substring(stem[hit], nchar(prefix) + 1L)
    qc[hit] <- TRUE
  }
  list(stem = stem, qc = qc)
}

bs_classify_many <- function(paths, librefs_list, overrides = NULL, class_map = NULL) {
  n <- length(paths)
  out_cls <- character(n)
  out_src <- character(n)
  p <- gsub("\\", "/", paths, fixed = TRUE)
  parts <- strsplit(p, "/", fixed = TRUE)
  parts <- lapply(parts, function(x) x[nzchar(x) & x != "."])
  name <- vapply(parts, function(x) if (length(x)) x[length(x)] else "", character(1))
  ov <- list()
  if (length(overrides)) { ov <- overrides; names(ov) <- tolower(names(overrides)) }
  cmap <- if (length(class_map)) class_map else BS_DEFAULT_CLASS_MAP
  fkeys <- tolower(names(cmap))
  fvals <- vapply(cmap, bs_py_str, character(1), USE.NAMES = FALSE)
  sq <- bs_stems_qc(name)
  stem <- toupper(sq$stem)
  for (i in seq_len(n)) {
    lname <- tolower(name[i])
    if (lname %in% names(ov) && bs_py_str(ov[[lname]]) %in% BS_CLASSES) {
      out_cls[i] <- bs_py_str(ov[[lname]]); out_src[i] <- "override"; next
    }
    dirs <- tolower(parts[[i]][-length(parts[[i]])])
    found <- FALSE
    for (part in rev(dirs)) {
      k <- match(part, fkeys)
      if (!is.na(k) && fvals[k] %in% BS_CLASSES) {
        out_cls[i] <- fvals[k]; out_src[i] <- "folder"; found <- TRUE; break
      }
    }
    if (found) next
    st <- stem[i]
    if (startsWith(st, "AD")) { out_cls[i] <- "adam"; out_src[i] <- "name"; next }
    if (grepl("^[TLFG]_", st, perl = TRUE)) { out_cls[i] <- "tlf"; out_src[i] <- "name"; next }
    if (st %in% BS_SDTM_DOMAINS || grepl("^SUPP[A-Z]{2}$", st, perl = TRUE)) { out_cls[i] <- "sdtm"; out_src[i] <- "name"; next }
    libs <- toupper(librefs_list[[i]])
    if ("SDTM" %in% libs) { out_cls[i] <- "sdtm"; out_src[i] <- "output"; next }
    if ("ADAM" %in% libs) { out_cls[i] <- "adam"; out_src[i] <- "output"; next }
    out_cls[i] <- "other"; out_src[i] <- "default"
  }
  list(cls = out_cls, src = out_src)
}

# group labels and (group, position, qc) ranks for short program names.
bs_rank_many <- function(short, cls, order = NULL) {
  order <- if (is.null(order)) bs_standard_domain_order() else order
  n <- length(short)
  label <- character(n)
  rank <- matrix(0L, nrow = n, ncol = 3L)
  sq <- bs_stems_qc(short)
  for (section in c("sdtm", "adam")) {
    idx <- which(cls == section)
    if (!length(idx)) next
    rows <- order[[section]]
    row_names <- vapply(rows, function(r) bs_py_str(r$name), character(1))
    row_groups <- vapply(rows, function(r) bs_py_str(bs_or(r$groupName, "")), character(1))
    std_names <- unlist(lapply(BS_STANDARD_GROUPS[[section]], `[[`, 2))
    std_group <- rep(seq_along(BS_STANDARD_GROUPS[[section]]) - 1L, lengths(lapply(BS_STANDARD_GROUPS[[section]], `[[`, 2)))
    std_label <- vapply(BS_STANDARD_GROUPS[[section]], `[[`, character(1), 1)
    std_label_lower <- tolower(std_label)
    stem <- toupper(sq$stem[idx])
    qc <- sq$qc[idx]
    if (section == "sdtm") {
      supp <- grepl("^SUPP[A-Z]{2}$", stem, perl = TRUE)
      stem[supp] <- substring(stem[supp], 5L)
      qc[supp] <- TRUE
    }
    std_k <- match(stem, std_names)
    std_idx <- ifelse(is.na(std_k), BS_UNKNOWN_GROUP, std_group[std_k])
    std_lab <- ifelse(is.na(std_k), "", std_label[std_group[std_k] + 1L])
    pos <- match(stem, row_names)
    found <- !is.na(pos)
    gi <- rep(NA_integer_, length(stem))
    gi[found] <- match(tolower(row_groups[pos[found]]), std_label_lower) - 1L
    gi[found & is.na(gi)] <- BS_UNKNOWN_GROUP - 1L
    gi[found & gi >= BS_UNKNOWN_GROUP - 1L] <- std_idx[found & gi >= BS_UNKNOWN_GROUP - 1L]
    gi[!found] <- std_idx[!found]
    rank[idx, 1] <- as.integer(gi)
    rank[idx, 2] <- ifelse(found, pos - 1L, 999L)
    rank[idx, 3] <- as.integer(qc)
    has_grp <- found & nzchar(row_groups[ifelse(found, pos, 1L)])
    lab <- ifelse(has_grp, row_groups[ifelse(found, pos, 1L)], std_lab)
    lab <- sub(" - .*$", "", lab)
    lab[!nzchar(lab)] <- BS_CLASS_LABELS[[section]]
    label[idx] <- lab
  }
  other <- !cls %in% c("sdtm", "adam")
  rank[other, 1] <- BS_UNKNOWN_GROUP
  label[other] <- ifelse(cls[other] %in% names(BS_CLASS_LABELS), unname(BS_CLASS_LABELS[cls[other]]), "Program")
  list(label = label, rank = rank)
}
