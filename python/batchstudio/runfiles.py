# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - cross-process run coordination.

R: R/runner_files.R. Runs execute in detached worker processes, coordinated by
files under runs/<study hash>/ that both editions share:

    active.lock          {"runId", "pid", "host", "startedAt"} - one active run per study
    <runId>.cancel       a cancel request; the worker sees it within 0.2 s
    <runId>.json         the run record (only the worker writes it while it runs)
    <runId>.progress.log append-only progress events
    <runId>.worker.log   the worker's stdout/stderr
"""

from __future__ import annotations

import os
import re
import time
from typing import Optional
from urllib.parse import quote

from . import config, jsonio, procs, store, util

TERMINAL = ("Ran", "Error", "Skipped", "Cancelled")


def lock_path(root: str) -> str:
    return os.path.join(store.runs_dir(root), "active.lock")


def cancel_path(root: str, run_id: str) -> str:
    return os.path.join(store.runs_dir(root), f"{run_id}.cancel")


def run_file(root: str, run_id: str) -> str:
    return os.path.join(store.runs_dir(root), f"{run_id}.json")


def progress_path(root: str, run_id: str) -> str:
    return os.path.join(store.runs_dir(root), f"{run_id}.progress.log")


def valid_run_id(run_id: str) -> bool:
    return bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", run_id or "")) and ".." not in run_id


def run_summary(rows) -> dict:
    st = [str(r.get("status") or "") for r in rows]
    warn = [bool((r.get("issues") or {}).get("warnings")) for r in rows]
    return {"total": len(rows), "ran": st.count("Ran"), "errors": st.count("Error"),
            "warnings": sum(1 for s, w in zip(st, warn) if s == "Ran" and w),
            "skipped": st.count("Skipped"), "cancelled": st.count("Cancelled"),
            "running": st.count("Running"), "finished": sum(1 for s in st if s in TERMINAL)}


def progress_append(runfile: str, record: dict, event: str, row: Optional[dict] = None, run_id: str = "") -> None:
    """One line per event: ts|event|finished|total|name|status|exit|errors|warnings."""
    summary = run_summary(record["programs"])

    def field(value) -> str:
        if value is None or value == []:
            return ""
        return str(value)

    status = (record.get("status") if event == "run-end" else "") if row is None else row.get("status", "")
    issues = (row or {}).get("issues") or {}
    values = [util.now_iso(), event, str(summary["finished"]), str(summary["total"]),
              "" if row is None else quote(row["name"], safe=""), str(status or ""),
              field((row or {}).get("exitCode")), field(issues.get("errors") if row else None),
              field(issues.get("warnings") if row else None)]
    path = re.sub(r"\.json$", ".progress.log", runfile)
    try:
        with open(path, "ab") as handle:
            handle.write(("|".join(values) + "\n").encode("utf-8"))
    except OSError as exc:
        config.log(f"[run {run_id}] could not append progress: {exc}")


def run_progress(run_id: str, offset: int = 0) -> Optional[dict]:
    """Complete progress lines from offset (R: bs_run_progress)."""
    if not valid_run_id(run_id):
        return None
    base = os.path.join(store.data_dir(), "runs")
    try:
        folders = sorted(os.path.join(base, d) for d in os.listdir(base))
    except OSError:
        return None
    for folder in folders:
        if not os.path.isdir(folder) or not os.path.isfile(os.path.join(folder, f"{run_id}.json")):
            continue
        path = os.path.join(folder, f"{run_id}.progress.log")
        result = {"offset": int(offset), "lines": [], "exists": os.path.isfile(path)}
        if not result["exists"]:
            return result
        with open(path, "rb") as handle:
            handle.seek(int(offset))
            raw = handle.read(1048576)
        end = raw.rfind(b"\n")
        if end < 0:
            return result
        text = jsonio.decode_utf8(raw[:end + 1])
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        result["lines"] = [re.sub(r"\r$", "", line) for line in lines]
        result["offset"] = int(offset) + end + 1
        return result
    return None


def exclusive_create(path: str, text: str) -> bool:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    except OSError:
        return False
    return True


def lock_read(root: str) -> Optional[dict]:
    path = lock_path(root)
    if not os.path.isfile(path):
        return None
    try:
        out = jsonio.from_json(jsonio.read_text(path))
    except (OSError, ValueError):
        return None
    return out if isinstance(out, dict) else None


def lock_is_stale(root: str, lock: Optional[dict]) -> bool:
    """Stale when its worker is gone (same host), or - on another host - it is
    older than 24 h and its record has not changed for 1 h."""
    if lock is None:
        return True
    run_id = lock.get("runId") or ""
    record = store.read_json(run_file(root, run_id), None) if run_id else None
    if isinstance(record, dict) and (record.get("status") or "") not in ("queued", "running"):
        return True
    if util.same_host(lock.get("host") or "", util.host()):
        return not procs.pid_alive(lock.get("pid"))
    now = time.time()
    try:
        old_lock = now - os.stat(lock_path(root)).st_mtime > 24 * 3600
    except OSError:
        old_lock = False
    try:
        quiet = now - os.stat(run_file(root, run_id)).st_mtime > 3600
    except OSError:
        quiet = True
    return old_lock and quiet


def run_mark_dead(root: str, run_id: str, reason: str = "worker stopped") -> Optional[dict]:
    path = run_file(root, run_id)
    record = store.read_json(path, None)
    if not isinstance(record, dict) or (record.get("status") or "") not in ("queued", "running"):
        return None
    for row in record.get("programs") or []:
        if row.get("status") not in TERMINAL:
            row["status"] = "Error"
            row["skipReason"] = reason
            if not row.get("endedAt"):
                row["endedAt"] = util.now_iso()
    record["status"] = "finished"
    record["finishedAt"] = util.now_iso()
    record["summary"] = run_summary(record["programs"])
    store.write_json(path, record)
    return record


def lock_acquire(root: str, run_id: str, pid: Optional[int] = None) -> dict:
    """{"ok": True} or {"ok": False, "active": <runId>}."""
    pid = os.getpid() if pid is None else pid
    text = jsonio.to_json({"runId": run_id, "pid": int(pid), "host": util.host(), "startedAt": util.now_iso()},
                          pretty=True)
    for _ in range(2):
        if exclusive_create(lock_path(root), text):
            return {"ok": True}
        lock = lock_read(root)
        if not lock_is_stale(root, lock):
            return {"ok": False, "active": (lock or {}).get("runId") or ""}
        if lock is not None and lock.get("runId"):
            run_mark_dead(root, lock["runId"])
        try:
            os.remove(lock_path(root))
        except OSError:
            pass
    lock = lock_read(root)
    return {"ok": False, "active": (lock or {}).get("runId") or ""}


def lock_update(root: str, run_id: str, pid: int) -> bool:
    lock = lock_read(root)
    if lock is None or lock.get("runId") != run_id:
        return False
    lock["pid"] = int(pid)
    lock["host"] = util.host()
    store.write_json(lock_path(root), lock)
    return True


def lock_release(root: str, run_id: str) -> bool:
    lock = lock_read(root)
    if lock is not None and lock.get("runId") == run_id:
        try:
            os.remove(lock_path(root))
        except OSError:
            pass
    return True


def cancel_request(root: str, run_id: str) -> str:
    path = cancel_path(root, run_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    jsonio.write_text(path, "cancel\n")
    return path


def cancel_requested(root: str, run_id: str) -> bool:
    return os.path.exists(cancel_path(root, run_id))


def active_run(root: str) -> Optional[str]:
    """The active run id for a study (lock held by a live queued/running run), or None."""
    lock = lock_read(root)
    if lock is None:
        return None
    run_id = lock.get("runId") or ""
    if not run_id:
        return None
    record = store.read_json(run_file(root, run_id), None)
    if not isinstance(record, dict) or (record.get("status") or "") not in ("queued", "running"):
        return None
    if lock_is_stale(root, lock):
        return None
    return run_id
