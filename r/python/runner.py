# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - run engine.

Starts SAS programs in the planned order and keeps an atomic JSON run record.

  sequential  list order, one at a time
  waves       a ready-queue: a program starts once every producer before it in
              the list has finished as Ran (never DoLoup's same-class stages,
              which ran ADSL and ADAE together)
Failure policy: skip-dependents (default) | stop | continue.

Batch commands, log inspection, process cancellation and execution are
adapted from DoLoup.
"""

from __future__ import annotations

import logging
import os
import math
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import saslog
import sasdeps
import store

TERMINAL = {"Ran", "Error", "Skipped", "Cancelled"}
POLICIES = {"skip-dependents", "stop", "continue"}
MODES = {"sequential", "waves"}
KEEP_RUNS = 200
KILL_GRACE_SECONDS = 5.0
TICK = 0.2

_RUNS: Dict[str, dict] = {}
_ACTIVE: Dict[str, str] = {}             # study root -> run id
_PROCESSES: Dict[str, List[subprocess.Popen]] = {}
_CANCEL: Dict[str, threading.Event] = {}
_LOCK = threading.RLock()


class RunConflict(Exception):
    def __init__(self, active_id: str):
        super().__init__(f"a run is already active for this study: {active_id}")
        self.active_id = active_id


class RunRequestError(ValueError):
    pass


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def split_command(value) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return shlex.split(str(value or "sas"), posix=os.name != "nt")


# ---------------------------------------------------------------------------
# Building a run
# ---------------------------------------------------------------------------

def _normalize_options(options: Optional[dict], settings: dict) -> dict:
    options = dict(options or {})
    mode = options.get("executionMode") or "sequential"
    policy = options.get("failurePolicy") or "skip-dependents"
    if mode not in MODES:
        raise RunRequestError(f"executionMode must be one of {sorted(MODES)}")
    if policy not in POLICIES:
        raise RunRequestError(f"failurePolicy must be one of {sorted(POLICIES)}")
    timeout = options.get("timeoutMinutes")
    if not timeout:
        try:
            timeout = store.timeout_number(settings.get("timeoutMinutes", 0))
        except ValueError:
            logging.getLogger(__name__).warning("Ignoring invalid stored timeoutMinutes; using 0 minutes.")
            timeout = 0
    return {
        "executionMode": mode,
        "maxWorkers": max(1, min(16, int(options.get("maxWorkers") or settings.get("maxWorkers") or 2))),
        "failurePolicy": policy,
        "productionOnly": bool(options.get("productionOnly")),
        "deleteOldLogs": bool(options.get("deleteOldLogs")),
        "sasOptions": str(options.get("sasOptions") if options.get("sasOptions") is not None
                          else settings.get("sasOptions") or ""),
        "timeoutMinutes": float(timeout),
    }


def build_record(req: dict, settings: Optional[dict] = None,
                 programs: Optional[List[sasdeps.ProgramDeps]] = None) -> dict:
    """Validate a RunRequest and turn it into a 'queued' run record."""
    settings = settings or store.load_settings()
    root = str(Path(req.get("root") or "").expanduser())
    if not root or not Path(root).is_dir():
        raise RunRequestError(f"study folder not found: {root}")
    names = [str(n) for n in (req.get("programs") or [])]
    if not names:
        raise RunRequestError("At least one program must be selected.")
    options = _normalize_options(req.get("options"), settings)

    programs = programs if programs is not None else sasdeps.scan_study(
        root, setup_names=settings.get("setupNames") or sasdeps.DEFAULT_SETUP_NAMES)
    by_name = {p.name: p for p in programs}
    missing = [n for n in names if n not in by_name]
    if missing:
        raise RunRequestError(f"unknown programs: {', '.join(missing)}")

    excluded = []
    if options["productionOnly"]:
        status = store.load_study_map(root, "status.json")
        kept = []
        for name in names:
            value = status.get(name.split("/")[-1].lower(), "Development")
            if value.lower() == "production":
                kept.append(name)
            else:
                excluded.append({"name": name, "status": value,
                                 "reason": "Production Run only executes Production programs"})
        if not kept:
            raise RunRequestError("No selected programs have Production status. Production Run was not started.")
        names = kept

    plan = sasdeps.plan_run(programs, selected=names,
                            overrides=store.load_study_map(root, "classes.json"))
    position = {n: i for i, n in enumerate(names)}
    depends: Dict[str, List[str]] = {n: [] for n in names}
    overrides = []
    for edge in plan.edges:
        if position[edge.producer] < position[edge.consumer]:
            depends[edge.consumer].append(edge.producer)
        elif not any(edge.producer in c and edge.consumer in c for c in plan.cycles):
            overrides.append({"consumer": edge.consumer, "producer": edge.producer})
    if overrides and not req.get("confirmViolations"):
        raise RunRequestError("order violations")

    run_id = f"r-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    rows = []
    for name in names:
        prog = by_name[name]
        path = Path(prog.path)
        try:
            program_modified_at = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(path.stat().st_mtime))
        except OSError:
            program_modified_at = ""
        rows.append({
            "name": name, "path": str(path), "folder": str(path.parent),
            "programModifiedAt": program_modified_at,
            "class": plan.classes[name], "group": plan.groups[name], "wave": plan.wave_of[name],
            "dependsOn": sorted(depends[name], key=position.__getitem__),
            "status": "Not started", "exitCode": None, "startedAt": "", "endedAt": "",
            "runtime": "", "issues": {"errors": 0, "warnings": 0, "notable": 0, "notes": 0},
            "logPath": str(path.with_suffix(".log")), "logUpdated": False, "outputs": [],
            "skipReason": "", "console": "",
        })
    return {
        "runId": run_id, "studyRoot": root, "createdAt": now_iso(),
        "source": req.get("source") or "manual", "user": req.get("user") or {},
        "options": options, "orderMode": req.get("orderMode") or "dependency",
        "orderOverrides": overrides, "excludedPrograms": excluded,
        "sasCommand": split_command(req.get("sasCommand") or settings.get("sasExecutable")),
        "programs": rows, "status": "queued", "startedAt": "", "finishedAt": "",
        "summary": _summary(rows),
    }


def _summary(rows: List[dict]) -> dict:
    def count(status: str) -> int:
        return sum(1 for r in rows if r["status"] == status)
    return {"total": len(rows), "ran": count("Ran"), "errors": count("Error"),
            "warnings": sum(1 for r in rows if r["status"] == "Ran" and r["issues"]["warnings"]),
            "skipped": count("Skipped"), "cancelled": count("Cancelled"),
            "running": count("Running"), "finished": sum(1 for r in rows if r["status"] in TERMINAL)}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def start(req: dict, sas_cmd=None, settings: Optional[dict] = None,
          programs: Optional[List[sasdeps.ProgramDeps]] = None, background: bool = True) -> str:
    """Validate, record and launch a run. Returns the run id."""
    if sas_cmd is not None:
        req = {**req, "sasCommand": sas_cmd}
    record = build_record(req, settings, programs)
    root_key = os.path.normcase(os.path.abspath(record["studyRoot"]))
    with _LOCK:
        active = _ACTIVE.get(root_key)
        if active and _RUNS.get(active, {}).get("status") in {"queued", "running"}:
            raise RunConflict(active)
        _ACTIVE[root_key] = record["runId"]
        _RUNS[record["runId"]] = record
        _PROCESSES[record["runId"]] = []
        _CANCEL[record["runId"]] = threading.Event()
    _persist(record)
    if background:
        threading.Thread(target=_execute, args=(record["runId"],), daemon=True,
                         name=f"batch-run-{record['runId'][-4:]}").start()
    else:
        _execute(record["runId"])
    return record["runId"]


def cancel_file(record: dict) -> Path:
    """runs/<hash>/<runId>.cancel - the R edition's cross-process cancel request."""
    return store.runs_dir(record["studyRoot"]) / f"{record['runId']}.cancel"


