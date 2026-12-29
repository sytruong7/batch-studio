# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio - R Shiny edition.
#
# Serves the Python edition's www/ unchanged (apart from three index.html head
# edits, js/bs-shiny-bridge.js and css/bs-shiny.css) through htmlTemplate, and
# answers its /api calls over the Shiny websocket: the bridge sends
# input$bs_api = {id, method, path, body}; one observer hands it to
# bs_handle_request() and replies with the custom message "bs-api-reply".
#
# Pattern: Migrate Studio R edition app.R (Copyright (c) 2026 Meta-Xceed, Inc.,
# Apache-2.0). Start with `Rscript run_batch_studio.R`, or shiny::runApp().

library(shiny)

local({
  app_dir <- normalizePath(getOption("batch_studio.app_dir", getwd()), mustWork = TRUE)
  for (f in sort(list.files(file.path(app_dir, "R"), pattern = "\\.R$", full.names = TRUE), method = "radix")) {
    source(f, local = globalenv())
  }
  options(batch_studio.app_dir = app_dir)
})

bs_app <- function(app_dir = getOption("batch_studio.app_dir"), overrides = getOption("batch_studio.overrides", list())) {
  cfg <- bs_load_config(overrides = overrides, app_dir = app_dir)
  hosted <- toupper(Sys.getenv("RSTUDIO_PRODUCT")) == "CONNECT" ||
    nzchar(Sys.getenv("SHINY_SERVER_VERSION")) ||
    Sys.getenv("RSTUDIO_PROGRAM_MODE") == "server"
  if (!nzchar(cfg$guard) && !hosted) cfg$guard <- "local"
  ctx <- bs_context(cfg)
  bs_engine_init(ctx)
  if (length(cfg$dropped_roots)) bs_log("server roots not found and ignored: ", paste(cfg$dropped_roots, collapse = ", "))
  if (isTRUE(cfg$scheduler)) bs_scheduler_start(ctx)
  assign(".bs_ctx", ctx, envir = globalenv())

  ui <- function(req) {
    if (!bs_request_allowed(req, cfg)) return(httpResponse(403L, "text/plain", "request from another site refused"))
    htmlTemplate(file.path(app_dir, "www", "index.html"), engine = ctx$engine, document_ = TRUE)
  }

  server <- function(input, output, session) {
    if (!bs_request_allowed(session$request, cfg)) {
      bs_log("refused a connection from another site", ctx = ctx)
      session$close()
      return(invisible())
    }
    if (length(cfg$users) && !bs_whoami(session)$id %in% cfg$users) {
      who <- bs_whoami(session)$id
      denial <- bs_access_denied_payload(who)
      session$sendCustomMessage("bs-access-denied", denial[c("title", "message")])
      observeEvent(input$bs_access_ack, bs_exit_session(session, FALSE, ctx), ignoreInit = TRUE)
      observeEvent(input$bs_api, {
        session$sendCustomMessage("bs-api-reply", bs_access_denied_reply(input$bs_api$id, who))
      })
      bs_log("access denied: ", who, ctx = ctx)
      return(invisible())
    }
    bs_log("session start: ", bs_whoami(session)$id, " (engine ", ctx$engine, ")", ctx = ctx)
    observeEvent(input$bs_api, {
      reply <- bs_handle_request(ctx, input$bs_api, session)
      session$sendCustomMessage("bs-api-reply", reply)
    })
    observeEvent(input$bs_exit, {
      bs_exit_session(session, getOption("batch_studio.exit_stops_server", FALSE), ctx)
    }, ignoreInit = TRUE)
    session$onSessionEnded(function() bs_log("session end: ", bs_whoami(session)$id, ctx = ctx))
  }

  onStop(function() bs_scheduler_stop(ctx))
  bs_with_headers(shinyApp(ui, server), cfg)
}

bs_app()
