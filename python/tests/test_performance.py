# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Performance budgets (R: test-performance.R). Skipped unless BATCH_STUDIO_PERF=1."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest

import helpers  # noqa: F401  (puts the app on sys.path)
from batchstudio import saslog, sasdeps

PERF = os.environ.get("BATCH_STUDIO_PERF") == "1"


def synthetic_log(path: str, target_mb: int = 50) -> None:
    block = "\n".join([
        "1                                                          The SAS System",
        "12         data adam.adsl;",
        "13           merge sdtm.dm(in=a) sdtm.ex;",
        "NOTE: There were 120 observations read from the data set SDTM.DM.",
        "NOTE: Variable X is uninitialized.",
        "WARNING: The variable AGEU in the DROP, KEEP, or RENAME list has never been referenced.",
        "ERROR: Variable TRT01A not found.",
        "       The variable may be misspelled",
        "NOTE: The data set ADAM.ADSL has 120 observations and 58 variables.",
        "NOTE: DATA statement used (Total process time):",
        "      real time           0.04 seconds",
        "      cpu time            0.01 seconds",
        ""]) + "\n"
    reps = -(-target_mb * 1024 * 1024 // len(block.encode()))
    chunk = (block * 2000).encode()
    with open(path, "wb") as handle:
        for _ in range(-(-reps // 2000)):
            handle.write(chunk)


@unittest.skipUnless(PERF, "set BATCH_STUDIO_PERF=1 to run the performance budgets")
class PerformanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bs-perf-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_saslog_cold_50_mb_within_3_s_and_append_within_0_2_s(self):
        path = os.path.join(self.tmp, "big.log")
        synthetic_log(path)
        saslog.clear_cache()
        t0 = time.perf_counter()
        saslog.load(path)
        cold = time.perf_counter() - t0
        time.sleep(0.05)
        with open(path, "a") as handle:
            handle.write("".join(f"NOTE: extra {i}\n" for i in range(1, 11)))
        t0 = time.perf_counter()
        saslog.load(path, tail=400)
        append = time.perf_counter() - t0
        print(f"saslog: {os.path.getsize(path) / 2 ** 20:.1f} MB cold {cold:.2f} s, append {append:.3f} s")
        self.assertLessEqual(cold, 3)
        self.assertLessEqual(append, 0.2)

    def test_a_5000_line_program_splits_in_under_50_ms(self):
        block = ["data adam.xN(keep=a b) work.t;", "  set sdtm.dm(in=a) sdtm.ex end=eof;", "  if a then x = 'a;b';",
                 "run;", "/* comment; */ proc sort data=adam.xN out=adam.yN; by usubjid; run;"]
        lines = block * 1000
        src = "\n".join(line.replace("N", str(i + 1)) for i, line in enumerate(lines))
        sasdeps.split_statements(src)
        t0 = time.perf_counter()
        sasdeps.split_statements(src)
        elapsed = time.perf_counter() - t0
        print(f"split: {elapsed:.3f} s")
        self.assertLess(elapsed, 0.05)

    def test_scan_of_1500_programs_cold_60_s_warm_10_s_plan_2_s(self):
        root = os.path.join(self.tmp, "big")
        for i in range(1, 1501):
            folder = os.path.join(root, "pgm", ("sdtm", "adam", "tlf")[i % 3])
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"p{i:04d}.sas"), "w") as handle:
                handle.write(f"data lib.d{i}; set lib.d{max(1, i - 1)}; run;\n"
                             f"proc sql; create table lib.s{i} as select * from lib.d{i}; quit;\n")
        sasdeps.clear_cache()
        t0 = time.perf_counter()
        programs = sasdeps.scan_study(root)
        cold = time.perf_counter() - t0
        t0 = time.perf_counter()
        sasdeps.scan_study(root)
        warm = time.perf_counter() - t0
        t0 = time.perf_counter()
        sasdeps.plan_run(programs)
        plan = time.perf_counter() - t0
        print(f"scan cold {cold:.1f} s, warm {warm:.1f} s, plan {plan:.2f} s")
        self.assertLessEqual(cold, 60)
        self.assertLessEqual(warm, 10)
        self.assertLessEqual(plan, 2)


if __name__ == "__main__":
    unittest.main()