def lock_file(root: str) -> Path:
    """runs/<hash>/active.lock - the R edition's one-active-run lock."""
    return store.runs_dir(root) / "active.lock"


def run_record_file(path: os.PathLike) -> dict:
    """Load a prepared ('queued') run record, register it and execute it in the
    foreground (`batch_studio.py run-worker`). A watcher turns
    <runId>.cancel into cancel(); active.lock is released at the end when it
    still names this run. Returns the final record."""
    record = store.read_json(path, None)
    if not isinstance(record, dict) or "runId" not in record or "programs" not in record:
        raise ValueError(f"not a run record: {path}")
    run_id = record["runId"]
    with _LOCK:
        _RUNS[run_id] = record
        _PROCESSES[run_id] = []
        _CANCEL[run_id] = threading.Event()
        _ACTIVE[os.path.normcase(os.path.abspath(record["studyRoot"]))] = run_id
    stop = threading.Event()
    flag = cancel_file(record)

    def watch() -> None:
        while not stop.wait(TICK):
            if flag.exists():
                cancel(run_id)
                return
    watcher = threading.Thread(target=watch, daemon=True, name=f"batch-cancel-{run_id[-4:]}")
    watcher.start()
    try:
        _execute(run_id)
    finally:
        stop.set()
        try:
            flag.unlink()
        except OSError:
            pass
        lock = lock_file(record["studyRoot"])
        held = store.read_json(lock, {}) if lock.is_file() else {}
        if isinstance(held, dict) and held.get("runId") == run_id:
            try:
                lock.unlink()
            except OSError:
                pass
    return get(run_id)


