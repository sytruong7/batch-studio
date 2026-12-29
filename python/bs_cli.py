#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - headless commands.

    python bs_cli.py check [--root R]              environment and configuration check
    python bs_cli.py plan --root R [--json]
    python bs_cli.py run --root R [--classes sdtm,adam] [--programs a,b] [--mode waves] [--workers 4] [--policy p]
    python bs_cli.py run --schedule <id>           what cron / Task Scheduler / Connect call
    python bs_cli.py run-worker <runfile>          execute a prepared run record (the app starts this)
    python bs_cli.py selftest                      used by tools/check_env.py
Global: --data-dir D (before the command). Same commands, output and exit
codes as the R edition's bs_cli.R (run: 0 ok, 1 warnings, 2 error/skipped,
3 could not start).

From a Posit Connect scheduled document: `import bs_cli; bs_cli.main(["run", "--schedule", id])`.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from batchstudio import config, jsonio, runfiles, runner, sasdeps, scheduler, store, study, util, worker  # noqa: E402
from batchstudio.errors import NotFound, RunConflict  # noqa: E402

PROG = "bs_cli.py"


def usage() -> str:
    return "\n".join([
        f"usage: {PROG} [--data-dir DIR] {{check,plan,run,run-worker,selftest}} ...",
        "  check [--root R]",
        "  plan --root R [--json]",
        "  run [--root R | --schedule ID] [--classes C] [--programs P] [--mode {sequential,waves}]",
        "      [--workers N] [--policy {continue,skip-dependents,stop}]",
        "  run-worker RUNFILE"])


class UsageError(Exception):
    pass


def parse(args):
    opts = {"data_dir": None, "command": None, "root": None, "json": False, "schedule": None, "classes": "",
            "programs": "", "mode": "sequential", "workers": 2, "policy": "skip-dependents", "runfile": None}
    i = 0

    def value():
        if i + 1 >= len(args):
            raise UsageError(f"argument {args[i]}: expected one argument")
        return args[i + 1]

    while i < len(args):
        a = args[i]
        if a == "--data-dir":
            opts["data_dir"] = value()
            i += 2
            continue
        if a.startswith("--data-dir="):
            opts["data_dir"] = a[len("--data-dir="):]
            i += 1
            continue
        if opts["command"] is None and not a.startswith("-"):
            if a not in ("check", "plan", "run", "run-worker", "selftest"):
                raise UsageError(f"invalid choice: '{a}'")
            opts["command"] = a
            i += 1
            continue
        if a == "--root":
            opts["root"] = value()
            i += 2
            continue
        if a == "--json":
            opts["json"] = True
            i += 1
            continue
        if a in ("--schedule", "--classes", "--programs"):
            opts[a[2:]] = value()
            i += 2
            continue
        if a == "--mode":
            opts["mode"] = value()
            if opts["mode"] not in runner.MODES:
                raise UsageError(f"argument --mode: invalid choice: '{opts['mode']}'")
            i += 2
            continue
        if a == "--workers":
            w = value()
            if not re.match(r"^-?[0-9]+$", w):
                raise UsageError(f"argument --workers: invalid int value: '{w}'")
            opts["workers"] = int(w)
            i += 2
            continue
        if a == "--policy":
            opts["policy"] = value()
            if opts["policy"] not in runner.POLICIES:
                raise UsageError(f"argument --policy: invalid choice: '{opts['policy']}'")
            i += 2
            continue
        if opts["command"] == "run-worker" and opts["runfile"] is None and not a.startswith("-"):
            opts["runfile"] = a
            i += 1
            continue
        raise UsageError(f"unrecognized arguments: {a}")
    if opts["command"] == "plan" and opts["root"] is None:
        raise UsageError("the following arguments are required: --root")
    if opts["command"] == "run-worker" and opts["runfile"] is None:
        raise UsageError("the following arguments are required: runfile")
    return opts


def out(*parts) -> None:
    print("".join(str(p) for p in parts), flush=True)


def err(*parts) -> None:
    print("".join(str(p) for p in parts), file=sys.stderr, flush=True)


def make_ctx(opts) -> config.Context:
    overrides = {"scheduler": False}
    if opts["data_dir"] is not None:
        overrides["data_dir"] = opts["data_dir"]
    return config.Context(config.load_config(overrides, app_dir=APP_DIR))


REQUIRED = ["www/index.html", "www/css/batch-studio.css", "www/css/theme.css", "www/js/bs-app.js",
            "www/js/bs-py-bridge.js", "batchstudio/sasdeps.py", "batchstudio/runner.py", "config/domain_order.json",
            "run_batch_studio.py"]


def cmd_check(ctx, opts) -> int:
    out(config.APP_NAME, " ", config.VERSION, " (Python edition)")
    out("Python ", platform.python_version(), " (", sys.executable, ")")
    out("User data folder: ", store.data_dir())
    missing = [f for f in REQUIRED if not os.path.exists(os.path.join(ctx.cfg["app_dir"], f))]
    out("App files: ", "all present" if not missing else "MISSING " + ", ".join(missing))
    settings = store.load_settings()
    exe = util.split_command(settings["sasExecutable"])
    found = bool(exe) and (util.is_file(exe[0]) or bool(shutil.which(exe[0])))
    out("SAS command: ", " ".join(exe), " (", "found" if found else "NOT FOUND on PATH - set it in Settings", ")")
    order = classify_order(ctx, opts["root"])
    out("Domain order: ", order["source"], " (", len(order["sdtm"]), " SDTM, ", len(order["adam"]), " ADaM)")
    if opts["root"] is not None:
        root = util.norm_root(opts["root"])
        programs = sasdeps.scan_study(root, setup_names=settings.get("setupNames") or sasdeps.DEFAULT_SETUP_NAMES,
                                      language=store.study_language(root))
        with_logs = sum(1 for p in programs if p["log_path"])
        out("Study ", root, ": ", len(programs), " programs, ", with_logs, " with logs")
    return 2 if missing else 0


