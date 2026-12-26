# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Shared test helpers: import paths and a fresh copy of the xyz101 study."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "python", ROOT / "tests" / "fixtures"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import sample_study

FIXTURES = ROOT / "tests" / "fixtures"
FAKE_SAS = [sys.executable, str(FIXTURES / "fake_sas.py")]


def build_study(target: os.PathLike, fake: str = "") -> Path:
    """Write xyz101 under target. fake, when given, is prepended to every
    program as a fake-SAS header, e.g. "sleep=0.3 exit=0"."""
    root = sample_study.build(target)
    if fake:
        for path in root.rglob("*.sas"):
            if path.name == "setup.sas":
                continue
            text = path.read_text(encoding="utf-8")
            path.write_text(f"/* fake: {fake} */\n{text}", encoding="utf-8")
        for log in root.rglob("*.log"):           # keep the old logs newer than programs
            program = log.with_suffix(".sas")
            stamp = program.stat().st_mtime + 5
            os.utime(log, (stamp, stamp))
    return root


def set_fake(root: Path, program: str, header: str) -> None:
    """Replace the fake header of one program."""
    path = next(root.rglob(program))
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines and lines[0].startswith("/* fake:"):
        lines = lines[1:]
    path.write_text(f"/* fake: {header} */\n" + "\n".join(lines), encoding="utf-8")


class TempStudy:
    """Context manager: a temp folder with xyz101 built in it."""

    def __init__(self, fake: str = ""):
        self.fake = fake
        self._tmp = None
        self.root = None

    def __enter__(self) -> Path:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = build_study(Path(self._tmp.name) / "xyz101", self.fake)
        return self.root

    def __exit__(self, *exc) -> None:
        self._tmp.cleanup()
