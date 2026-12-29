# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - study state and the payload builders.

R: R/api_native.R (the module helpers of the original batch_studio.py:
norm_root, allow_root, path_allowed, scan, study, make_plan, program_view,
plan_payload, program_io, start_run, scheduled_start, whoami, browse).
"""

from __future__ import annotations

import math
import os
import time
from typing import Any, Callable, Dict, List, Optional

from . import classify, config, jsonio, runner, saslog, sasdeps, scheduler, store, util
from .errors import HttpError, NotFound, RunRequestError

# ---------------------------------------------------------------------------
# Roots
# ---------------------------------------------------------------------------

norm_root = util.norm_root


def allow_root(ctx, root: str) -> str:
    root = norm_root(root)
    key = os.path.normcase(root)
    if key not in ctx.allowed_roots:
        ctx.allowed_roots.append(key)
    return root


def path_allowed(ctx, path: Any) -> bool:
    target = os.path.normcase(os.path.realpath(os.path.abspath(util.py_str(path or ""))))
    return any(util.within(target, os.path.normcase(os.path.realpath(r))) for r in ctx.allowed_roots)


def server_roots_active(ctx) -> bool:
    return bool(ctx.cfg.get("server_roots"))


def in_server_roots(ctx, path: str) -> bool:
    if not server_roots_active(ctx):
        return True
    target = os.path.normcase(os.path.realpath(norm_root(path)))
    return any(util.within(target, os.path.normcase(os.path.realpath(r))) for r in ctx.cfg["server_roots"])


def require_server_root(ctx, path: str) -> bool:
    if not in_server_roots(ctx, path):
        raise HttpError(403, "path outside the server roots. Allowed: " + ", ".join(ctx.cfg["server_roots"]))
    return True


# ---------------------------------------------------------------------------
# Scans and plans
# ---------------------------------------------------------------------------

def settings() -> dict:
    return store.load_settings()


def scan(ctx, root: str, use_logs: bool = True, name: Any = "", progress: Optional[Callable] = None,
         listing: Optional[List[dict]] = None, log_progress: Optional[Callable] = None) -> dict:
    root = allow_root(ctx, root)
    if not os.path.isdir(root):
        raise NotFound(f"study folder not found: {root}")
    setup = settings().get("setupNames") or list(sasdeps.DEFAULT_SETUP_NAMES)
    language = store.study_language(root)
    programs = sasdeps.scan_study(root, use_logs=use_logs, setup_names=setup, language=language,
                                  progress=progress, listing=listing, log_progress=log_progress)
    state = {"programs": programs, "scannedAt": util.now_iso(), "language": language}
    ctx.studies[root] = state
    store.remember_study(root, name)
    return state


def study(ctx, root: str) -> dict:
    root = norm_root(root)
    state = ctx.studies.get(root)
    if state is not None and state["language"] == store.study_language(root):
        return state
    return scan(ctx, root)


def default_domain_order_file(ctx) -> str:
    return os.path.join(ctx.cfg["app_dir"], "config", "domain_order.json")


def domain_order(ctx, root: Optional[str]) -> dict:
    return classify.load_domain_order(root or None, default_domain_order_file(ctx))


def make_plan(ctx, root: str, programs: List[dict], selected=None, mode: str = "dependency", manual=None) -> dict:
    cmap = settings().get("classMap")
    return sasdeps.plan_run(programs, selected=selected, mode=mode, manual_order=manual,
                            domain_order=domain_order(ctx, root),
                            overrides=store.load_study_map(root, "classes.json"),
                            class_map=cmap if cmap else None)


def evidence_rows(bucket: Dict[str, dict]) -> List[dict]:
    rows = sorted(bucket.values(), key=lambda ev: ev["label"])
    return [{"label": ev["label"], "key": ev["key"], "source": sasdeps.ev_source(ev), "line": ev["line"]} for ev in rows]


def program_view(ctx, root: str, prog: dict, plan: dict, order_cfg: dict, language: Optional[str] = None,
                 log_size=None, log_mtime=None, program_mtime=None, change: str = "") -> dict:
    language = language or store.study_language(root)
    log_info: Dict[str, Any] = {"path": prog["log_path"], "state": prog["log_state"], "modifiedAt": ""}
    if prog["log_path"]:
        mt = log_mtime
        if mt is None:
            try:
                mt = os.stat(prog["log_path"]).st_mtime
            except OSError:
                mt = None
        if mt is not None:
            log_info["modifiedAt"] = util.strftime_local(mt)
        if language == "sas":
            summary = saslog.summarize(prog["log_path"], log_size, log_mtime)
        else:
            summary = saslog.code_summary(prog["log_path"], language, log_size, log_mtime)
        if summary is not None:
            log_info["counts"] = {"errors": summary["actionable"]["errors"],
                                  "warnings": summary["actionable"]["warnings"],
                                  "notable": summary["counts"]["notable"]}
            log_info["realTime"] = summary["realTime"]
    mt = program_mtime
    if mt is None:
        try:
            mt = os.stat(prog["path"]).st_mtime
        except OSError:
            mt = None
    cls = plan["classes"].get(prog["name"]) or "other"
    short = prog["name"].rsplit("/", 1)[-1]
    return {
        "name": prog["name"], "path": prog["path"], "change": change,
        "modifiedAt": util.strftime_local(mt) if mt is not None else "",
        "folder": util.relpath(util.path_parent(prog["path"]), root).replace("\\", "/"),
        "class": cls, "classSource": plan["class_sources"].get(prog["name"]) or "default",
        "domainGroup": plan["groups"].get(prog["name"]) or "",
        "domainRank": classify.domain_rank(short, cls, order_cfg),
        "wave": plan["wave_of"].get(prog["name"]) or 0,
        "reads": evidence_rows(prog["reads"]), "writes": evidence_rows(prog["writes"]),
        "log": log_info, "warnings": list(prog["warnings"]), "outputs": prog["ods_outputs"],
    }


def scan_payload(ctx, root: str, use_logs: bool, name: Any = "", progress: Optional[Callable] = None) -> dict:
    root = allow_root(ctx, root)
    if not os.path.isdir(root):
        raise NotFound(f"study folder not found: {root}")
    started = time.monotonic()
    listing = sasdeps.list_study(root, store.study_language(root))
    listed = time.monotonic()
    box = {"path_count": 0, "logs_done": None, "logs_total": None}

    reading_progress = None
    log_progress = None
    if progress is not None:
        def reading_progress(done: int, total: int) -> None:
            box["path_count"] = total
            progress(done, 2 * total, box["logs_done"], box["logs_total"])

        def log_progress(done: int, total: int) -> None:
            first = box["logs_total"] is None
            box["logs_done"] = done
            box["logs_total"] = total
            if first:
                progress(0, 2 * len(listing), done, total)

    state = scan(ctx, root, use_logs, name, progress=reading_progress, listing=listing, log_progress=log_progress)
    parsed = time.monotonic()
    plan = make_plan(ctx, root, state["programs"])
    order_cfg = domain_order(ctx, root)
    planned = time.monotonic()
    warnings = sorted({w for p in state["programs"] for w in p["warnings"]})
    log_index = {}
    path_index = {}
    for i, row in enumerate(listing):
        if row["log"] is not None and row["log"] not in log_index:
            log_index[row["log"]] = i
        path_index.setdefault(row["path"], i)
    changes = runner.change_states(root, state["programs"])
    programs = []
    count = len(state["programs"])
    path_count = box["path_count"]
    for j, prog in enumerate(state["programs"]):
        li = log_index.get(prog["log_path"]) if prog["log_path"] else None
        pi = path_index.get(prog["path"])
        view = program_view(ctx, root, prog, plan, order_cfg, language=state["language"],
                            log_size=listing[li]["log_size"] if li is not None else None,
                            log_mtime=listing[li]["log_mtime"] if li is not None else None,
                            program_mtime=listing[pi]["mtime"] if pi is not None else None,
                            change=changes[prog["name"]])
        programs.append(view)
        if progress is not None:
            progress(path_count + math.ceil((j + 1) * path_count / count), 2 * path_count,
                     box["logs_total"], box["logs_total"])
    if not count and progress is not None:
        progress(2 * path_count, 2 * path_count, box["logs_total"], box["logs_total"])
    viewed = time.monotonic()
    logs = sum(1 for p in state["programs"] if p["log_path"])
    config.log("scan timing: list %.3fs, parse %.3fs (%d programs, %d logs), views %.3fs, plan %.3fs"
               % (listed - started, parsed - listed, count, logs, viewed - planned, planned - parsed), ctx=ctx)
    payload = {"root": root, "name": store.study_name(root), "scannedAt": state["scannedAt"],
               "programs": programs, "warnings": warnings[:200], "domainOrderSource": order_cfg["source"]}
    if state["language"] != "sas":
        payload["language"] = state["language"]
    return payload


def plan_payload(ctx, root: str, body: dict) -> dict:
    state = study(ctx, root)
    programs = state["programs"]
    selected = body.get("selected")
    if selected is not None:
        selected = [util.py_str(x) for x in selected]
    mode = body.get("orderMode") or "dependency"
    manual = body.get("manualOrder")
    if manual is not None:
        manual = [util.py_str(x) for x in manual]
    plan = make_plan(ctx, root, programs, selected=selected, mode=mode, manual=manual)
    payload = sasdeps.plan_as_list(plan)
    full = make_plan(ctx, root, programs) if selected else plan
    stale = sasdeps.stale_programs(full, programs)
    payload["stale"] = [s for s in stale if s in plan["order"]]
    payload["scannedAt"] = state["scannedAt"]
    return payload


def program_io(ctx, root: str, path: str) -> dict:
    state = study(ctx, root)
    key = os.path.normcase(path)
    prog = next((p for p in state["programs"] if os.path.normcase(p["path"]) == key), None)
    if not os.path.isfile(path):
        if os.path.isdir(path):
            raise ValueError(f"[Errno 21] Is a directory: '{path}'")
        raise NotFound(f"[Errno 2] No such file or directory: '{path}'")
    text = jsonio.read_text(path, universal_newlines=True)
    if prog is None:
        return {"path": path, "name": util.path_name(path), "text": text, "io": []}
    plan = make_plan(ctx, root, state["programs"])
    producers: Dict[str, List[str]] = {}
    readers: Dict[str, List[str]] = {}
    for p in state["programs"]:
        for k in p["writes"]:
            producers.setdefault(k, []).append(p["name"])
        for k in p["reads"]:
            readers.setdefault(k, []).append(p["name"])
    io = prog["io"]
    idx = sorted(range(len(io["line"])), key=lambda i: (io["line"][i], io["kind"][i]))
    entries = []
    for i in idx:
        entry: Dict[str, Any] = {"line": io["line"][i], "kind": io["kind"][i], "label": io["label"][i],
                                 "key": io["key"][i]}
        if io["kind"][i] == "write":
            r = readers.get(io["key"][i], [])
            entry["consumers"] = [n for n in plan["order"] if n in r and n != prog["name"]]
        else:
            p = producers.get(io["key"][i], [])
            entry["producers"] = [n for n in plan["order"] if n in p and n != prog["name"]]
        entries.append(entry)
    return {"path": path, "name": prog["name"], "text": text, "io": entries,
            "class": plan["classes"].get(prog["name"]), "wave": plan["wave_of"].get(prog["name"]),
            "logState": prog["log_state"], "logPath": prog["log_path"],
            "downstream": sasdeps.downstream(plan, prog["name"]),
            "upstream": sasdeps.upstream(plan, prog["name"])}


# ---------------------------------------------------------------------------
# Identity and browsing
# ---------------------------------------------------------------------------

def whoami(ctx, user: Optional[str] = None) -> dict:
    """The server-provided user wins (Connect or a trusted proxy header), else the OS account."""
    if user:
        return {"id": user, "name": user, "source": "session", "host": util.host()}
    name = util.os_user()
    return {"id": name, "name": name, "source": "os", "host": util.host()}


def browse(ctx, path: str) -> dict:
    if not path:
        path = ctx.cfg["server_roots"][0] if server_roots_active(ctx) else os.path.expanduser("~")
    path = norm_root(path)
    if not os.path.isdir(path):
        raise NotFound(path)
    require_server_root(ctx, path)
    try:
        entries = os.listdir(path)
    except OSError:
        entries = []
    dirs, extensions = [], set()
    for e in entries:
        full = os.path.join(path, e)
        if os.path.isdir(full):
            if not e.startswith("."):
                dirs.append(e)
        else:
            suffix = util.path_suffix(e).lower()
            if suffix in (".sas", ".r", ".py") and os.path.isfile(full):
                extensions.add(suffix)
    dirs.sort(key=str.lower)
    parent = util.path_parent(path)
    parent = "" if parent == path else parent
    if parent and server_roots_active(ctx):
        at_top = any(os.path.normcase(norm_root(r)) == os.path.normcase(path) for r in ctx.cfg["server_roots"])
        if at_top or not in_server_roots(ctx, parent):
            parent = ""
    return {"path": path, "parent": parent, "dirs": dirs[:500],
            "hasSas": ".sas" in extensions, "hasPrograms": bool(extensions)}


# ---------------------------------------------------------------------------
# Scheduled start, shared by the app and the CLI
# ---------------------------------------------------------------------------

def scheduled_body(ctx, rec: dict) -> dict:
    """The POST /api/runs body a schedule fires with (replanned at run time)."""
    root = norm_root(rec["studyRoot"])
    allow_root(ctx, root)
    state = scan(ctx, root)
    names = scheduler.resolve_selection(rec, state["programs"], lambda progs: make_plan(ctx, root, progs))
    if not names:
        raise RunRequestError("schedule selected no programs")
    return {"root": root, "programs": names, "orderMode": "dependency",
            "options": rec.get("options") or {}, "user": rec.get("user") or {}}


def scheduled_start(ctx, rec: dict) -> str:
    return runner.start_run(ctx, scheduled_body(ctx, rec), source=f"schedule:{rec['id']}")
