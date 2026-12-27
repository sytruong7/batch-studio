#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Environment check for the Python edition (R: tools/check_env.R).

    python3 tools/check_env.py

Reports the Python version against the target, the data folder, the SAS
command, the R and Python interpreters used for R / Python studies, node (JS
tests only), Rscript and the R edition (parity tools only), and whether a
detached worker can be started. Exit 0 when everything required is present.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

ok = True


def line(label: str, value: str, good: bool = True, required: bool = True) -> None:
    global ok
    mark = "ok  " if good else ("FAIL" if required else "warn")
    print(f"[{mark}] {label:<22} {value}")
    if not good and required:
        ok = False


def main() -> int:
    version = sys.version_info
    line("Python", f"{version.major}.{version.minor}.{version.micro} ({sys.executable}) (target 3.9 or later)",
         version >= (3, 9))
    if version < (3, 9):
        print("\nSomething required is missing (see FAIL above).")
        return 1
    from batchstudio import config, procs, store, util
    cfg = config.load_config({"scheduler": False}, app_dir=APP)
    try:
        store.configure(cfg["data_dir"])
        line("data folder", cfg["data_dir"])
    except OSError as exc:
        line("data folder", f"{cfg['data_dir']} ({exc})", False)
    if cfg["server_roots"]:
        line("server roots", ", ".join(cfg["server_roots"]))
    if cfg["dropped_roots"]:
        line("server roots missing", ", ".join(cfg["dropped_roots"]), False, required=False)
    settings = store.load_settings()
    sas = util.split_command(settings["sasExecutable"])
    found = bool(sas) and (util.is_file(sas[0]) or bool(shutil.which(sas[0])))
    line("SAS command", " ".join(sas) + (" (found)" if found else " (NOT FOUND on PATH - set it in Settings)"),
         found, required=False)
    r_info = config.r_info(settings["rExecutable"])
    line("Rscript (R studies)", f"{settings['rExecutable']} R {r_info['rscriptVersion'] or 'not found'}",
         bool(r_info["rscriptVersion"]), required=False)
    py_info = config.python_info()
    line("Python (Py studies)", f"{settings['pythonExecutable']} Python {py_info['version'] or 'not found'}",
         bool(py_info["version"]), required=False)
    node = shutil.which("node")
    line("node", f"{node} (JS tests only)" if node else "not found (JS tests only)", bool(node), required=False)
    r_app = os.environ.get("BATCH_STUDIO_R_APP", os.path.join(os.path.dirname(APP), "r"))
    have_r_app = os.path.isfile(os.path.join(r_app, "R", "sasdeps.R"))
    line("R edition (parity)", r_app if have_r_app else f"{r_app} not found (parity tools and interop tests only)",
         have_r_app and bool(shutil.which("Rscript")), required=False)

    # A detached worker must outlive this process: start `bs_cli.py selftest`
    # the way the app starts run workers and wait for its answer.
    out = os.path.join(tempfile.mkdtemp(prefix="bs-check-"), "selftest.log")
    try:
        proc = procs.spawn_detached([cfg["python"], os.path.join(APP, "bs_cli.py"), "selftest"], out)
    except OSError as exc:
        line("detached worker", f"could not start: {exc}", False)
    else:
        deadline = time.time() + 15
        text = ""
        while time.time() < deadline:
            if os.path.isfile(out):
                with open(out, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
                if "selftest ok" in text:
                    break
            time.sleep(0.2)
        try:
            proc.wait(5)
        except Exception:  # noqa: BLE001
            pass
        good = "selftest ok" in text
        line("detached worker", f"ok: {cfg['python']}" if good else f"no answer: {text.strip()}", good)
    print("\nEverything required is present." if ok else "\nSomething required is missing (see FAIL above).")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
