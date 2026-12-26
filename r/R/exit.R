# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio - stop a local launch or end one hosted session after flushing.
bs_exit_session <- function(session, stop_server, ctx = NULL, stop_app = shiny::stopApp) {
  bs_log("exit requested: ", bs_whoami(session)$id, ctx = ctx)
  session$sendCustomMessage("bs-exited", list(stopped = isTRUE(stop_server)))
  session$onFlushed(function() {
    if (isTRUE(stop_server)) stop_app() else session$close()
  }, once = TRUE)
}
