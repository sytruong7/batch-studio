# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Differential parser corpus: the Python parsers must give the R edition's
output on every generated SAS / R / Python source and log
(tests/parity/engine-corpus.json, written by tools/engine_oracle.R)."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import engine_corpus  # noqa: E402


class EngineCorpusTest(unittest.TestCase):
    def test_python_parsers_match_the_r_oracle(self):
        problems, total = engine_corpus.check()
        self.assertEqual(total, 0, "\n" + "\n".join(p[:400] for p in problems))


if __name__ == "__main__":
    unittest.main()
