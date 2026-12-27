# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Cross-edition interoperability with the R edition on one data folder.

Needs Rscript and the R edition next to this folder (../r, or set
BATCH_STUDIO_R_APP); skipped otherwise. Covers: run records and lists both
ways, one active run per study across editions (409 with the other edition's
run id), schedules saved by one edition and read by the other, and the
firing lock that lets exactly one edition fire a due schedule.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import unittest

from helpers import R_APP, AppTest, fake_sas_cmd, have_r, set_fake, wait_run

from batchstudio import runfiles, runner, scheduler, store, util

R_PRELUDE = """
suppressMessages({{
for (f in sort(list.files(file.path({app}, "R"), pattern = "[.]R$", full.names = TRUE), method = "radix")) source(f)
options(batch_studio.app_dir = {app})
bs_configure({data})
}})
"""


@unittest.skipUnless(have_r(), "Rscript or the R edition is not available")
class InteropTest(AppTest):
    def r(self, code: str, timeout: float = 120) -> str:
        prelude = R_PRELUDE.format(app=json.dumps(R_APP, ensure_ascii=False),
                                   data=json.dumps(os.path.join(self.tmp, "data"), ensure_ascii=False))
        env = dict(os.environ, LC_ALL="C.UTF-8")
        out = subprocess.run([shutil.which("Rscript"), "-e", prelude + code], capture_output=True, text=True,
                             timeout=timeout, env=env)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return out.stdout.strip()

    def test_a_python_run_record_and_list_load_in_r(self):
        root = self.run_study("sleep=0.05 exit=0")
        record = wait_run(self.start(root, mode="sequential", order=["ts.sas", "dm.sas"])[1]["runId"])
        r_root = json.dumps(root, ensure_ascii=False)
        out = self.r(f'r <- bs_run_get("{record["runId"]}"); cat(r$status, r$summary$ran, length(r$programs), '
                     f'length(bs_run_list({r_root})), bs_study_hash({r_root}))')
        self.assertEqual(out, f"finished 2 2 1 {store.study_hash(root)}")

    def test_an_r_run_record_loads_in_python_and_counts_in_change_states(self):
        root = self.study("sleep=0.05 exit=0")
        os.environ["BATCH_STUDIO_SAS_CMD"] = fake_sas_cmd()
        cli = os.path.join(R_APP, "bs_cli.R")
        out = subprocess.run([shutil.which("Rscript"), cli, "--data-dir", os.path.join(self.tmp, "data"), "run",
                              "--root", root, "--programs", "ts.sas"], capture_output=True, text=True, timeout=120,
                             env=dict(os.environ, LC_ALL="C.UTF-8"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        runs = runner.run_list(root)
        self.assertEqual(len(runs), 1)
        record = runner.run_get(runs[0]["runId"])
        self.assertEqual((record["status"], record["programs"][0]["status"]), ("finished", "Ran"))
        status, body = self.call("POST", "/api/scan", {"root": root})
        changes = {p["name"]: p["change"] for p in body["programs"]}
        self.assertEqual((changes["ts.sas"], changes["dm.sas"]), ("", "new"))

    def test_one_active_run_per_study_across_editions(self):
        root = self.run_study("sleep=0.05 exit=0")
        set_fake(os.path.join(root, "pgm", "sdtm", "ts.sas"), "sleep=8 exit=0")
        cli = os.path.join(R_APP, "bs_cli.R")
        env = dict(os.environ, LC_ALL="C.UTF-8")
        proc = subprocess.Popen([shutil.which("Rscript"), cli, "--data-dir", os.path.join(self.tmp, "data"), "run",
                                 "--root", root, "--programs", "ts.sas"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env)
        self.addCleanup(proc.kill)
        deadline = time.time() + 30
        while time.time() < deadline and runfiles.active_run(util.norm_root(root)) is None:
            time.sleep(0.2)
        r_run = runfiles.active_run(util.norm_root(root))
        self.assertIsNotNone(r_run)
        status, body = self.start(root, order=["dm.sas"])
        self.assertEqual(status, 409)
        self.assertEqual(body["activeRunId"], r_run)
        status, body = self.call("POST", f"/api/runs/{r_run}/cancel")
        self.assertEqual(status, 200)
        proc.wait(30)
        self.assertEqual(runner.run_get(r_run)["status"], "cancelled")
        status, body = self.start(root, order=["dm.sas"])
        self.assertEqual(status, 201)
        wait_run(body["runId"])

    def test_schedules_are_shared_and_the_firing_lock_lets_one_edition_fire(self):
        root = util.norm_root(self.study())
        rec = scheduler.save({"studyRoot": root, "name": "Shared",
                              "recurrence": {"type": "daily", "time": "02:00", "startDate": "2099-01-01",
                                             "endDate": "2099-12-31"},
                              "selection": {"mode": "classes", "classes": ["sdtm"]}})
        out = self.r(f'r <- bs_sched_get("{rec["id"]}"); cat(r$name, r$nextRunAt, r$summaryText, sep = "|")')
        self.assertEqual(out, f"Shared|{rec['nextRunAt']}|{rec['summaryText']}")
        due = rec["nextRunAt"]
        self.r(f'r <- bs_sched_get("{rec["id"]}"); cat(bs_exclusive_create(bs_sched_firing_path(r, r$nextRunAt), "r"))')
        self.assertFalse(runfiles.exclusive_create(scheduler.firing_path(rec, due), "python"))
        r_root = json.dumps(root, ensure_ascii=False)
        r_id = self.r('ctx <- bs_context(bs_load_config(list(data_dir = bs_data_dir(), scheduler = FALSE))); '
                      f'rec <- bs_sched_normalize(list(name = "From R", studyRoot = {r_root}, recurrence = list('
                      'type = "weekly", time = "03:15", daysOfWeek = list("Tue"), startDate = "2099-01-01", '
                      'endDate = "2099-06-30"), selection = list(mode = "programs", programs = list("ts.sas")))); '
                      'bs_sched_save_root(rec$studyRoot, c(bs_sched_list(rec$studyRoot), list(rec))); cat(rec$id)')
        from_r = scheduler.get(r_id)
        self.assertEqual((from_r["name"], from_r["recurrence"]["daysOfWeek"]), ("From R", ["Tue"]))
        self.assertEqual(scheduler.summary_text(from_r), from_r["summaryText"])

    def test_settings_and_study_files_are_shared(self):
        store.save_settings({"maxWorkers": 7, "sasOptions": "-nonews"})
        root = os.path.join(self.tmp, "s")
        os.makedirs(root)
        store.save_study_language(root, "python")
        r_root = json.dumps(root, ensure_ascii=False)
        out = self.r(f's <- bs_load_settings(); cat(s$maxWorkers, s$sasOptions, bs_study_language({r_root}))')
        self.assertEqual(out, "7 -nonews python")
        self.r('bs_save_settings(list(maxWorkers = 5L, classMap = list(tfl = "tlf")))')
        settings = store.load_settings()
        self.assertEqual((settings["maxWorkers"], settings["classMap"]), (5, {"tfl": "tlf"}))


if __name__ == "__main__":
    unittest.main()
