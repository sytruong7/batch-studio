# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0

bs_host_name <- function(authority) {
  pattern <- "^(\\[[a-f0-9:.]+\\]|[a-z0-9._-]+)(?::[0-9]+)?\\z"
  if (!grepl(pattern, authority, perl = TRUE)) return("")
  gsub("[\\[\\]]", "", sub(pattern, "\\1", authority, perl = TRUE), perl = TRUE)
}

bs_request_allowed <- function(request, cfg) {
  header <- function(key) {
    value <- request[[key]]
    if (is.character(value) && length(value) == 1L && !is.na(value)) tolower(trimws(value)) else ""
  }
  if (!nzchar(cfg$guard) && !length(cfg$allowed_hosts)) return(TRUE)
  # Browsers name the reason for a page load: another site is trying to show the app in a frame.
  if (header("HTTP_SEC_FETCH_SITE") == "cross-site" &&
      header("HTTP_SEC_FETCH_DEST") %in% c("iframe", "frame", "embed", "object")) return(FALSE)
  host <- header("HTTP_HOST")
  if ((cfg$guard == "local" || length(cfg$allowed_hosts)) &&
      !bs_host_name(host) %in% c("localhost", "127.0.0.1", "::1", cfg$allowed_hosts)) return(FALSE)
  origin <- header("HTTP_ORIGIN")
  if (!nzchar(origin)) return(TRUE)
  if (!grepl("^https?://", origin, perl = TRUE)) return(FALSE)
  netloc <- sub("^https?://", "", origin, perl = TRUE)
  origin_host <- bs_host_name(netloc)
  nzchar(origin_host) && (netloc == host || origin_host %in% cfg$allowed_hosts)
}

# The Python edition's response headers, for the page. A host such as Posit Connect shows apps in a
# frame, so framing is limited only on this computer.
bs_page_headers <- function(cfg) {
  c(list("Cache-Control" = "no-store, must-revalidate", "X-Content-Type-Options" = "nosniff",
         "Referrer-Policy" = "same-origin"),
    if (identical(cfg$guard, "local")) list("X-Frame-Options" = "SAMEORIGIN"))
}

bs_with_headers <- function(app, cfg) {
  handler <- app$httpHandler
  app$httpHandler <- function(req) {
    reply <- handler(req)
    if (inherits(reply, "httpResponse")) reply$headers <- utils::modifyList(as.list(reply$headers), bs_page_headers(cfg))
    reply
  }
  app
}
