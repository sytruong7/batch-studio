# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - the run worker.

R: R/worker.R. Executes one prepared run record (runs/<hash>/<runId>.json,
status "queued") in the foreground: `python bs_cli.py run-worker <runfile>`.

    sequential  list order, one at a time
    waves       a ready-queue: a program starts once every producer before it
                in the list has finished as Ran (any terminal status under the
                continue policy); at most maxWorkers at once
Failure policy: skip-dependents (default) | stop | continue.
<runId>.cancel stops the run; active.lock is released at the end.
"""

from __future__ import annotations

import os
import re
import signal
import tempfile
import time
from typing import Any, Dict, List, Optional

from . import config, jsonio, procs, runfiles, runner, saslog, store, util

TERMINAL = runfiles.TERMINAL


def launch_args(cmd: List[str]) -> List[str]:
    # On Windows, shlex (posix=False) keeps the quotes of "C:\Program Files\...\sas.exe".
    if util.IS_WINDOWS:
        return [re.sub(r'^"(.*)"$', r"\1", c) for c in cmd]
    return list(cmd)


class Worker:
    def __init__(self, runfile: str, record: dict):
        self.record = record
        self.runfile = runfile
        self.root = record["studyRoot"]
        self.run_id = record["runId"]
        self.cancel = False

    # ---- record -----------------------------------------------------------
    def persist(self) -> None:
        self.record["summary"] = runner.run_summary(self.record["programs"])
        store.write_json(self.runfile, self.record)

    def update(self, **fields) -> None:
        for k, v in fields.items():
            self.record[k] = v
        self.persist()

    def set_row(self, name: str, **fields) -> None:
        changed = None
        for row in self.record["programs"]:
            if row["name"] == name:
                previous = row.get("status")
                for k, v in fields.items():
                    row[k] = v
                if "status" in fields and previous != fields["status"]:
                    changed = row
        self.persist()
        if changed is not None:
            if changed["status"] == "Running":
                self.progress("start", changed)
            if changed["status"] in TERMINAL:
                self.progress("end", changed)
        if fields.get("status") in ("Skipped", "Cancelled") and "exitCode" not in fields:
            config.log(f"[run {self.run_id}] {name}: {fields['status']} reason={fields.get('skipReason') or ''}")

    def rows(self) -> Dict[str, dict]:
        return {r["name"]: r for r in self.record["programs"]}

    def progress(self, event: str, row: Optional[dict] = None) -> None:
        runfiles.progress_append(self.runfile, self.record, event, row, self.run_id)

    def cancelled(self) -> bool:
        if not self.cancel and runfiles.cancel_requested(self.root, self.run_id):
            self.cancel = True
        return self.cancel


def worker_main(runfile: str) -> dict:
    record = store.read_json(runfile, None)
    if not isinstance(record, dict) or record.get("runId") is None or record.get("programs") is None:
        raise ValueError(f"not a run record: {runfile}")
    w = Worker(runfile, record)
    w.update(status="running", startedAt=util.now_iso())
    options = w.record["options"]
    try:
        w.progress("run-start")
        if options.get("deleteOldLogs"):
            for row in w.record["programs"]:
                for suffix in (".log", ".lst"):
                    try:
                        os.remove(util.with_suffix(row["path"], suffix))
                    except OSError:
                        pass
        if options.get("executionMode") == "waves":
            run_waves(w)
        else:
            run_sequential(w)
    finally:
        for row in list(w.record["programs"]):
            if row["status"] in ("Not started", "Queued"):
                w.set_row(row["name"], status="Cancelled",
                          skipReason=row["skipReason"] if row.get("skipReason") else ("cancelled" if w.cancel else ""))
        w.update(status="cancelled" if w.cancel else "finished", finishedAt=util.now_iso())
        w.progress("run-end")
        summary = runner.run_summary(w.record["programs"])
        config.log(f"[run {w.run_id}] finished: {summary['ran']} ran, {summary['errors']} error, "
                   f"{summary['skipped']} skipped, {summary['cancelled']} cancelled")
        runner.prune_runs(w.root)
        runfiles.lock_release(w.root, w.run_id)
        try:
            os.remove(runfiles.cancel_path(w.root, w.run_id))
        except OSError:
            pass
    return w.record


def blocked_reason(row: dict, rows: Dict[str, dict], policy: str) -> str:
    """Why a program must be skipped, or ""."""
    if policy != "skip-dependents":
        return ""
    for producer in row.get("dependsOn") or []:
        status = rows[producer]["status"]
        if status in ("Error", "Skipped", "Cancelled"):
            if status == "Skipped":
                parts = (rows[producer].get("skipReason") or "").split(": ")
                origin = ": ".join(parts[1:]) if len(parts) > 1 else rows[producer].get("skipReason") or ""
            else:
                origin = producer
            return f"upstream failed: {origin}"
    return ""


def run_sequential(w: Worker) -> None:
    policy = w.record["options"]["failurePolicy"]
    stopped = False
    for name in [r["name"] for r in w.record["programs"]]:
        if w.cancelled():
            return
        rows = w.rows()
        if stopped:
            w.set_row(name, status="Cancelled", skipReason="stopped after a failure")
            continue
        reason = blocked_reason(rows[name], rows, policy)
        if reason:
            w.set_row(name, status="Skipped", skipReason=reason)
            continue
        job = start_one(w, rows[name])
        if job["child"] is None:
            status = job["status"]
        else:
            child = job["child"]
            while True:
                child.wait(runner.TICK)
                if not child.is_alive():
                    break
                if w.cancelled():
                    terminate(child)
                    break
                if job["timeout"] > 0 and time.time() - job["started"] > job["timeout"]:
                    job["timed_out"] = True
                    terminate(child)
                    break
            status = finish_one(w, job)
        if status == "Error" and policy == "stop":
            stopped = True


def run_waves(w: Worker) -> None:
    policy = w.record["options"]["failurePolicy"]
    max_workers = w.record["options"]["maxWorkers"]
    pending = [r["name"] for r in w.record["programs"]]
    running: Dict[str, dict] = {}
    stopped = False
    while True:
        if not pending and not running:
            break
        if w.cancelled():
            break
        rows = w.rows()
        for name in list(pending):
            row = rows[name]
            if stopped:
                w.set_row(name, status="Cancelled", skipReason="stopped after a failure")
                pending.remove(name)
                continue
            reason = blocked_reason(row, rows, policy)
            if reason:
                w.set_row(name, status="Skipped", skipReason=reason)
                pending.remove(name)
                rows = w.rows()
                continue
            ok_status = TERMINAL if policy == "continue" else ("Ran",)
            done = all(rows[p]["status"] in ok_status for p in (row.get("dependsOn") or []))
            if done and len(running) < max_workers:
                w.set_row(name, status="Queued")
                job = start_one(w, row)
                pending.remove(name)
                if job["child"] is None:
                    if job["status"] == "Error" and policy == "stop":
                        stopped = True
                else:
                    running[name] = job
        if not running:
            if pending and not w.cancelled():
                time.sleep(runner.TICK)
                continue
            break
        procs.wait_any([j["child"] for j in running.values()], runner.TICK)
        now = time.time()
        for name in list(running):
            job = running[name]
            child = job["child"]
            if child.is_alive() and job["timeout"] > 0 and now - job["started"] > job["timeout"]:
                job["timed_out"] = True
                terminate(child)
            if not child.is_alive():
                del running[name]
                if finish_one(w, job) == "Error" and policy == "stop":
                    stopped = True
    for name in list(running):                  # cancelled: stop what is still running
        job = running[name]
        terminate(job["child"])
        finish_one(w, job)


def start_one(w: Worker, row: dict) -> dict:
    """Start one program; returns a job (child None when it finished at once)."""
    if w.cancelled():
        w.set_row(row["name"], status="Cancelled", skipReason="cancelled")
        return {"child": None, "status": "Cancelled"}
    program = row["path"]
    log = util.with_suffix(program, ".log")
    lst = util.with_suffix(program, ".lst")
    language = w.record.get("language") or "sas"
    interpreter = w.record.get("command") or w.record.get("sasCommand") or []
    extra = (w.record["options"].get("sasOptions") or "") if language == "sas" else \
        (w.record["options"].get("commandOptions") or "")
    command = runner.build_command([str(x) for x in interpreter], program, log, lst, extra, language)
    started = time.time()
    w.set_row(row["name"], status="Running", startedAt=util.now_iso())
    if language == "sas":
        handle, console = tempfile.mkstemp(prefix="bs-console-", suffix=".txt")
        os.close(handle)
    else:
        console = log
        try:                                   # the console is the log: start it fresh
            open(log, "wb").close()
        except OSError:
            pass
    args = launch_args(command)
    trace_env = runner.dataset_trace_env(language, w.record.get("trace") is True, w.record.get("traceDir") or "",
                                         args[1:])
    config.log(f"[run {w.run_id}] {row['name']}: command: {' '.join(util.shlex_quote(a) for a in args)}"
               f"\n    cwd: {util.path_parent(program)}")
    try:
        child = procs.Child(args, util.path_parent(program), console, env=util.child_env(trace_env, log=config.log))
    except OSError as exc:
        reason = f"could not start {dict(sas='SAS', r='Rscript', python='Python')[language]}: {exc}"
        config.log(f"[run {w.run_id}] {row['name']}: Error: {reason}")
        w.set_row(row["name"], status="Error", endedAt=util.now_iso(), skipReason="", console=reason)
        if language == "sas":
            _remove(console)
        return {"child": None, "status": "Error"}
    return {"child": child, "name": row["name"], "started": started, "console": console, "log": log, "lst": lst,
            "language": language, "command": args,
            "timeout": float(w.record["options"].get("timeoutMinutes") or 0) * 60, "timed_out": False}


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def terminate(child: procs.Child) -> None:
    """SIGTERM, then kill the tree after the grace period."""
    if not child.is_alive():
        return
    if util.IS_WINDOWS:
        child.kill_tree()
    else:
        child.signal_term()
        child.wait(runner.KILL_GRACE_SECONDS)
        if child.is_alive():
            child.kill_tree()
    child.wait(runner.KILL_GRACE_SECONDS)
    child.kill_tree()                            # leftover grandchildren


def console_tail(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size > 4000:
            handle.seek(size - 4000)
        return jsonio.decode_utf8(handle.read(4000))


def finish_one(w: Worker, job: dict) -> str:
    child: procs.Child = job["child"]
    child.wait(None)
    exit_code = child.exit_status()
    child.close()
    language = job.get("language") or w.record.get("language") or "sas"
    if language == "python":
        # Python has no verbose command echo; keep the exact invocation as a
        # diagnostic footer alongside its console output.
        try:
            with open(job["log"], "a", encoding="utf-8") as handle:
                handle.write("\nCommand: " + " ".join(util.shlex_quote(a) for a in job["command"]) + "\n")
        except OSError as exc:
            config.log(f"[run {w.run_id}] could not log Python command: {exc}")
    output = console_tail(job["console"])
    if language == "sas":
        _remove(job["console"])

    def mt(p: str) -> Optional[float]:
        try:
            return os.stat(p).st_mtime if os.path.isfile(p) else None
        except OSError:
            return None

    log_mtime = mt(job["log"])
    log_updated = log_mtime is not None and log_mtime >= job["started"] - 1
    summary = None
    if log_updated:
        summary = saslog.summarize(job["log"]) if language == "sas" else saslog.code_summary(job["log"], language)
    summary = summary or {}
    issues = {"errors": int((summary.get("actionable") or {}).get("errors") or 0),
              "warnings": int((summary.get("actionable") or {}).get("warnings") or 0),
              "notable": int((summary.get("counts") or {}).get("notable") or 0),
              "notes": int((summary.get("counts") or {}).get("notes") or 0)}
    outputs = list(summary.get("outputs") or [])
    lst_mtime = mt(job["lst"])
    if language == "sas" and lst_mtime is not None and lst_mtime >= job["started"] - 1:
        outputs.append({"kind": "lst", "path": job["lst"], "exists": True})
    if w.cancelled():
        status, reason = "Cancelled", "cancelled"
    elif job["timed_out"]:
        status, reason = "Error", "timeout"
    elif language != "sas" and exit_code is not None and exit_code == 0:
        status, reason = "Ran", ""
    elif language == "sas" and exit_code is not None and 0 <= exit_code <= 1 and log_updated:
        status, reason = "Ran", ""
    else:
        status, reason = "Error", ("" if log_updated else "log was not written")
    w.set_row(job["name"], status=status, exitCode=None if exit_code is None else int(exit_code),
              endedAt=util.now_iso(), runtime=summary.get("realTime") or "", issues=issues,
              logUpdated=log_updated, outputs=outputs, skipReason=reason, console=output)
    config.log(f"[run {w.run_id}] {job['name']}: {status} exit={'-' if exit_code is None else exit_code}"
               f" reason={reason or '-'} log={job['log']} logUpdated={'TRUE' if log_updated else 'FALSE'}"
               f" runtime={summary.get('realTime') or ''}")
    if status == "Error":
        if language == "sas" and log_updated:
            errors: List[str] = []
            try:
                with open(job["log"], "r", encoding="utf-8", errors="replace") as handle:
                    for line in handle:
                        if line.startswith("ERROR"):
                            errors.append(line.rstrip("\r\n"))
                            if len(errors) >= 5:
                                break
            except OSError:
                errors = []
            if errors:
                config.log(f"[run {w.run_id}] {job['name']}: SAS errors:\n    " + "\n    ".join(errors))
        if output:
            lines = output.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            config.log(f"[run {w.run_id}] {job['name']}:\n    console:\n    " + "\n    ".join(lines[-20:]))
    return status


def ignore_signals() -> None:
    """A detached worker ignores Ctrl+C and hang-ups from the launcher's terminal."""
    for name in ("SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, signal.SIG_IGN)
            except (OSError, ValueError):
                pass
