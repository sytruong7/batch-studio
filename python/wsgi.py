# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - WSGI entry point for hosted servers.

    Posit Connect (Python API):   entrypoint "wsgi:app"
    waitress:                     waitress-serve --threads 8 --port 8840 wsgi:app
    gunicorn:                     gunicorn --workers 1 --threads 8 wsgi:app

Use ONE process with several threads: study state and caches live in the
process. Configure with BATCH_STUDIO_* environment variables (see README.md);
set BATCH_STUDIO_SERVER_ROOTS on shared servers.
"""

from __future__ import annotations

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from batchstudio import config, scheduler, web  # noqa: E402

_cfg = config.load_config({}, app_dir=APP_DIR)
_cfg["exit_stops_server"] = False
ctx = config.Context(_cfg)
if _cfg["dropped_roots"]:
    config.log("server roots not found and ignored: ", ", ".join(_cfg["dropped_roots"]), ctx=ctx)
if _cfg["scheduler"]:
    ctx.scheduler = scheduler.Scheduler(ctx)
    ctx.scheduler.start()

app = application = web.make_app(ctx)
