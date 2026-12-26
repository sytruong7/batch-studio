#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Run the Python test suite (R: tools/run_r_tests.R).

    python3 tools/run_tests.py            every tests/test_*.py module
    python3 tools/run_tests.py runner     modules whose name contains "runner"

Skips: test_interop.py without Rscript and ../r (BATCH_STUDIO_R_APP);
test_performance.py unless BATCH_STUDIO_PERF=1. Uses only the standard library.
"""

from __future__ import annotations

import glob
import os
import sys
import unittest
import warnings

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(APP, "tests")


def main(argv) -> int:
    sys.path.insert(0, TESTS)
    sys.path.insert(0, APP)
    # Detached run workers are meant to outlive their Popen objects.
    warnings.filterwarnings("ignore", message="subprocess .* is still running", category=ResourceWarning)
    pattern = argv[0] if argv else ""
    names = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(TESTS, "test_*.py")))
    names = [n for n in names if pattern in n]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    print(f"\n{result.testsRun} tests, {len(result.failures) + len(result.errors)} failed, "
          f"{len(result.skipped)} skipped")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
