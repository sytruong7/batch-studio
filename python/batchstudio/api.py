# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - the /api dispatcher.

R: R/api_dispatch.R. dispatch() holds the routes and the error mapping:

    HttpError          its status   {ok: false, error, ...extra}
    RunConflict        409          {ok: false, error, activeRunId}
    ValueError         400
    NotFound           404          "not found: ..."
    PermissionError    403
    any other error    500          (handle_request)

A reply is {"status", "json": payload} or
{"status", "text", "contentType", "filename"}.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import traceback
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, unquote

from . import classify, config, jsonio, runfiles, runner, saslog, scheduler, store, study, util
from .errors import HttpError, NotFound, PermissionDenied, RunConflict, RunRequestError

TEXT_TYPE = "text/plain; charset=utf-8"


def reply_json(status: int, payload: Any) -> dict:
    return {"status": int(status), "json": payload}


def parse_query(qs: str) -> Dict[str, str]:
    """urllib.parse.parse_qs with the last value winning, blanks dropped."""
    return {k: v[-1] for k, v in parse_qs(qs or "").items()}


class Body:
    def __init__(self, text: Optional[str]):
        self.text = text or ""
        self._data = None
        self._parsed = False

    def __call__(self) -> dict:
        if not self.text.strip():
            return {}
        if not self._parsed:
            try:
                data = json.loads(self.text)
            except ValueError as exc:
                raise HttpError(400, f"Invalid JSON: {exc}") from None
            if not isinstance(data, dict):
                raise HttpError(400, "JSON body must be an object")
            self._data = data
            self._parsed = True
        return self._data


class Request:
    def __init__(self, method: str, path: str, query: Dict[str, str], body: Body, user: Optional[str] = None):
        self.method = method
        self.path = path
        self.query = query
        self.body = body
        self.user = user


# ---------------------------------------------------------------------------
# Access helpers
# ---------------------------------------------------------------------------

def require_path(ctx, path: str) -> str:
    if not path or not study.path_allowed(ctx, path):
        raise HttpError(403, "path outside study root")
    study.require_server_root(ctx, path)
    return os.path.abspath(path)


def require_file_type(path: str, extensions: tuple, kind: str) -> str:
    real = os.path.realpath(path)
    if any(os.path.splitext(candidate)[1].lower() not in extensions for candidate in (path, real)):
        raise HttpError(403, f"not a {kind} file")
    return real


def require_root(ctx, root: Any) -> str:
    if not root:
        raise HttpError(400, "root is required")
    root = util.norm_root(root)
    if os.path.normcase(root) not in ctx.allowed_roots:
        raise HttpError(403, "study root not scanned; POST /api/scan first")
    study.require_server_root(ctx, root)
    return root


def is_admin(ctx, user: Optional[str]) -> bool:
    admins = ctx.cfg.get("admins") or []
    if not admins:
        return True
    return study.whoami(ctx, user)["id"] in admins


def is_allowed_user(ctx, user: Optional[str]) -> bool:
    users = ctx.cfg.get("users") or []
    if not users:
        return True
    return study.whoami(ctx, user)["id"] in users


def sample_root(ctx) -> str:
    """The bundled sample study (<app>/sample): the first-run default when it may be opened."""
    path = os.path.join(ctx.cfg["app_dir"], "sample")
    if not os.path.isdir(path) or not study.in_server_roots(ctx, path):
        return ""
    return util.norm_root(path)


def version_payload(ctx) -> dict:
    rscript = config.detect_rscript()
    r_version = config.rscript_version(rscript)
    return {"name": config.APP_NAME, "version": config.VERSION, "displayVersion": config.DISPLAY_VERSION,
            "buildDate": config.BUILD_DATE, "python": platform.python_version(), "dataDir": store.data_dir(),
            "edition": config.EDITION, "engine": config.ENGINE, "r": r_version, "os": util.default_os(),
            "sampleRoot": sample_root(ctx)}


