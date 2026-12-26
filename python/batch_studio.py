#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - compatibility entry point for `python batch_studio.py ...`.

    python batch_studio.py [launcher flags]                 same as run_batch_studio.py
    python batch_studio.py [--data-dir D] check|plan|run|run-worker|selftest ...   same as bs_cli.py
"""

from __future__ import annotations

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

COMMANDS = {"check", "plan", "run", "run-worker", "selftest"}


def main(args=None) -> int:
    args = sys.argv[1:] if args is None else list(args)
    words = [a for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] != "--data-dir")]
    if words and words[0] in COMMANDS:
        import bs_cli
        return bs_cli.main(args)
    import run_batch_studio
    return run_batch_studio.main(args)


if __name__ == "__main__":
    sys.exit(main())
