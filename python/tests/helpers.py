# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Test helpers (R: tests/testthat/helper-app.R): temp studies, a fresh context
per test, and API calls through batchstudio.api.handle_request - the whole API
without a browser or a server."""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
for p in (APP, FIXTURES):
    if p not in sys.path:
        sys.path.insert(0, p)

from batchstudio import api, config, runner, saslog, sasdeps, store, util  # noqa: E402
import sample_study  # noqa: E402

ORDER = ["ts.sas", "dm.sas", "ex.sas", "ae.sas", "adsl.sas", "adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas"]
R_APP = os.environ.get("BATCH_STUDIO_R_APP", os.path.join(os.path.dirname(APP), "r"))


FAKE_SAS_PY = os.path.join(FIXTURES, "fake_sas.py")
R_PACKAGES = ("jsonlite", "digest", "processx", "ps", "later")


def fake_sas_cmd() -> str:
    # Double quotes work on every platform; Windows does not treat single quotes as quotes.
    return f'"{sys.executable}" "{FAKE_SAS_PY}"'


@functools.lru_cache(maxsize=None)
def have_r() -> bool:
    """Rscript, the R edition and the packages it needs."""
    rscript = shutil.which("Rscript")
    if not rscript or not os.path.isfile(os.path.join(R_APP, "R", "sasdeps.R")):
        return False
    names = ",".join(f"'{p}'" for p in R_PACKAGES)
    code = f"quit(status = if (all(vapply(c({names}), requireNamespace, TRUE, quietly = TRUE))) 0 else 1)"
    return subprocess.run([rscript, "-e", code], capture_output=True, timeout=60).returncode == 0


class AppTest(unittest.TestCase):
    """A fresh data folder, context and environment per test."""

    ENV = ("BATCH_STUDIO_SAS_CMD", "BATCH_STUDIO_R_CMD", "BATCH_STUDIO_PYTHON_CMD", "BATCH_STUDIO_DATA_DIR",
           "BATCH_STUDIO_LOG_FILE", "BATCH_STUDIO_USERS", "BATCH_STUDIO_ADMINS", "BATCH_STUDIO_SERVER_ROOTS")

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="bs-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = {k: os.environ.pop(k, None) for k in self.ENV}

        def restore():
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.addCleanup(restore)
        self.ctx = self.make_ctx()

    def make_ctx(self, **overrides):
        base = {"data_dir": os.path.join(self.tmp, "data"), "scheduler": False, "server_roots": ""}
        base.update(overrides)
        ctx = config.Context(config.load_config(base, app_dir=APP))
        sasdeps.clear_cache()
        saslog.clear_cache()
        return ctx

    def call(self, method, path, body=None, query=None, user=None, ctx=None, raw_body=None):
        if query:
            path += "?" + "&".join(f"{k}={quote(str(v), safe='')}" for k, v in query.items())
        text = raw_body if raw_body is not None else (None if body is None else json.dumps(body))
        reply = api.handle_request(ctx or self.ctx, method, path, text, user=user)
        if "text" in reply:
            return reply["status"], reply["text"], reply.get("contentType")
        return reply["status"], reply["json"]

    def study(self, fake: str = "", name: str = "xyz101") -> str:
        root = os.path.join(self.tmp, name)
        sample_study.build(root)
        if fake:
            for folder, _, files in os.walk(os.path.join(root, "pgm")):
                for f in files:
                    if f.endswith(".sas") and f != "setup.sas":
                        set_fake(os.path.join(folder, f), fake)
        return root

    def run_study(self, fake: str = "sleep=0.1 exit=0") -> str:
        root = self.study(fake)
        os.environ["BATCH_STUDIO_SAS_CMD"] = fake_sas_cmd()
        status, _ = self.call("POST", "/api/scan", {"root": root})
        self.assertEqual(status, 200)
        return root

    def start(self, root, mode="waves", policy="skip-dependents", workers=4, order=ORDER, **extra):
        body = {"root": root, "programs": order,
                "options": {"executionMode": mode, "failurePolicy": policy, "maxWorkers": workers}}
        body.update(extra)
        return self.call("POST", "/api/runs", body)


def set_fake(path: str, fake: str) -> None:
    with open(path, encoding="utf-8") as handle:
        text = re.sub(r"^/\* fake:[^*]*\*/\n", "", handle.read())
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"/* fake: {fake} */\n{text}")


def wait_run(run_id: str, timeout: float = 60) -> dict:
    deadline = time.time() + timeout
    while True:
        rec = runner.run_get(run_id)
        if rec is not None and rec.get("status") not in ("queued", "running"):
            return rec
        if time.time() > deadline:
            raise AssertionError(f"run {run_id} did not finish in {timeout} s")
        time.sleep(0.1)


def rows_of(record: dict) -> dict:
    return {r["name"]: r for r in record["programs"]}


def ts(value: str) -> float:
    from batchstudio.scheduler import dt_parse
    return dt_parse(value).timestamp()