def run_script_export(ctx, root: str, b: dict, target_os: str) -> dict:
    """Shared command construction for downloaded and study-folder run scripts."""
    cfg = store.load_settings()
    opts = b.get("options") if isinstance(b.get("options"), dict) else {}
    sas_options = util.py_str(opts["sasOptions"]) if "sasOptions" in opts else (cfg.get("sasOptions") or "")
    language = store.study_language(root)
    command: Any = util.split_command(cfg.get("sasExecutable"))
    if language != "sas":
        executable = cfg.get(f"{language}Executable")
        command = executable if isinstance(executable, str) and os.path.exists(executable) else \
            util.split_command(executable)
        key = f"{language}Options"
        sas_options = util.py_str(opts.get(key) or cfg.get(key) or "")
    programs = study.study(ctx, root)["programs"]
    order = [util.py_str(x) for x in (b.get("order") or [])]
    return {"text": runner.export_script(root, programs, order, target_os, command, sas_options, language),
            "name": "batchsubmit.bat" if target_os == "windows" else "batchsubmit.sh",
            "os": target_os, "programs": order}


def run_command(ctx) -> dict:
    """What cron / Task Scheduler runs for the Python edition."""
    extra: List[str] = []
    if os.path.realpath(store.data_dir()) != os.path.realpath(store.default_data_dir()):
        extra = ["--data-dir", store.data_dir()]
    return {"exe": ctx.cfg["python"], "script": os.path.join(ctx.cfg["app_dir"], "bs_cli.py"), "extra": extra}


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def path_parts(path: str) -> List[str]:
    trimmed = re.sub(r"^/+|/+$", "", path)
    return [unquote(p) for p in trimmed.split("/")][1:]


# Routes that only read files and must stay responsive during a long scan.
LOCK_FREE = {("GET", "whoami"), ("GET", "version"), ("GET", "scan-progress"), ("GET", "release-notes")}


def dispatch(ctx, method: str, path: str, query: Optional[Dict[str, str]] = None, body_text: str = "",
             user: Optional[str] = None, progress: Optional[Callable] = None) -> dict:
    req = Request(method, path, dict(query or {}), Body(body_text), user)
    try:
        return route(ctx, req, progress)
    except HttpError as exc:
        return reply_json(exc.status, {"ok": False, "error": exc.message, **exc.extra})
    except RunConflict as exc:
        return reply_json(409, {"ok": False, "error": str(exc), "activeRunId": exc.active_id})
    except ValueError as exc:
        return reply_json(400, {"ok": False, "error": str(exc)})
    except NotFound as exc:
        return reply_json(404, {"ok": False, "error": f"not found: {exc}"})
    except FileNotFoundError as exc:
        return reply_json(404, {"ok": False, "error": f"not found: {exc}"})
    except (PermissionDenied, PermissionError) as exc:
        return reply_json(403, {"ok": False, "error": str(exc)})


def route(ctx, req: Request, progress: Optional[Callable] = None) -> dict:
    parts = path_parts(req.path)
    head = parts[0] if parts else ""
    method = req.method
    key = (method, head)
    q = req.query
    if not is_allowed_user(ctx, req.user):
        who = study.whoami(ctx, req.user)["id"]
        raise HttpError(403, f"{who} is not allowed to use Batch Studio on this server.", accessDenied=True,
                        title="Access denied",
                        message=f"{who} is not allowed to use Batch Studio on this server. Ask an administrator to add you.")

    # Transport-level routes ------------------------------------------------
    if key == ("GET", "whoami"):
        return reply_json(200, {**study.whoami(ctx, req.user), "isAdmin": is_admin(ctx, req.user)})
    if key == ("GET", "version"):
        return reply_json(200, version_payload(ctx))
    if key == ("GET", "scan-progress"):
        return reply_json(200, ctx.scan_progress.get(q.get("id") or "", {}).get("message") or {})
    if key == ("GET", "release-notes"):
        file = os.path.join(ctx.cfg["app_dir"], "CHANGELOG.md")
        if not os.path.isfile(file):
            return reply_json(404, {"error": "CHANGELOG.md not found"})
        return {"status": 200, "text": jsonio.read_text(file), "contentType": "text/markdown; charset=utf-8"}

    with ctx.lock:
        return _route_locked(ctx, req, parts, head, progress)