def classify_order(ctx, root):
    from batchstudio import classify
    return classify.load_domain_order(root, study.default_domain_order_file(ctx))


def cmd_plan(ctx, opts) -> int:
    root = util.norm_root(opts["root"])
    if not os.path.isdir(root):
        err("ERROR: study folder not found: ", root)
        return 3
    settings = store.load_settings()
    programs = sasdeps.scan_study(root, setup_names=settings.get("setupNames") or sasdeps.DEFAULT_SETUP_NAMES,
                                  language=store.study_language(root))
    plan = study.make_plan(ctx, root, programs)
    if opts["json"]:
        out(jsonio.to_json(sasdeps.plan_as_list(plan), pretty=True))
        return 0
    for w, names in enumerate(plan["waves"]):
        out("wave ", w, ": ", ", ".join(f"{n} [{plan['classes'][n]}]" for n in names))
    for cycle in plan["cycles"]:
        out("cycle: ", " -> ".join(cycle))
    return 0


def run_exit_code(record: dict) -> int:
    s = record["summary"]
    if s["errors"] or s["skipped"]:
        return 2
    return 1 if any((r.get("issues") or {}).get("warnings") for r in record["programs"]) else 0


def run_inline(ctx, body: dict, source: str) -> dict:
    """Build, lock and execute a run in this process (the headless `run`)."""
    root = util.norm_root(body["root"])
    state = study.study(ctx, root)
    req = dict(body)
    req["root"] = root
    req["source"] = body.get("source") or source
    if req.get("user") is None:
        req["user"] = study.whoami(ctx, None)
    record = runner.build_record(req, settings=store.load_settings(), programs=state["programs"],
                                 app_dir=ctx.cfg["app_dir"])
    got = runfiles.lock_acquire(root, record["runId"])
    if not got["ok"]:
        raise RunConflict(got["active"])
    runfile = runfiles.run_file(root, record["runId"])
    store.write_json(runfile, record)
    out("Run ", record["runId"], " started for ", root)
    return worker.worker_main(runfile)


def cmd_run(ctx, opts) -> int:
    if opts["schedule"] is None and opts["root"] is None:
        err("ERROR: run needs --root or --schedule")
        return 3
    try:
        if opts["schedule"] is not None:
            rec = scheduler.get(opts["schedule"])
            if rec is None:
                err("ERROR: schedule ", opts["schedule"], " not found")
                return 3
            minute = time.strftime("%Y%m%dT%H%M")
            if not runfiles.exclusive_create(scheduler.firing_path(rec, "cli" + minute), util.now_iso()):
                err("ERROR: schedule ", rec["id"], " already fired this minute")
                return 3
            record = run_inline(ctx, study.scheduled_body(ctx, rec), "schedule:" + rec["id"])
        else:
            root = study.allow_root(ctx, opts["root"])
            state = study.scan(ctx, root)
            plan = study.make_plan(ctx, root, state["programs"])
            names = list(plan["order"])
            if opts["classes"]:
                wanted = [c.strip().lower() for c in opts["classes"].split(",")]
                names = [n for n in names if plan["classes"][n] in wanted]
            if opts["programs"]:
                wanted = [p.strip() for p in opts["programs"].split(",")]
                names = [n for n in names if n in wanted]
            record = run_inline(ctx, {"root": root, "programs": names, "orderMode": "dependency",
                                      "options": {"executionMode": opts["mode"], "maxWorkers": opts["workers"],
                                                  "failurePolicy": opts["policy"]}}, "cli")
    except (RunConflict, ValueError, NotFound) as exc:
        err("ERROR: ", exc)
        return 3
    for row in record["programs"]:
        extra = f" ({row['skipReason']})" if row.get("skipReason") else ""
        out("  ", util.ljust(row["status"], 10), " ", row["name"], extra)
    s = record["summary"]
    out(f"Done: {s['ran']} ran, {s['errors']} error(s), {s['skipped']} skipped, {s['cancelled']} cancelled")
    return run_exit_code(record)


def main(args=None) -> int:
    args = sys.argv[1:] if args is None else list(args)
    try:
        opts = parse(args)
    except UsageError as exc:
        err(usage())
        err(f"{PROG}: error: {exc}")
        return 2
    if opts["command"] == "selftest":
        time.sleep(1)
        out("selftest ok ", os.getpid())
        return 0
    try:
        ctx = make_ctx(opts)
    except OSError as exc:
        err("ERROR: cannot create the data folder - ", exc)
        return 2
    if opts["command"] is None:
        err(usage())
        return 2
    if opts["command"] == "check":
        return cmd_check(ctx, opts)
    if opts["command"] == "plan":
        return cmd_plan(ctx, opts)
    if opts["command"] == "run":
        return cmd_run(ctx, opts)
    worker.ignore_signals()
    try:
        record = worker.worker_main(opts["runfile"])
    except Exception as exc:  # noqa: BLE001
        err("ERROR: ", exc)
        return 3
    return run_exit_code(record)


if __name__ == "__main__":
    sys.exit(main())
