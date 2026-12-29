# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Headless commands (R: test-cli.R): output, exit codes and the schedule firing lock."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

from helpers import APP, AppTest, fake_sas_cmd, set_fake

from batchstudio import runfiles, scheduler, store, util

CLI = os.path.join(APP, "bs_cli.py")


class CliTest(AppTest):
    def cli(self, *args, env=None):
        full_env = dict(os.environ)
        full_env["BATCH_STUDIO_SAS_CMD"] = fake_sas_cmd()
        full_env.update(env or {})
        out = subprocess.run([sys.executable, CLI, "--data-dir", os.path.join(self.tmp, "data"), *args],
                             capture_output=True, text=True, env=full_env, timeout=120)
        return out.returncode, out.stdout, out.stderr

    def test_run_exit_codes_0_and_2_with_the_python_wording(self):
        root = self.study("sleep=0.05 exit=0")
        code, out, _ = self.cli("run", "--root", root, "--classes", "sdtm", "--mode", "sequential")
        self.assertEqual(code, 0, out)
        self.assertIn("Run r-", out)
        self.assertIn("  Ran        ts.sas", out)
        self.assertIn("Done: 4 ran, 0 error(s), 0 skipped, 0 cancelled", out)
        set_fake(os.path.join(root, "pgm", "sdtm", "dm.sas"), "error=1")
        code, out, _ = self.cli("run", "--root", root, "--programs", "dm.sas,adsl.sas")
        self.assertEqual(code, 2)
        self.assertIn("Skipped    adsl.sas (upstream failed: dm.sas)", out)

    def test_run_needs_root_or_schedule_and_usage_errors_exit_2(self):
        code, _, err = self.cli("run")
        self.assertEqual((code, err.strip()), (3, "ERROR: run needs --root or --schedule"))
        code, _, err = self.cli("bogus")
        self.assertEqual(code, 2)
        self.assertIn("bs_cli.py: error: invalid choice: 'bogus'", err)
        self.assertIn("argument --mode: invalid choice: 'x'", self.cli("run", "--mode", "x")[2])
        self.assertIn("argument --workers: invalid int value: 'x'", self.cli("run", "--workers", "x")[2])
        self.assertIn("the following arguments are required: --root", self.cli("plan")[2])
        self.assertIn("unrecognized arguments: --nope", self.cli("check", "--nope")[2])

    def test_a_held_lock_makes_run_exit_3(self):
        root = self.study("sleep=0.05 exit=0")
        store.write_json(runfiles.lock_path(util.norm_root(root)),
                         {"runId": "r-held", "pid": os.getpid(), "host": util.host(), "startedAt": ""})
        code, _, err = self.cli("run", "--root", root)
        self.assertEqual(code, 3)
        self.assertIn("a run is already active for this study: r-held", err)

    def test_check_and_plan(self):
        root = self.study()
        code, out, _ = self.cli("check", "--root", root)
        self.assertEqual(code, 0, out)
        self.assertIn("App files: all present", out)
        self.assertIn(f"Study {root}: 9 programs, 2 with logs", out)
        code, out, _ = self.cli("plan", "--root", root)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "wave 0: ts.sas [sdtm], dm.sas [sdtm], ex.sas [sdtm], ae.sas [sdtm]")
        code, out, _ = self.cli("plan", "--root", root, "--json")
        self.assertEqual(json.loads(out)["order"][:2], ["ts.sas", "dm.sas"])

    def test_check_and_plan_use_the_study_language(self):
        root = os.path.join(self.tmp, "py")
        os.makedirs(root)
        store.save_study_language(root, "python")
        with open(os.path.join(root, "a.py"), "w") as handle:
            handle.write("x = 1\n")
        code, out, _ = self.cli("check", "--root", root)
        self.assertIn(f"Study {root}: 1 programs, 0 with logs", out)
        self.assertEqual(self.cli("plan", "--root", root)[1].strip(), "wave 0: a.py [other]")

    def test_plan_on_a_missing_folder_reports_the_path_and_exits_3(self):
        root = util.norm_root(os.path.join(self.tmp, "missing"))
        for mode in ((), ("--json",)):
            with self.subTest(mode=mode):
                code, stdout, stderr = self.cli("plan", "--root", root, *mode)
                self.assertEqual((code, stdout, stderr.strip()), (3, "", f"ERROR: study folder not found: {root}"))

    def test_run_schedule_fires_that_schedule_now_once_per_minute(self):
        root = self.study("sleep=0.05 exit=0")
        rec = scheduler.save({"studyRoot": util.norm_root(root),
                              "recurrence": {"type": "daily", "time": "02:00", "startDate": "2099-01-01",
                                             "endDate": "2099-12-31"},
                              "selection": {"mode": "programs", "programs": ["ts.sas"]}})
        code, out, err = self.cli("run", "--schedule", rec["id"])
        self.assertEqual(code, 0, out + err)
        self.assertIn("Ran        ts.sas", out)
        code, _, err = self.cli("run", "--schedule", rec["id"])
        self.assertEqual(code, 3)
        self.assertIn("already fired this minute", err)
        code, _, err = self.cli("run", "--schedule", "s-00000000")
        self.assertEqual((code, err.strip()), (3, "ERROR: schedule s-00000000 not found"))
        self.assertEqual(scheduler.get(rec["id"])["history"], [])

    def test_selftest_answers(self):
        code, out, _ = self.cli("selftest")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("selftest ok "))

    def test_the_compatibility_entry_point_routes_commands(self):
        out = subprocess.run([sys.executable, os.path.join(APP, "batch_studio.py"), "--data-dir",
                              os.path.join(self.tmp, "data"), "selftest"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0)
        self.assertIn("selftest ok", out.stdout)


if __name__ == "__main__":
    unittest.main()