def _route_locked(ctx, req: Request, parts: List[str], head: str, progress: Optional[Callable]) -> dict:
    method = req.method
    key = (method, head)
    q = req.query
    body = req.body
    if key == ("GET", "program-info"):
        root = require_root(ctx, q.get("root"))
        programs = []
        for p in study.study(ctx, root)["programs"]:
            try:
                st = os.stat(p["path"])
                size, modified = int(st.st_size), util.strftime_local(st.st_mtime)
            except OSError:
                size, modified = None, ""
            programs.append({"name": p["name"], "path": p["path"], "size": size, "modifiedAt": modified})
        return reply_json(200, {"programs": programs})

    # Server-root and admin checks ------------------------------------------
    active = study.server_roots_active(ctx)
    if key == ("GET", "browse") and active:
        if not q.get("path"):
            q["path"] = ctx.cfg["server_roots"][0]
        if os.path.isdir(util.norm_root(q["path"])):
            study.require_server_root(ctx, q["path"])
    if key in (("GET", "program"), ("GET", "log")) and active and q.get("path"):
        study.require_server_root(ctx, q["path"])
    if key == ("POST", "scan"):
        b = body()
        requested = util.py_str(b.get("root") or "").strip()
        if not requested:
            raise HttpError(400, "root is required")
        scan_root = util.expanduser(requested)
        if not os.path.isabs(scan_root):
            raise HttpError(400, "Give the full path of the study folder")
        if active:
            study.require_server_root(ctx, scan_root)
    if head == "config" and len(parts) > 1 and parts[1] in ("settings", "language") and method == "POST" \
            and not is_admin(ctx, req.user):
        raise HttpError(403, "only an administrator can change Settings on this server")

    if head == "runs":
        return route_runs(ctx, req, parts)
    if head == "schedules" and len(parts) >= 3 and method == "POST" and parts[2] == "run-now":
        rec = scheduler.get(parts[1])
        if rec is None:
            raise HttpError(404, "schedule not found")
        return reply_json(201, {"runId": study.scheduled_start(ctx, rec)})

    if key == ("GET", "studies"):
        return reply_json(200, store.recent_studies())
    if key == ("DELETE", "studies"):
        if not q.get("root"):
            raise HttpError(400, "root is required")
        return reply_json(200, store.forget_study(q["root"]))
    if key == ("GET", "browse"):
        return reply_json(200, study.browse(ctx, q.get("path") or ""))
    if key == ("POST", "scan"):
        b = body()
        root = util.norm_root(scan_root)
        if "name" in b and not isinstance(b["name"], str):
            raise HttpError(400, "name must be text")
        use_logs = bool(b["useLogs"]) if "useLogs" in b else True
        return reply_json(200, study.scan_payload(ctx, root, use_logs, b.get("name"), progress=progress))
    if key == ("POST", "plan"):
        b = body()
        return reply_json(200, study.plan_payload(ctx, require_root(ctx, b.get("root")), b))
    if key == ("GET", "program"):
        target = require_path(ctx, q.get("path") or "")
        require_file_type(target, (".sas", ".r", ".py"), "program")
        root = ""
        for r in ctx.allowed_roots:
            if study.path_allowed(ctx, target) and os.path.normcase(target).startswith(r):
                root = r
                break
        return reply_json(200, study.program_io(ctx, util.norm_root(q.get("root") or root), target))
    if key == ("GET", "log"):
        target = require_path(ctx, q.get("path") or "")
        real = os.path.normcase(require_file_type(target, (".log",), "log"))
        roots = [r for r in ctx.allowed_roots if util.within(real, os.path.normcase(os.path.realpath(r)))]
        roots.sort(key=len, reverse=True)
        language = store.study_language(roots[0]) if roots else "sas"
        return reply_json(200, saslog.load(target, util.py_int(q.get("tail") or 0), language))
    if key == ("POST", "export") and len(parts) > 1 and parts[1] == "script":
        b = body()
        root = require_root(ctx, b.get("root"))
        script = run_script_export(ctx, root, b, b.get("os") or util.default_os())
        return {"status": 200, "text": script["text"], "contentType": TEXT_TYPE, "filename": script["name"]}
    if key == ("POST", "run-script"):
        b = body()
        root = require_root(ctx, b.get("root"))
        script = run_script_export(ctx, root, b, util.default_os())
        path = require_path(ctx, os.path.join(root, script["name"]))
        text = script["text"]
        if script["os"] == "windows":
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        jsonio.write_text(path, text)
        if script["os"] != "windows":
            os.chmod(path, 0o755)
        return reply_json(200, {"path": path, "name": script["name"], "os": script["os"],
                                "programs": script["programs"]})
    if key == ("GET", "run-script"):
        root = require_root(ctx, q.get("root"))
        target_os = util.default_os()
        name = "batchsubmit.bat" if target_os == "windows" else "batchsubmit.sh"
        path = require_path(ctx, os.path.join(root, name))
        if not os.path.isfile(path):
            return reply_json(200, {"found": False})
        programs = runner.parse_run_script(jsonio.read_text(path))
        known = {p["name"] for p in study.study(ctx, root)["programs"]}
        return reply_json(200, {"found": True, "path": path, "name": name, "os": target_os,
                                "modifiedAt": util.strftime_local(os.stat(path).st_mtime), "programs": programs,
                                "missing": [p for p in programs if p not in known]})
    if head == "schedules":
        return route_schedules(ctx, req, parts)
    if head == "config":
        return route_config(ctx, req, parts)
    raise HttpError(404, f"unknown endpoint {method} {req.path}")


