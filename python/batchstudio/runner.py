# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - run records, worker launch, cancel, script export.

R: R/runner.R (adapted from DoLoup). Validation (build_record) runs in the app process
and answers 400/409 at once; execution happens in a detached worker process
(batchstudio/worker.py, `python bs_cli.py run-worker <runfile>`), which is the only
writer of the run record while it runs.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from . import config, jsonio, procs, runfiles, sasdeps, store, util
from .errors import RunConflict, RunRequestError

TERMINAL = runfiles.TERMINAL
POLICIES = ("skip-dependents", "stop", "continue")
MODES = ("sequential", "waves")
KEEP_RUNS = 200
KILL_GRACE_SECONDS = 5
TICK = 0.2
CANCEL_BACKSTOP_SECONDS = 6

run_summary = runfiles.run_summary


def _py_list_repr(values) -> str:
    return "[" + ", ".join(f"'{v}'" for v in values) + "]"


# ---------------------------------------------------------------------------
# Building a run
# ---------------------------------------------------------------------------

def normalize_options(options: Any, settings: dict, ctx=None) -> dict:
    options = options if isinstance(options, dict) else {}
    mode = options.get("executionMode") or "sequential"
    policy = options.get("failurePolicy") or "skip-dependents"
    if not isinstance(mode, str) or mode not in MODES:
        raise RunRequestError("executionMode must be one of " + _py_list_repr(sorted(MODES)))
    if not isinstance(policy, str) or policy not in POLICIES:
        raise RunRequestError("failurePolicy must be one of " + _py_list_repr(sorted(POLICIES)))
    sas_opt = options.get("sasOptions")
    timeout = options.get("timeoutMinutes")
    if not timeout:
        try:
            timeout = store.timeout_number(settings.get("timeoutMinutes", 0))
        except ValueError:
            config.log("Ignoring invalid stored timeoutMinutes; using 0 minutes.", ctx=ctx)
            timeout = 0
    return {
        "executionMode": mode,
        "maxWorkers": max(1, min(16, util.py_int(options.get("maxWorkers") or settings.get("maxWorkers") or 2))),
        "failurePolicy": policy,
        "productionOnly": bool(options.get("productionOnly")),
        "deleteOldLogs": bool(options.get("deleteOldLogs")),
        "sasOptions": util.py_str(sas_opt if sas_opt is not None else (settings.get("sasOptions") or "")),
        "timeoutMinutes": util.py_float(timeout),
    }


def new_run_id() -> str:
    return "r-" + time.strftime("%Y%m%d-%H%M%S") + "-" + util.hex_token(4)


def _executable_command(executable: Any) -> List[str]:
    if isinstance(executable, str) and os.path.exists(executable):
        return [executable]
    return util.split_command(executable)