def get(run_id: str) -> Optional[dict]:
    with _LOCK:
        record = _RUNS.get(run_id)
        if record is not None:
            return _copy(record)
    for path in (store.data_dir() / "runs").glob(f"*/{run_id}.json"):
        return store.read_json(path, None)
    return None


def active_run(root: str) -> Optional[str]:
    with _LOCK:
        run_id = _ACTIVE.get(os.path.normcase(os.path.abspath(root)))
        if run_id and _RUNS.get(run_id, {}).get("status") in {"queued", "running"}:
            return run_id
    return None


def list_runs(root: str, limit: int = 50, program: str = "", user: str = "") -> List[dict]:
    rows = []
    folder = store.runs_dir(root)
    files = sorted(folder.glob("r-*.json"), reverse=True) if folder.is_dir() else []
    for path in files:
        record = get(path.stem) or {}
        if user and (record.get("user") or {}).get("id") != user:
            continue
        if program and not any(p["name"] == program for p in record.get("programs", [])):
            continue
        rows.append({k: record.get(k) for k in ("runId", "createdAt", "startedAt", "finishedAt",
                                                 "status", "source", "user", "summary", "options",
                                                 "orderMode")})
        if len(rows) >= limit:
            break
    return rows


def change_states(root: str, programs) -> Dict[str, str]:
    states = {p.name: "" for p in programs}
    folder = store.runs_dir(root)
    files = sorted(folder.glob("r-*.json"), reverse=True)[:KEEP_RUNS] if folder.is_dir() else []
    if not files or not states:
        return states
    states = {name: "new" for name in states}
    current = {}
    for p in programs:
        try:
            current[p.name] = math.floor(os.path.getmtime(p.path))
        except OSError:
            current[p.name] = None
    seen = set()
    for path in files:
        record = get(path.stem) or {}
        for row in record.get("programs", []):
            name = row.get("name")
            if name not in states or name in seen or row.get("status") not in {"Ran", "Error"}:
                continue
            seen.add(name)
            states[name] = ""
            stamp = row.get("programModifiedAt") or row.get("startedAt")
            try:
                stamp = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", stamp.replace("Z", "+00:00"))
                baseline = math.floor(datetime.fromisoformat(stamp).timestamp())
            except (AttributeError, TypeError, ValueError, OverflowError, OSError):
                continue
            if current[name] is not None:
                modified = current[name] != baseline if row.get("programModifiedAt") else current[name] > baseline
                if modified:
                    states[name] = "modified"
        if len(seen) == len(states):
            break
    return states