def route_runs(ctx, req: Request, parts: List[str]) -> dict:
    method, q, n = req.method, req.query, len(parts)
    if method == "POST" and n == 1:
        b = req.body()
        require_root(ctx, b.get("root"))
        b["user"] = study.whoami(ctx, req.user)
        try:
            run_id = runner.start_run(ctx, b)
        except RunRequestError as exc:
            if str(exc) == "order violations":
                root = util.norm_root(b["root"])
                manual = [util.py_str(x) for x in (b.get("programs") or [])]
                from . import sasdeps
                plan = study.make_plan(ctx, root, study.study(ctx, root)["programs"], selected=manual,
                                       mode="manual", manual=manual)
                raise HttpError(400, "order violations",
                                violations=[{"consumer": c, "producer": p} for c, p in sasdeps.violations(plan)])
            raise
        return reply_json(201, {"runId": run_id})
    if method == "GET" and n == 1:
        root = require_root(ctx, q.get("root"))
        limit = util.py_int(q.get("limit") or 50)
        runs = runner.run_list(root, limit, q.get("program") or "", user=q.get("user") or "")
        return reply_json(200, {"runs": runs, "active": runfiles.active_run(root)})
    if method == "GET" and n == 3 and parts[2] == "progress":
        value = q.get("offset") or "0"
        if not re.match(r"^[0-9]+$", value):
            raise HttpError(400, "offset must be a non-negative integer")
        offset = int(value)
        if offset > 2 ** 53 - 1:
            raise HttpError(400, "offset is too large")
        result = runfiles.run_progress(parts[1], offset)
        if result is None:
            raise HttpError(404, "run not found")
        return reply_json(200, result)
    if method == "GET" and n == 2:
        record = runner.run_get(parts[1])
        if record is None:
            raise HttpError(404, "run not found")
        return reply_json(200, record)
    if method == "POST" and n == 3 and parts[2] == "cancel":
        result = runner.run_cancel(ctx, parts[1])
        if not result.get("ok"):
            raise HttpError(404, result.get("error") or "run not found")
        return reply_json(200, result)
    raise HttpError(404, "unknown runs endpoint")


def route_schedules(ctx, req: Request, parts: List[str]) -> dict:
    method, q, n = req.method, req.query, len(parts)
    if method == "GET" and n == 1:
        root = util.norm_root(q["root"]) if q.get("root") else None
        return reply_json(200, {"schedules": scheduler.list_schedules(root)})
    if method == "POST" and n == 1:
        b = req.body()
        require_root(ctx, b.get("studyRoot"))
        b["studyRoot"] = util.norm_root(b["studyRoot"])
        b["user"] = study.whoami(ctx, req.user)
        rec = scheduler.save(b)
        scheduler.poke(ctx)
        return reply_json(200, rec)
    if n >= 2:
        rec = scheduler.get(parts[1])
        if rec is None:
            raise HttpError(404, "schedule not found")
        rest = parts[2:]
        if method == "GET" and n == 2:
            return reply_json(200, rec)
        if method == "DELETE" and n == 2:
            scheduler.delete(parts[1])
            scheduler.poke(ctx)
            return reply_json(200, {"ok": True})
        if method == "POST" and rest == ["enable"]:
            b = req.body()
            updated = scheduler.set_enabled(parts[1], bool(b["enabled"] if "enabled" in b else True))
            scheduler.poke(ctx)
            return reply_json(200, updated)
        if method == "GET" and rest == ["os-command"]:
            target = q.get("os") or util.default_os()
            run_cmd = None if target == "connect" else run_command(ctx)
            return reply_json(200, scheduler.os_command(rec, target, run_cmd, ctx.cfg))
    raise HttpError(404, "unknown schedules endpoint")