def build_record(req: dict, settings: Optional[dict] = None, programs: Optional[List[dict]] = None,
                 app_dir: str = config.APP_DIR, ctx=None) -> dict:
    """Validate a RunRequest and turn it into a 'queued' run record."""
    settings = store.load_settings() if settings is None else settings
    root = util.expanduser(util.py_str(req.get("root") or ""))
    if not root or not os.path.isdir(root):
        raise RunRequestError(f"study folder not found: {root}")
    names = [util.py_str(x) for x in (req.get("programs") or [])]
    if not names:
        raise RunRequestError("At least one program must be selected.")
    options = normalize_options(req.get("options"), settings, ctx=ctx)
    language = store.study_language(root)
    if programs is None:
        programs = sasdeps.scan_study(root, setup_names=settings.get("setupNames") or sasdeps.DEFAULT_SETUP_NAMES,
                                      language=language)
    by_name: Dict[str, dict] = {}
    for p in programs:
        by_name.setdefault(p["name"], p)
    missing = [n for n in names if n not in by_name]
    if missing:
        raise RunRequestError("unknown programs: " + ", ".join(missing))

    excluded = []
    if options["productionOnly"]:
        status = store.load_study_map(root, "status.json")
        kept = []
        for name in names:
            key = re.sub(r"^.*/", "", name).lower()
            value = status.get(key, "Development")
            if value.lower() == "production":
                kept.append(name)
            else:
                excluded.append({"name": name, "status": value,
                                 "reason": "Production Run only executes Production programs"})
        if not kept:
            raise RunRequestError("No selected programs have Production status. Production Run was not started.")
        names = kept
    plan = sasdeps.plan_run(programs, selected=names, overrides=store.load_study_map(root, "classes.json"))
    position: Dict[str, int] = {}
    for i, name in enumerate(names):
        position[name] = i
    depends: Dict[str, List[str]] = {}
    overrides = []
    for e in plan["edges"]:
        if position[e["producer"]] < position[e["consumer"]]:
            depends.setdefault(e["consumer"], []).append(e["producer"])
        elif not sasdeps.same_cycle(plan["cycles"], e["producer"], e["consumer"]):
            overrides.append({"consumer": e["consumer"], "producer": e["producer"]})
    if overrides and not req.get("confirmViolations"):
        raise RunRequestError("order violations")

    rows = []
    for name in names:
        prog = by_name[name]
        try:
            program_mt = util.strftime_local(os.stat(prog["path"]).st_mtime)
        except OSError:
            program_mt = ""
        dep = sorted(depends.get(name, []), key=lambda d: position[d])
        rows.append({"name": name, "path": prog["path"], "folder": util.path_parent(prog["path"]),
                     "programModifiedAt": program_mt, "class": plan["classes"][name], "group": plan["groups"][name],
                     "wave": plan["wave_of"][name], "dependsOn": dep, "status": "Not started", "exitCode": None,
                     "startedAt": "", "endedAt": "", "runtime": "",
                     "issues": {"errors": 0, "warnings": 0, "notable": 0, "notes": 0},
                     "logPath": util.with_suffix(prog["path"], ".log"), "logUpdated": False, "outputs": [],
                     "skipReason": "", "console": ""})
    sas = req.get("sasCommand")
    record = {
        "runId": new_run_id(), "studyRoot": root, "createdAt": util.now_iso(),
        "source": req.get("source") or "manual", "user": req.get("user") or {},
        "options": options, "orderMode": req.get("orderMode") or "dependency",
        "orderOverrides": overrides, "excludedPrograms": excluded,
        "sasCommand": util.split_command(sas if sas else settings.get("sasExecutable")),
        "programs": rows, "status": "queued", "startedAt": "", "finishedAt": "",
        "summary": run_summary(rows),
    }
    if language != "sas":
        record["language"] = language
        record["traceDir"] = os.path.join(app_dir, "trace")
        chosen = settings.get(f"{language}Trace")
        record["trace"] = True if chosen is None else chosen is True
        executable = settings.get(f"{language}Executable") or ("Rscript" if language == "r" else "python3")
        record["command"] = _executable_command(executable)
        key = f"{language}Options"
        req_options = req.get("options") if isinstance(req.get("options"), dict) else {}
        record["options"]["commandOptions"] = util.py_str(req_options.get(key) or settings.get(key) or "")
    return record


# ---------------------------------------------------------------------------
# Records on disk
# ---------------------------------------------------------------------------

def run_get(run_id: str) -> Optional[dict]:
    if not runfiles.valid_run_id(run_id):
        return None
    base = os.path.join(store.data_dir(), "runs")
    if not os.path.isdir(base):
        return None
    for folder in sorted(os.path.join(base, d) for d in os.listdir(base)):
        path = os.path.join(folder, f"{run_id}.json")
        if os.path.isfile(path):
            return store.read_json(path, None)
    return None


def run_files(root: str) -> List[str]:
    folder = store.runs_dir(root)
    if not os.path.isdir(folder):
        return []
    files = [f for f in os.listdir(folder) if re.match(r"^r-.*\.json$", f)]
    return [os.path.join(folder, f) for f in sorted(files, reverse=True)]


RUN_LIST_KEYS = ("runId", "createdAt", "startedAt", "finishedAt", "status", "source", "user", "summary",
                 "options", "orderMode")


def run_list(root: str, limit: int = 50, program: str = "", user: str = "") -> List[dict]:
    rows = []
    for path in run_files(root):
        record = run_get(re.sub(r"\.json$", "", os.path.basename(path))) or {}
        if not isinstance(record, dict):
            record = {}
        if user and (record.get("user") or {}).get("id") != user:
            continue
        if program and not any(p.get("name") == program for p in (record.get("programs") or [])):
            continue
        rows.append({k: record.get(k) for k in RUN_LIST_KEYS})
        if len(rows) >= limit:
            break
    return rows


