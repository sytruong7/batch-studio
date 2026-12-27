# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Golden-output parity with the R edition (R: tests/testthat/test-parity.R).

The goldens in tests/parity were written by the editions' golden makers
(tools/make_parity_goldens.py for the original cases, tools/make_r_goldens.R
for the R-recorded ones); never hand-edit them.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parity_replay as pr  # noqa: E402

from batchstudio import scheduler, store  # noqa: E402

ORIGINAL = ["xyz101", "xyz101-after-run", "cycle", "macro-and-sql", "big-log", "rewritten-log", "schedules"]
RECORDED = sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(pr.PARITY, "r-*.json")))


@unittest.skipIf(os.name == "nt", "the goldens hold macOS/Linux paths, quoting and SAS options")
class ParityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bs-parity-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def check(self, case):
        if case == "r-language-r" and shutil.which("Rscript") is None:
            self.skipTest("Rscript is required for the R-language parity case")
        problems = pr.replay(case, self.tmp)
        self.assertEqual(problems, [], "\n" + "\n".join(problems))


for _case in ORIGINAL + RECORDED:
    def _make(case):
        return lambda self: self.check(case)
    setattr(ParityTest, "test_" + _case.replace("-", "_"), _make(_case))


class PureParityTest(unittest.TestCase):
    def test_study_hash(self):
        with open(os.path.join(pr.PARITY, "study-hash.json"), encoding="utf-8") as handle:
            golden = json.load(handle)
        for case in golden["pure"]:
            self.assertEqual(store.study_hash(case["path"], windows=bool(case.get("windows"))), case["hash"], case["path"])

    @unittest.skipUnless(hasattr(time, "tzset"), "setting the time zone needs time.tzset (not on Windows)")
    def test_schedule_maths(self):
        with open(os.path.join(pr.PARITY, "schedules.json"), encoding="utf-8") as handle:
            golden = json.load(handle)
        old = os.environ.get("TZ")
        os.environ["TZ"] = golden["tz"]
        time.tzset()
        try:
            for case in golden["pure"]:
                now = scheduler.dt_local(case["now"])
                rec = scheduler.normalize(case["payload"], now)
                self.assertEqual(rec["summaryText"], case["summaryText"], case["name"])
                self.assertEqual(rec["nextRunAt"], case["nextRunAt"], case["name"])
                recurrence = json.loads(json.dumps(rec["recurrence"]))
                recurrence["timezone"] = "<tz>"
                self.assertIsNone(pr.json_diff(recurrence, case["recurrence"]), case["name"])
                fires, cursor = [], now
                for _ in range(6):
                    cursor = scheduler.next_fire(rec, cursor)
                    if cursor is None:
                        break
                    fires.append(scheduler.dt_iso(cursor))
                self.assertEqual(fires, case["fires"], case["name"])
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

    def test_export_contract_detects_changes(self):
        original = "\n".join(["#!/bin/sh", "set -u", "cd /study && sas -sysin a.sas || echo failed",
                              "cd /study && sas -sysin b.sas || echo failed"])
        instrumented = "\n".join(["#!/bin/sh", "set -u", "bs_finished=0", "cd /study && sas -sysin a.sas", "bs_exit=$?",
                                  "cd /study && sas -sysin b.sas"])
        self.assertEqual(pr.export_contract(original), pr.export_contract(instrumented))
        self.assertNotEqual(pr.export_contract(original), pr.export_contract(instrumented.replace("b.sas", "c.sas")))
        self.assertNotEqual(pr.export_contract(original), pr.export_contract(instrumented.replace("/study", "/wrong")))


if __name__ == "__main__":
    unittest.main()