def route_config(ctx, req: Request, parts: List[str]) -> dict:
    method, q = req.method, req.query
    what = parts[1] if len(parts) > 1 else ""
    if what == "settings":
        if method == "GET":
            settings = store.load_settings()
            settings["rInfo"] = config.r_info(settings["rExecutable"])
            settings["pyInfo"] = config.python_info()
            return reply_json(200, settings)
        if method == "POST":
            settings = store.save_settings(req.body())
            try:
                command = util.split_command(settings["sasExecutable"])
            except ValueError:
                command = []
            executable = config._unquote(command[0]) if command else ""
            settings["sasInfo"] = {"found": bool(executable and (os.path.isfile(executable) or shutil.which(executable)))}
            return reply_json(200, settings)
    if what == "language":
        root = require_root(ctx, q.get("root"))
        if method == "GET":
            return reply_json(200, {"language": store.study_language(root)})
        if method == "POST":
            return reply_json(200, {"language": store.save_study_language(root, req.body().get("language"))})
    if what == "domain-order":
        root = require_root(ctx, q["root"]) if q.get("root") else ""
        if method == "GET":
            return reply_json(200, study.domain_order(ctx, root) if root else
                              classify.load_domain_order(None, study.default_domain_order_file(ctx)))
        if method == "POST":
            if not root:
                raise HttpError(400, "root is required to save a study domain order")
            b = req.body()
            normalized = classify.normalize_domain_order(b)
            if not normalized["sdtm"] and not normalized["adam"]:
                raise HttpError(400, "domain order must list sdtm_domains or adam_datasets")
            store.write_json(store.study_file(root, "domain_order.json"), b if b else {})
            return reply_json(200, study.domain_order(ctx, root))
    if what == "classes" and method == "POST":
        b = req.body()
        root = require_root(ctx, b.get("root"))
        current = store.read_json(store.study_file(root, "classes.json"), {})
        if not isinstance(current, dict):
            current = {}
        name = util.py_str(b.get("program") or "")
        value = util.py_str(b.get("class") or "")
        if value and value not in classify.CLASSES:
            raise HttpError(400, "class must be one of " + ", ".join(classify.CLASSES))
        if value:
            current[name] = value
        else:
            current.pop(name, None)
        store.write_json(store.study_file(root, "classes.json"), current)
        return reply_json(200, current)
    raise HttpError(404, "unknown config endpoint")


# ---------------------------------------------------------------------------
# The request wrapper used by the web server and the tests
# ---------------------------------------------------------------------------

def handle_request(ctx, method: str, raw_path: str, body_text: Optional[str] = "", user: Optional[str] = None,
                   query: Optional[Dict[str, str]] = None, progress: Optional[Callable] = None) -> dict:
    method = (method or "GET").upper()
    raw_path = raw_path or ""
    if "?" in raw_path:
        path, qs = raw_path.split("?", 1)
        q = parse_query(qs)
    else:
        path, q = raw_path, {}
    if query:
        for k, v in query.items():
            q[k] = util.py_str(v)
    if not path.startswith("/"):
        path = "/" + path
    try:
        return dispatch(ctx, method, path, q, body_text or "", user, progress)
    except Exception as exc:  # noqa: BLE001 - every handler failure is a 500 JSON reply
        frames = traceback.extract_tb(exc.__traceback__)
        call = f"{frames[-1].name}()" if frames else "<unknown>"
        detail = "".join(f"\n    frame: {f.filename}:{f.lineno} {f.name}" for f in frames[-8:])
        config.log(f"API {method} {path} failed: {exc}\n    call: {call}{detail}", ctx=ctx)
        return reply_json(500, {"ok": False, "error": str(exc)})