def change_states(root: str, programs: List[dict]) -> Dict[str, str]:
    """"new" / "modified" / "" per program against its last executed run."""
    from .scheduler import dt_parse
    names = [p["name"] for p in programs]
    states = {n: "" for n in names}
    files = run_files(root)[:KEEP_RUNS]
    if not files or not programs:
        return states
    for n in names:
        states[n] = "new"
    current: Dict[str, Optional[int]] = {}
    for p in programs:
        try:
            current[p["name"]] = int(os.stat(p["path"]).st_mtime // 1)
        except OSError:
            current[p["name"]] = None
    seen = {n: False for n in names}
    for path in files:
        record = run_get(re.sub(r"\.json$", "", os.path.basename(path))) or {}
        for row in (record.get("programs") or []) if isinstance(record, dict) else []:
            name = row.get("name")
            if name is None or name not in seen or seen[name] or row.get("status") not in ("Ran", "Error"):
                continue
            seen[name] = True
            states[name] = ""
            stamp = row.get("programModifiedAt") or row.get("startedAt")
            try:
                baseline = dt_parse(stamp).timestamp()
            except (ValueError, TypeError):
                continue
            if current.get(name) is None:
                continue
            baseline = int(baseline // 1)
            if row.get("programModifiedAt"):
                modified = current[name] != baseline
            else:
                modified = current[name] > baseline
            if modified:
                states[name] = "modified"
        if all(seen.values()):
            break
    return states


def prune_runs(root: str) -> None:
    files = run_files(root)
    for old in files[KEEP_RUNS:]:
        for path in (old, re.sub(r"\.json$", ".worker.log", old), re.sub(r"\.json$", ".progress.log", old)):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Starting and cancelling (app process)
# ---------------------------------------------------------------------------

def worker_command(ctx, runfile: str) -> List[str]:
    cfg = ctx.cfg
    return [cfg["python"], os.path.join(cfg["app_dir"], "bs_cli.py"), "--data-dir", store.data_dir(),
            "run-worker", runfile]


def launch_record(ctx, record: dict) -> str:
    """Take the lock, write the queued record, launch the worker. Returns the run id."""
    root = record["studyRoot"]
    got = runfiles.lock_acquire(root, record["runId"])
    if not got["ok"]:
        raise RunConflict(got["active"])
    runfile = runfiles.run_file(root, record["runId"])
    store.write_json(runfile, record)
    log_file = os.path.join(store.runs_dir(root), f"{record['runId']}.worker.log")
    app_log = ctx.cfg.get("log_file") or ""
    if app_log:
        app_log = os.path.abspath(util.expanduser(app_log))
    worker_env = util.child_env({"BATCH_STUDIO_LOG_FILE": app_log}, log=config.log)
    try:
        proc = procs.spawn_detached(worker_command(ctx, runfile), log_file, env=worker_env)
    except OSError as exc:
        runfiles.run_mark_dead(root, record["runId"], reason=f"could not start the run worker: {exc}")
        runfiles.lock_release(root, record["runId"])
        raise
    runfiles.lock_update(root, record["runId"], proc.pid)
    for run_id, worker in list(ctx.workers.items()):     # reap finished workers
        if worker.poll() is not None:
            del ctx.workers[run_id]
    ctx.workers[record["runId"]] = proc
    command = record.get("command") or record.get("sasCommand") or []
    label = " sas=" if not record.get("language") else f" {record['language']}="
    config.log(f"[run {record['runId']}] started: study={root} programs={len(record['programs'])}"
               f" mode={record['options']['executionMode']} policy={record['options']['failurePolicy']}"
               f"{label}{' '.join(util.shlex_quote(c) for c in command)} worker log={log_file}", ctx=ctx)
    return record["runId"]


def start_run(ctx, body: dict, source: str = "manual", user: Optional[dict] = None) -> str:
    from . import study
    root = util.norm_root(body.get("root") or "")
    state = study.study(ctx, root)
    req = dict(body)
    req["root"] = root
    req["source"] = body.get("source") or source
    if req.get("user") is None:
        req["user"] = user if user is not None else study.whoami(ctx, None)
    record = build_record(req, settings=store.load_settings(), programs=state["programs"],
                          app_dir=ctx.cfg["app_dir"], ctx=ctx)
    return launch_record(ctx, record)


def run_cancel(ctx, run_id: str) -> dict:
    """Write <runId>.cancel; after 6 s kill a worker that is still alive."""
    record = run_get(run_id)
    if record is None:
        return {"ok": False, "error": "run not found"}
    status = record.get("status") or ""
    if status in ("queued", "running"):
        root = record["studyRoot"]
        runfiles.cancel_request(root, run_id)
        if ctx.cfg.get("cancel_backstop", True):
            timer = threading.Timer(CANCEL_BACKSTOP_SECONDS, cancel_backstop, args=(ctx, root, run_id))
            timer.daemon = True
            timer.start()
    return {"ok": True, "status": status}


def cancel_backstop(ctx, root: str, run_id: str) -> None:
    record = store.read_json(runfiles.run_file(root, run_id), None)
    if not isinstance(record, dict) or (record.get("status") or "") not in ("queued", "running"):
        return
    lock = runfiles.lock_read(root)
    if (lock is not None and lock.get("runId") == run_id and util.same_host(lock.get("host") or "", util.host())
            and procs.pid_alive(lock.get("pid"))):
        procs.kill_tree(lock.get("pid"))
    for row in record.get("programs") or []:
        if row.get("status") not in TERMINAL:
            row["status"] = "Cancelled"
            row["skipReason"] = "cancelled"
    record["status"] = "cancelled"
    record["finishedAt"] = util.now_iso()
    record["summary"] = run_summary(record["programs"])
    store.write_json(runfiles.run_file(root, run_id), record)
    runfiles.lock_release(root, run_id)
    try:
        os.remove(runfiles.cancel_path(root, run_id))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Commands and script export (DoLoup batchsubmit.bat parity)
# ---------------------------------------------------------------------------

def build_command(sas_cmd: List[str], program: str, log: str, lst: str, sas_options: str = "",
                  language: str = "sas") -> List[str]:
    """[sas, -sysin, prog, -log, log, -print, lst, *options]; a real SAS gets
    -nosplash -icon on Windows and -noterminal elsewhere, when missing."""
    options = util.unquote_args(util.shlex_split(sas_options) if sas_options else [])
    sas_cmd = util.unquote_args(sas_cmd)
    if language in ("r", "python"):
        return sas_cmd + options + [program]
    command = sas_cmd + ["-sysin", program, "-log", log, "-print", lst] + options
    exe = util.path_name(sas_cmd[0]).lower() if sas_cmd else ""
    if exe.startswith("sas"):
        lowered = [o.lower() for o in options]
        extras = ["-nosplash", "-icon"] if util.IS_WINDOWS else ["-noterminal"]
        command += [x for x in extras if x not in lowered]
    return command


def dataset_trace_env(language: str, enabled: bool, trace_dir: str, flags: List[str] = ()) -> Dict[str, str]:
    """Interpreter settings stay plain commands; tracing is a child-only environment."""
    if not enabled or language not in ("r", "python"):
        return {}
    if language == "r":
        disabled = [f for f in flags if f in ("--vanilla", "--no-init-file")]
    else:
        disabled = [f for f in flags if re.match(r"^-[A-Za-z]*[IES][A-Za-z]*$", f)]
    if disabled:
        config.log(f"dataset trace off: option {disabled[0]}")
        return {}
    file = os.path.join(trace_dir, "batchstudio-trace.R" if language == "r" else "sitecustomize.py")
    if not os.path.isfile(file):
        return {}
    if language == "python":
        previous = os.environ.get("PYTHONPATH", "")
        return {"PYTHONPATH": trace_dir + (os.pathsep + previous if previous else "")}
    return {"R_PROFILE_USER": file, "BATCH_STUDIO_USER_R_PROFILE": os.environ.get("R_PROFILE_USER", "")}


def export_script(root: str, programs: List[dict], order: List[str], target_os: str, sas_cmd: Any,
                  sas_options: str = "", language: str = "sas", trace: Optional[bool] = None,
                  trace_dir: Optional[str] = None) -> str:
    trace_dir = trace_dir or os.path.join(config.APP_DIR, "trace")
    by_name: Dict[str, dict] = {}
    for p in programs:
        by_name.setdefault(p["name"], p)
    order = [str(x) for x in order]
    total = len(order)
    progress = store.study_file(root, "progress.log")
    progress_dir = os.path.dirname(progress)
    threshold = 2 if language == "sas" else 1
    if trace is None:
        chosen = False if language == "sas" else store.load_settings().get(f"{language}Trace")
        trace = chosen is None or chosen is True
    flags = util.split_command(sas_cmd)[1:] + util.split_command(sas_options)
    sas_cmd = [str(x) for x in sas_cmd] if isinstance(sas_cmd, (list, tuple)) else [str(sas_cmd)]
    trace_env = dataset_trace_env(language, trace, trace_dir, flags)
    lines: List[str] = []
    if target_os == "windows":
        def literal(text: str) -> str:
            return text.replace("%", "%%")

        def event(kind: str, name: str = "", status: str = "", exit_: str = "") -> List[str]:
            return ["call :bs_timestamp",
                    f'>>"%bs_progress%" echo %bs_ts%^|{kind}^|%bs_finished%^|{total}^|'
                    f'{literal(quote(name, safe=""))}^|{status}^|{exit_}^|^|']

        lines += ["@echo off", f"rem Batch Studio run script for {root}",
                  f"rem Generated {util.now_iso()} - programs run in dependency order"]
        lines += [f"REM PROGRAM: {literal(n)}" for n in order]
        lines += ["", f'if not exist "{literal(progress_dir)}" mkdir "{literal(progress_dir)}"',
                  f'set "bs_progress={literal(progress)}"', 'set "bs_finished=0"'] + event("run-start")
        if trace_env and language == "python":
            lines.append('set "bs_original_pythonpath=%PYTHONPATH%"')
        if trace_env and language == "r":
            lines.append('set "BATCH_STUDIO_USER_R_PROFILE=%R_PROFILE_USER%"')
        for name in order:
            prog = by_name[name]["path"]
            log = util.with_suffix(prog, ".log")
            command = build_command(sas_cmd, prog, log, util.with_suffix(prog, ".lst"), sas_options, language)
            inject: List[str] = []
            if trace_env:
                inject = ([f'set "PYTHONPATH={literal(trace_dir)};%bs_original_pythonpath%"'] if language == "python"
                          else [f'set "R_PROFILE_USER={literal(trace_env["R_PROFILE_USER"])}"'])
            run_line = literal(util.list2cmdline(command))
            if language != "sas":
                run_line += " > " + literal(util.list2cmdline([log])) + " 2>&1"
            lines += event("start", name, "Running") + inject + [
                f'cd /d "{literal(util.path_parent(prog))}"', run_line,
                'set "bs_exit=%errorlevel%"', "set /a bs_finished+=1 >nul", 'set "bs_status=Ran"',
                f'if %bs_exit% geq {threshold} set "bs_status=Error"',
                'if %bs_exit% lss 0 set "bs_status=Error"',
                'if "%bs_status%"=="Error" echo Program failed with exit code %bs_exit%',
            ] + event("end", name, "%bs_status%", "%bs_exit%")
        lines += event("run-end", status="finished") + [
            "goto :eof", "", ":bs_timestamp",
            'for /f "delims=" %%T in (\'powershell -NoProfile -Command "[DateTime]::UtcNow.ToString(\\"o\\")"\') '
            'do set "bs_ts=%%T"',
            "exit /b 0"]
    else:
        q = util.shlex_quote

        def event(kind: str, name: str = "", status: str = "''", exit_: str = "''") -> str:
            return (f"printf '%s|{kind}|%s|{total}|%s|%s|%s||\\n' "
                    f'"$(TZ=UTC date +%Y-%m-%dT%H:%M:%SZ)" "$bs_finished" '
                    f'{q(quote(name, safe=""))} {status} {exit_} >> "$bs_progress"')

        lines += ["#!/bin/sh", "set -u", f"# Batch Studio run script for {root}",
                  f"# Generated {util.now_iso()} - programs run in dependency order"]
        lines += [f"# PROGRAM: {n}" for n in order]
        lines += ["", f"mkdir -p {q(progress_dir)}", f"bs_progress={q(progress)}", "bs_finished=0", event("run-start")]
        for name in order:
            prog = by_name[name]["path"]
            log = util.with_suffix(prog, ".log")
            command = build_command(sas_cmd, prog, log, util.with_suffix(prog, ".lst"), sas_options, language)
            inject = ""
            if trace_env:
                inject = (f'PYTHONPATH={q(trace_dir)}"${{PYTHONPATH:+:$PYTHONPATH}}" ' if language == "python"
                          else f'BATCH_STUDIO_USER_R_PROFILE="${{R_PROFILE_USER-}}" R_PROFILE_USER={q(trace_env["R_PROFILE_USER"])} ')
            run_line = f"cd {q(util.path_parent(prog))} && {inject}" + " ".join(q(c) for c in command)
            if language != "sas":
                run_line += f" > {q(log)} 2>&1"
            lines += [event("start", name, "Running"), run_line, "bs_exit=$?",
                      "bs_finished=$((bs_finished + 1))", "bs_status=Ran",
                      f'if [ "$bs_exit" -ge {threshold} ] || [ "$bs_exit" -lt 0 ]; then',
                      "  bs_status=Error", '  echo "Program failed with exit code $bs_exit"', "fi",
                      event("end", name, '"$bs_status"', '"$bs_exit"')]
        lines.append(event("run-end", status="finished"))
    return "\n".join(lines) + "\n"


_PROGRAM_MARKER = re.compile(r"^\s*(?:REM|#)\s+PROGRAM:\s*(.+?)\s*$", re.I)
_REM = re.compile(r"^\s*REM\s", re.I)


def parse_run_script(text: str) -> List[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    programs = []
    for line in lines:
        m = _PROGRAM_MARKER.match(line)
        if not m:
            continue
        name = m.group(1)
        if _REM.match(line):
            name = name.replace("%%", "%")
        programs.append(name)
    return programs