def cancel(run_id: str) -> dict:
    with _LOCK:
        record = _RUNS.get(run_id)
        event = _CANCEL.get(run_id)
        processes = list(_PROCESSES.get(run_id, []))
    if record is None or event is None:
        return {"ok": False, "error": "run not found"}
    event.set()
    for proc in processes:
        _terminate(proc)
    return {"ok": True, "status": record["status"]}


def wait_for(run_id: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = get(run_id)
        if record and record["status"] not in {"queued", "running"}:
            return record
        time.sleep(0.05)
    raise TimeoutError(run_id)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _copy(record: dict) -> dict:
    import copy
    return copy.deepcopy(record)


def _persist(record: dict) -> None:
    folder = store.runs_dir(record["studyRoot"])
    store.write_json(folder / f"{record['runId']}.json", record)


def _update(run_id: str, **fields) -> dict:
    with _LOCK:
        record = _RUNS[run_id]
        record.update(fields)
        record["summary"] = _summary(record["programs"])
        snapshot = _copy(record)
    _persist(snapshot)
    return snapshot


def _set_row(run_id: str, name: str, **fields) -> None:
    with _LOCK:
        record = _RUNS[run_id]
        for row in record["programs"]:
            if row["name"] == name:
                row.update(fields)
        record["summary"] = _summary(record["programs"])
        snapshot = _copy(record)
    _persist(snapshot)


def _rows(run_id: str) -> List[dict]:
    with _LOCK:
        return [dict(r) for r in _RUNS[run_id]["programs"]]


def _execute(run_id: str) -> None:
    record = _update(run_id, status="running", startedAt=now_iso())
    options = record["options"]
    cancel_event = _CANCEL[run_id]
    try:
        if options["deleteOldLogs"]:
            for row in record["programs"]:
                for suffix in (".log", ".lst"):
                    try:
                        Path(row["path"]).with_suffix(suffix).unlink()
                    except OSError:
                        pass
        if options["executionMode"] == "waves":
            _run_waves(run_id, record, cancel_event)
        else:
            _run_sequential(run_id, record, cancel_event)
    finally:
        for row in _rows(run_id):
            if row["status"] in {"Not started", "Queued"}:
                _set_row(run_id, row["name"], status="Cancelled",
                         skipReason=row["skipReason"] or ("cancelled" if cancel_event.is_set() else ""))
        final = "cancelled" if cancel_event.is_set() else "finished"
        _update(run_id, status=final, finishedAt=now_iso())
        _prune(record["studyRoot"])
        with _LOCK:
            _PROCESSES.pop(run_id, None)


def _blocked_reason(row: dict, rows: Dict[str, dict], policy: str) -> str:
    """Why a program must be skipped, or ''."""
    if policy != "skip-dependents":
        return ""
    for producer in row["dependsOn"]:
        status = rows[producer]["status"]
        if status in {"Error", "Skipped", "Cancelled"}:
            origin = rows[producer]["skipReason"].split(": ", 1)[-1] if status == "Skipped" else producer
            return f"upstream failed: {origin}"
    return ""


def _run_sequential(run_id: str, record: dict, cancel_event: threading.Event) -> None:
    policy = record["options"]["failurePolicy"]
    stopped = False
    for name in [r["name"] for r in record["programs"]]:
        if cancel_event.is_set():
            return
        rows = {r["name"]: r for r in _rows(run_id)}
        if stopped:
            _set_row(run_id, name, status="Cancelled", skipReason="stopped after a failure")
            continue
        reason = _blocked_reason(rows[name], rows, policy)
        if reason:
            _set_row(run_id, name, status="Skipped", skipReason=reason)
            continue
        status = _run_one(run_id, rows[name], record, cancel_event)
        if status == "Error" and policy == "stop":
            stopped = True


def _run_waves(run_id: str, record: dict, cancel_event: threading.Event) -> None:
    policy = record["options"]["failurePolicy"]
    pending = [r["name"] for r in record["programs"]]
    running = {}
    stopped = False
    with ThreadPoolExecutor(max_workers=record["options"]["maxWorkers"]) as pool:
        while pending or running:
            if cancel_event.is_set():
                break
            rows = {r["name"]: r for r in _rows(run_id)}
            for name in list(pending):
                row = rows[name]
                if stopped:
                    _set_row(run_id, name, status="Cancelled", skipReason="stopped after a failure")
                    pending.remove(name)
                    continue
                reason = _blocked_reason(row, rows, policy)
                if reason:
                    _set_row(run_id, name, status="Skipped", skipReason=reason)
                    pending.remove(name)
                    rows = {r["name"]: r for r in _rows(run_id)}
                    continue
                done = all(rows[p]["status"] in (TERMINAL if policy == "continue" else {"Ran"})
                           for p in row["dependsOn"])
                if done and len(running) < record["options"]["maxWorkers"]:
                    _set_row(run_id, name, status="Queued")
                    running[pool.submit(_run_one, run_id, row, record, cancel_event)] = name
                    pending.remove(name)
            if not running:
                if pending and not cancel_event.is_set():
                    time.sleep(TICK)      # producers still settling
                    continue
                break
            finished, _ = wait(list(running), timeout=TICK, return_when=FIRST_COMPLETED)
            for future in finished:
                name = running.pop(future)
                if future.result() == "Error" and policy == "stop":
                    stopped = True
        for future in list(running):
            future.result()


def build_command(sas_cmd: List[str], program: Path, log: Path, lst: Path, sas_options: str) -> List[str]:
    """[sas, -sysin, prog, -log, log, -print, lst, *options]; on Windows a real
    SAS gets -nosplash and -icon appended when missing, as DoLoup does."""
    options = shlex.split(sas_options, posix=os.name != "nt") if sas_options else []
    if os.name == "nt":
        # shlex (posix=False) keeps the quotes of "C:\\Program Files\\...\\sas.exe".
        sas_cmd = [re.sub(r'^"(.*)"$', r"\1", c) for c in sas_cmd]
        options = [re.sub(r'^"(.*)"$', r"\1", o) for o in options]
    command = [*sas_cmd, "-sysin", str(program), "-log", str(log), "-print", str(lst), *options]
    exe = Path(sas_cmd[0]).name.lower() if sas_cmd else ""
    if exe.startswith("sas"):
        lowered = {o.lower() for o in options}
        extras = ["-nosplash", "-icon"] if os.name == "nt" else ["-noterminal"]
        command += [flag for flag in extras if flag not in lowered]
    return command


def _run_one(run_id: str, row: dict, record: dict, cancel_event: threading.Event) -> str:
    if cancel_event.is_set():
        _set_row(run_id, row["name"], status="Cancelled", skipReason="cancelled")
        return "Cancelled"
    program = Path(row["path"])
    log = program.with_suffix(".log")
    lst = program.with_suffix(".lst")
    command = build_command(record["sasCommand"], program, log, lst, record["options"]["sasOptions"])
    started_epoch = time.time()
    _set_row(run_id, row["name"], status="Running", startedAt=now_iso())
    console = tempfile.TemporaryFile()
    kwargs = {"cwd": str(program.parent), "stdout": console, "stderr": subprocess.STDOUT,
              "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000   # no window
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(command, **kwargs)
    except OSError as exc:
        _set_row(run_id, row["name"], status="Error", endedAt=now_iso(),
                 skipReason="", console=f"could not start SAS: {exc}")
        return "Error"
    with _LOCK:
        _PROCESSES.setdefault(run_id, []).append(proc)
    timeout = record["options"]["timeoutMinutes"] * 60
    timed_out = False
    while proc.poll() is None:
        if cancel_event.is_set():
            _terminate(proc)
            break
        if timeout and time.time() - started_epoch > timeout:
            timed_out = True
            _terminate(proc)
            break
        time.sleep(TICK)
    exit_code = proc.wait()
    console.seek(0)
    output = console.read()[-4000:].decode("utf-8", errors="replace")
    console.close()

    log_updated = log.is_file() and log.stat().st_mtime >= started_epoch - 1
    summary = saslog.summarize(str(log)) if log_updated else {}
    issues = {"errors": summary.get("actionable", {}).get("errors", 0),
              "warnings": summary.get("actionable", {}).get("warnings", 0),
              "notable": summary.get("counts", {}).get("notable", 0),
              "notes": summary.get("counts", {}).get("notes", 0)}
    outputs = list(summary.get("outputs", []))
    if lst.is_file() and lst.stat().st_mtime >= started_epoch - 1:
        outputs.append({"kind": "lst", "path": str(lst), "exists": True})
    if cancel_event.is_set():
        status, reason = "Cancelled", "cancelled"
    elif timed_out:
        status, reason = "Error", "timeout"
    elif exit_code is not None and 0 <= exit_code <= 1 and log_updated:
        status, reason = "Ran", ""
    else:
        status, reason = "Error", "" if log_updated else "log was not written"
    if status == "Ran" and issues["errors"]:     # a clean exit code does not make a log with errors a success
        status, reason = "Error", "errors in the log"
    _set_row(run_id, row["name"], status=status, exitCode=exit_code, endedAt=now_iso(),
             runtime=summary.get("realTime", ""), issues=issues, logUpdated=log_updated,
             outputs=outputs, skipReason=reason, console=output)
    return status


def _terminate(proc: subprocess.Popen) -> None:
    """Terminate the process tree, kill after the grace period."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.wait(timeout=KILL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
        proc.wait()


def _prune(root: str) -> None:
    folder = store.runs_dir(root)
    files = sorted(folder.glob("r-*.json"), reverse=True) if folder.is_dir() else []
    for old in files[KEEP_RUNS:]:
        try:
            old.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Script export (DoLoup batchsubmit.bat parity)
# ---------------------------------------------------------------------------

def export_script(root: str, programs: List[sasdeps.ProgramDeps], order: List[str], target_os: str,
                  sas_cmd: List[str], sas_options: str = "") -> str:
    by_name = {p.name: p for p in programs}
    lines = []
    if target_os == "windows":
        lines += ["@echo off", f"rem Batch Studio run script for {root}",
                  f"rem Generated {now_iso()} - programs run in dependency order", ""]
        for name in order:
            prog = Path(by_name[name].path)
            command = build_command(sas_cmd, prog, prog.with_suffix(".log"), prog.with_suffix(".lst"), sas_options)
            lines.append(f'cd /d "{prog.parent}"')
            lines.append(subprocess.list2cmdline(command).replace("%", "%%"))
            lines.append(f'if errorlevel 2 echo {name} failed with exit code %errorlevel%')
    else:
        lines += ["#!/bin/sh", "set -u", f"# Batch Studio run script for {root}",
                  f"# Generated {now_iso()} - programs run in dependency order", ""]
        for name in order:
            prog = Path(by_name[name].path)
            command = build_command(sas_cmd, prog, prog.with_suffix(".log"), prog.with_suffix(".lst"), sas_options)
            lines.append(f"cd {shlex.quote(str(prog.parent))} && "
                         + " ".join(shlex.quote(c) for c in command)
                         + f" || echo '{name} failed with exit code '$?")
    return "\n".join(lines) + "\n"
