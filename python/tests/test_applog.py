# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""App logging through real detached workers (R: test-applog.R) and dataset
tracing for R and Python programs (R: test-trace.R)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest

from helpers import APP, ORDER, AppTest, fake_sas_cmd, set_fake, wait_run

from batchstudio import config, runner, sasdeps, store

TRACE = os.path.join(APP, "trace")


class AppLogTest(AppTest):
    def applog_study(self):
        self.log_file = os.path.join(self.tmp, "app.log")
        self.ctx = self.make_ctx(log_file=self.log_file)
        root = self.run_study("sleep=0.05 exit=0")
        return root

    def applog_run(self, root, policy="skip-dependents"):
        status, body = self.call("POST", "/api/runs", {"root": root, "programs": ORDER,
                                                       "options": {"executionMode": "sequential",
                                                                   "failurePolicy": policy, "maxWorkers": 1}})
        self.assertEqual(status, 201)
        record = wait_run(body["runId"], 60)
        self.ctx.workers[record["runId"]].wait(10)
        with open(self.log_file, encoding="utf-8") as handle:
            return record, handle.read()

    def test_detached_workers_log_commands_failures_skips_and_the_run_summary(self):
        root = self.applog_study()
        set_fake(os.path.join(root, "pgm", "adam", "adsl.sas"), "sleep=0.1 exit=2 error=1")
        record, text = self.applog_run(root)
        self.assertEqual(record["summary"]["errors"], 1)
        self.assertIn(f"[run {record['runId']}] started:", text)
        self.assertRegex(text, r"adsl.sas: command:.*-sysin.*adsl[.]sas")
        self.assertIn("adsl.sas: Error exit=2", text)
        self.assertIn("\n    ERROR", text)
        self.assertRegex(text, r"adae.sas: Skipped.*upstream failed: adsl[.]sas")
        self.assertIn("finished: 4 ran, 1 error, 4 skipped, 0 cancelled", text)

    def test_a_sas_spawn_failure_is_explained_in_the_app_log(self):
        root = self.applog_study()
        os.environ["BATCH_STUDIO_SAS_CMD"] = "/nonexistent/sas"
        _, text = self.applog_run(root)
        self.assertIn("could not start SAS", text)

    def test_stop_policy_logs_cancelled_rows_with_their_reason(self):
        root = self.applog_study()
        set_fake(os.path.join(root, "pgm", "sdtm", "dm.sas"), "sleep=0.1 exit=2 error=1")
        _, text = self.applog_run(root, policy="stop")
        self.assertIn("ex.sas: Cancelled reason=stopped after a failure", text)
        self.assertIn("finished: 1 ran, 1 error, 0 skipped, 7 cancelled", text)

    def test_logging_without_a_context_uses_the_configured_file_and_never_raises(self):
        path = os.path.join(self.tmp, "x.log")
        os.environ["BATCH_STUDIO_LOG_FILE"] = path
        saved = config._LOG_FILE
        config._LOG_FILE = None
        try:
            config.log("x")
            os.environ["BATCH_STUDIO_LOG_FILE"] = os.path.join(self.tmp, "missing", "dir", "y.log")
            config.log("y")
        finally:
            config._LOG_FILE = saved
        with open(path, encoding="utf-8") as handle:
            self.assertRegex(handle.read(), r"\] x\n$")

    def test_api_failures_log_the_call_and_frames(self):
        self.log_file = os.path.join(self.tmp, "app.log")
        self.ctx = self.make_ctx(log_file=self.log_file)
        from batchstudio import api
        original = api.study.browse
        api.study.browse = lambda ctx, path: 1 / 0
        try:
            status, body = self.call("GET", "/api/browse", query={"path": self.tmp})
        finally:
            api.study.browse = original
        self.assertEqual((status, body["error"]), (500, "division by zero"))
        with open(self.log_file, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("API GET /api/browse failed: division by zero", text)
        self.assertIn("    call: <lambda>()", text)
        self.assertIn("    frame: ", text)


class TraceTest(AppTest):
    def test_python_tracing_ignores_compiled_module_caches(self):
        with open(os.path.join(self.tmp, "helper_module.py"), "w") as handle:
            handle.write("VALUE = 1\n")
        script = os.path.join(self.tmp, "p.py")
        with open(script, "w") as handle:
            handle.write('import helper_module\nopen("out.csv", "w").close()\n')
        env = dict(os.environ, PYTHONPATH=TRACE)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        out = subprocess.run([sys.executable, script], cwd=self.tmp, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual([line for line in out.stderr.splitlines() if ".pyc" in line], [])
        self.assertIn("out.csv", out.stderr)

    def test_python_tracing_logs_file_writes_and_disabling_flags_are_diagnosed(self):
        script = os.path.join(self.tmp, "p.py")
        with open(script, "w") as handle:
            handle.write('open("out.csv", "w").write("a\\n")\nprint("console")\n')
        env = dict(os.environ, PYTHONPATH=TRACE)
        out = subprocess.run([sys.executable, script], cwd=self.tmp, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"Created: {os.path.join(self.tmp, 'out.csv')}", out.stderr)
        self.assertEqual(runner.dataset_trace_env("python", True, TRACE, ["-I"]), {})
        self.assertEqual(runner.dataset_trace_env("r", True, TRACE, ["--vanilla"]), {})
        self.assertEqual(runner.dataset_trace_env("python", False, TRACE, []), {})
        self.assertTrue(runner.dataset_trace_env("python", True, TRACE, ["-u"])["PYTHONPATH"].startswith(TRACE))
        r_env = runner.dataset_trace_env("r", True, TRACE, [])
        self.assertEqual(r_env["R_PROFILE_USER"], os.path.join(TRACE, "batchstudio-trace.R"))

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript is not available")
    def test_r_tracing_reports_reads_and_writes_and_scans_them(self):
        script = os.path.join(self.tmp, "trace-test.R")
        with open(script, "w") as handle:
            handle.write('saveRDS(data.frame(a = 1), "own.rds")\nx <- readRDS("own.rds")\n'
                         'writeLines(c("{\\\\rtf1", "}"), "t_ae.rtf")\n')
        env = dict(os.environ, R_PROFILE_USER=os.path.join(TRACE, "batchstudio-trace.R"))
        out = subprocess.run([shutil.which("Rscript"), script], cwd=self.tmp, capture_output=True, text=True,
                             env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        folder = os.path.realpath(self.tmp).replace("\\", "/")
        own = folder + "/own.rds"
        self.assertIn(f"Created: {own} (1 rows, 1 variables)", out.stderr)
        self.assertIn(f"Read: {own}", out.stderr)
        with open(os.path.join(self.tmp, "trace-test.log"), "w") as handle:
            handle.write(out.stderr)
        program = sasdeps.scan_study(self.tmp, language="r")[0]
        self.assertEqual(program["ods_outputs"], [{"kind": "rtf", "path": folder + "/t_ae.rtf"}])
        self.assertIn("OUTPUT.t_ae.rtf", program["writes"])


if __name__ == "__main__":
    unittest.main()
