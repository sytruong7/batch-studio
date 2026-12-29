# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Test browser-harness helpers without starting a browser."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("bs_e2e_harness", TESTS / "e2e" / "harness.py")
harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(harness)


class HarnessTest(unittest.TestCase):
    def test_windows_stop_uses_the_process_tree_command(self):
        process = mock.Mock(pid=12345)
        process.poll.return_value = None
        with mock.patch.object(harness.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            harness.stop_server_process(process, windows=True)
        self.assertEqual(run.call_args.args[0], ["taskkill", "/PID", "12345", "/T", "/F"])
        process.wait.assert_called_once_with(timeout=10)

    def test_rscript_prefers_override_then_path_then_the_newest_windows_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()

            def install(path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                return str(path)

            explicit = install(root / "override" / "Rscript.exe")
            on_path = install(root / "path" / "Rscript.exe")
            user = install(root / "local" / "Programs" / "R" / "R-4.10.0" / "bin" / "Rscript.exe")
            install(root / "Program Files" / "R" / "R-4.9.3" / "bin" / "Rscript.exe")
            env = {"BATCH_STUDIO_RSCRIPT": explicit, "LOCALAPPDATA": str(root / "local"),
                   "ProgramFiles": str(root / "Program Files")}
            which = mock.Mock(return_value=on_path)
            self.assertEqual(harness.find_rscript(env, windows=True, which=which), explicit)
            which.assert_not_called()
            del env["BATCH_STUDIO_RSCRIPT"]
            self.assertEqual(harness.find_rscript(env, windows=True, which=which), on_path)
            which.return_value = None
            self.assertEqual(harness.find_rscript(env, windows=True, which=which), user)
            self.assertIsNone(harness.find_rscript(env, windows=False, which=which))

    def test_fake_sas_writes_two_warning_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sample.sas"
            log = source.with_suffix(".log")
            source.write_text("/* fake: warn=2 */\ndata work.sample; run;\n", encoding="utf-8")
            out = subprocess.run([sys.executable, str(TESTS / "fixtures" / "fake_sas.py"),
                                  "-sysin", str(source), "-log", str(log)], capture_output=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            warnings = [line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("WARNING:")]
            self.assertEqual(len(warnings), 2)
