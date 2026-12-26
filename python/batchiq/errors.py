# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - the exceptions the API maps to HTTP statuses.

R: the bs_condition() family in R/util.R.

    HttpError         its own status   {ok: false, error, ...extra}
    RunConflict       409              {ok: false, error, activeRunId}
    ValueError        400              (RunRequestError is one)
    NotFound          404              "not found: ..."
    PermissionDenied  403
"""

from __future__ import annotations


class HttpError(Exception):
    def __init__(self, status: int, error: str, /, **extra):
        super().__init__(error)
        self.status = int(status)
        self.message = error
        self.extra = extra


class RunRequestError(ValueError):
    """A run request the API rejects with 400 (R: bs_run_request_error)."""


class RunConflict(Exception):
    def __init__(self, active_id: str):
        super().__init__(f"a run is already active for this study: {active_id}")
        self.active_id = active_id


class NotFound(Exception):
    """404 - the reply reads "not found: <message>"."""


class PermissionDenied(Exception):
    """403."""
