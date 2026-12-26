#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Run the Node tests (tests/js/test_*.js): the R edition's UI tests, unchanged,
plus test_py_bridge.js. Needs node on PATH."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("node not found on PATH; the JS tests need Node.js")
        return 2
    failed = 0
    for path in sorted(glob.glob(os.path.join(APP, "tests", "js", "test_*.js"))):
        result = subprocess.run([node, path], capture_output=True, text=True)
        ok = result.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'} {os.path.basename(path)}")
        if not ok:
            failed += 1
            print((result.stdout + result.stderr)[-2000:])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
