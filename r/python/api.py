# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - the /api router, shared by the HTTP Handler (Python edition)
and the R Shiny edition's Python engine (R/py_bridge.R, through reticulate).

Brief R01: Handler.route / route_runs / route_schedules / route_config and
the exception-to-status mapping moved here unchanged, so both editions answer
every route with one piece of code. batch_studio.py keeps the module helpers
(scan, plan_payload, program_io, start_run, ...) and its Handler is now an
adapter around dispatch().

    dispatch(method, path, query, body, ctx) -> (status, payload, content_type)

payload is a JSON-able object when content_type is application/json, and a
TextReply (a str with .filename) when it is text/plain.

dispatch_json() is the JSON-text-in / JSON-text-out form R calls, so dict and
list shapes cross the reticulate boundary untouched.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote

JSON_TYPE = "application/json"
TEXT_TYPE = "text/plain; charset=utf-8"


def _bs():
    """The batch_studio module (imported lazily: it imports this module)."""
    mod = sys.modules.get("batch_studio")
    if mod is None:
        import batch_studio as mod
    return mod


class HttpError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


class TextReply(str):
    """A text/plain reply; filename becomes Content-Disposition in HTTP."""
    filename = ""

    def __new__(cls, text: str, filename: str = ""):
        obj = super().__new__(cls, text)
        obj.filename = filename
        return obj


class Request:
    """method, path, query, and a lazily validated JSON body (Handler.read_json_body rules)."""

    def __init__(self, method: str, path: str, query: Optional[Dict[str, str]] = None,
                 body: Any = None, body_text: Optional[str] = None):
        self.method = method
        self.path = path
        self.query = dict(query or {})
        self._body = body
        self._body_text = body_text

    def body(self) -> dict:
        if self._body_text is not None:
            if not self._body_text.strip():
                return {}
            try:
                data = json.loads(self._body_text)
            except ValueError as exc:
                raise HttpError(400, f"Invalid JSON: {exc}") from None
        else:
            data = self._body
            if data is None:
                return {}
        if not isinstance(data, dict):
            raise HttpError(400, "JSON body must be an object")
        return data


def dispatch(method: str, path: str, query: Optional[Dict[str, str]] = None, body: Any = None,
             ctx: Optional[dict] = None, body_text: Optional[str] = None) -> Tuple[int, Any, str]:
    """Route one API call; the error mapping is Handler.dispatch's."""
    bs = _bs()
    ctx = ctx or {}
    req = Request(method, path, query, body, body_text)
    try:
        if not ctx.get("is_local", True) and not ctx.get("allow_remote", bs.ALLOW_REMOTE):
            raise HttpError(403, "local requests only")
        status, payload = route(req)
        if isinstance(payload, TextReply):
            return status, payload, TEXT_TYPE
        return status, payload, JSON_TYPE
    except HttpError as exc:
        return exc.status, {"ok": False, "error": str(exc), **exc.extra}, JSON_TYPE
    except bs.runner.RunConflict as exc:
        return 409, {"ok": False, "error": str(exc), "activeRunId": exc.active_id}, JSON_TYPE
    except (bs.runner.RunRequestError, ValueError) as exc:
        return 400, {"ok": False, "error": str(exc)}, JSON_TYPE
    except FileNotFoundError as exc:
        return 404, {"ok": False, "error": f"not found: {exc}"}, JSON_TYPE
    except PermissionError as exc:
        return 403, {"ok": False, "error": str(exc)}, JSON_TYPE


def dispatch_json(method: str, path: str, query_json: str = "{}", body_text: str = "",
                  ctx_json: str = "{}") -> str:
    """JSON text in, JSON text out: {"status", "json"} or {"status", "text", "contentType", "filename"}."""
    query = json.loads(query_json or "{}")
    ctx = json.loads(ctx_json or "{}")
    status, payload, content_type = dispatch(method, path, query, None, ctx, body_text or "")
    if content_type == TEXT_TYPE:
        return json.dumps({"status": status, "text": str(payload), "contentType": content_type,
                           "filename": getattr(payload, "filename", "")}, ensure_ascii=False)
    return json.dumps({"status": status, "json": payload}, ensure_ascii=False)


def dispatch_text(method: str, path: str, query_json: str = "{}", body_text: str = "",
                  ctx_json: str = "{}"):
    """(status, content_type, body text, filename) - the R bridge's form: the
    JSON text goes to the browser as is, so no shape is re-encoded in R."""
    query = json.loads(query_json or "{}")
    ctx = json.loads(ctx_json or "{}")
    status, payload, content_type = dispatch(method, path, query, None, ctx, body_text or "")
    if content_type == TEXT_TYPE:
        return status, content_type, str(payload), getattr(payload, "filename", "")
    return status, content_type, json.dumps(payload, ensure_ascii=False), ""


def _error_reply(exc) -> Tuple[int, dict]:
    bs = _bs()
    if isinstance(exc, HttpError):
        return exc.status, {"ok": False, "error": str(exc), **exc.extra}
    if isinstance(exc, bs.runner.RunConflict):
        return 409, {"ok": False, "error": str(exc), "activeRunId": exc.active_id}
    if isinstance(exc, (bs.runner.RunRequestError, ValueError)):
        return 400, {"ok": False, "error": str(exc)}
    if isinstance(exc, FileNotFoundError):
        return 404, {"ok": False, "error": f"not found: {exc}"}
    if isinstance(exc, PermissionError):
        return 403, {"ok": False, "error": str(exc)}
    raise exc


def scheduled_request_json(rec_text: str) -> str:
    """The POST /api/runs body a schedule fires with (batch_studio.scheduled_start
    without the launch): {"status", "json": body} or an error reply."""
    bs = _bs()
    try:
        rec = json.loads(rec_text)
        root = bs.norm_root(rec["studyRoot"])
        bs.allow_root(root)
        state = bs.scan(root)
        names = bs.scheduler.resolve_selection(rec, state["programs"], lambda progs: bs.make_plan(root, progs))
        if not names:
            raise bs.runner.RunRequestError("schedule selected no programs")
        body = {"root": root, "programs": names, "orderMode": "dependency",
                "options": rec.get("options") or {}, "user": rec.get("user") or {},
                "source": f"schedule:{rec['id']}"}
        return json.dumps({"status": 200, "json": body}, ensure_ascii=False)
    except (HttpError, ValueError, FileNotFoundError, PermissionError) as exc:
        status, payload = _error_reply(exc)
        return json.dumps({"status": status, "json": payload}, ensure_ascii=False)


def schedule_get_json(schedule_id: str) -> str:
    return json.dumps(_bs().scheduler.get(schedule_id), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Access helpers (were Handler.require_path / require_root)
# ---------------------------------------------------------------------------

def require_path(path: str) -> str:
    bs = _bs()
    if not path or not bs.path_allowed(path):
        raise HttpError(403, "path outside study root")
    return os.path.abspath(path)


def require_file_type(path: str, extensions: tuple, kind: str) -> None:
    if any(os.path.splitext(candidate)[1].lower() not in extensions for candidate in (path, os.path.realpath(path))):
        raise HttpError(403, f"not a {kind} file")


def require_root(root: str) -> str:
    bs = _bs()
    if not root:
        raise HttpError(400, "root is required")
    root = bs.norm_root(root)
    if os.path.normcase(root) not in bs.ALLOWED_ROOTS:
        raise HttpError(403, "study root not scanned; POST /api/scan first")
    return root


# ---------------------------------------------------------------------------
# Routes (moved from Handler unchanged)
# ---------------------------------------------------------------------------

def route(req: Request):
    bs = _bs()
    method, path, q = req.method, req.path, req.query
    parts = [unquote(p) for p in path.strip("/").split("/")][1:]   # drop "api"
    head = parts[0] if parts else ""

    if (method, head) == ("GET", "whoami"):
        # Shiny handles session identity and the administrator list before dispatch.
        return 200, {**bs.whoami(), "isAdmin": True}
    if (method, head) == ("GET", "version"):
        return 200, {"name": bs.APP_NAME, "version": bs.VERSION, "displayVersion": bs.DISPLAY_VERSION,
                     "buildDate": bs.BUILD_DATE, "python": bs.platform.python_version(),
                     "dataDir": str(bs.store.data_dir())}
    if (method, head) == ("GET", "studies"):
        return 200, bs.store.recent_studies()
    if (method, head) == ("DELETE", "studies"):
        if not q.get("root"):
            raise HttpError(400, "root is required")
        return 200, bs.store.forget_study(q["root"])
    if (method, head) == ("GET", "browse"):
        return 200, bs.browse(q.get("path", ""))

    if (method, head) == ("POST", "scan"):
        body = req.body()
        requested = str(body.get("root") or "").strip()
        if not requested:
            raise HttpError(400, "root is required")
        path = os.path.expanduser(requested)
        if not os.path.isabs(path):
            raise HttpError(400, "Give the full path of the study folder")
        root = bs.norm_root(path)
        state = bs.scan(root, bool(body.get("useLogs", True)))
        plan = bs.make_plan(root, state["programs"])
        changes = bs.runner.change_states(root, state["programs"])
        warnings = sorted({w for p in state["programs"] for w in p.warnings})
        return 200, {"root": root, "name": Path(root).name, "scannedAt": state["scannedAt"],
                     "programs": [bs.program_view(root, p, plan, change=changes[p.name]) for p in state["programs"]],
                     "warnings": warnings[:200], "domainOrderSource": bs.domain_order(root).get("source")}
    if (method, head) == ("POST", "plan"):
        body = req.body()
        return 200, bs.plan_payload(require_root(body.get("root")), body)
    if (method, head) == ("GET", "program"):
        target = require_path(q.get("path", ""))
        require_file_type(target, (".sas", ".r", ".py"), "program")
        root = next((r for r in bs.ALLOWED_ROOTS if bs.path_allowed(target) and
                     os.path.normcase(target).startswith(r)), "")
        return 200, bs.program_io(bs.norm_root(q.get("root") or root), target)
    if (method, head) == ("GET", "log"):
        target = require_path(q.get("path", ""))
        require_file_type(target, (".log",), "log")
        return 200, bs.saslog.load(target, int(q.get("tail") or 0))

    if head == "runs":
        return route_runs(req, parts)
    if (method, head) == ("POST", "export") and parts[1:2] == ["script"]:
        body = req.body()
        root = require_root(body.get("root"))
        target_os = body.get("os") or bs.scheduler.default_os()
        cfg = bs.settings()
        text = bs.runner.export_script(root, bs.study(root)["programs"], body.get("order") or [], target_os,
                                       bs.runner.split_command(cfg.get("sasExecutable")),
                                       (body.get("options") or {}).get("sasOptions", cfg.get("sasOptions", "")))
        name = "batchsubmit.bat" if target_os == "windows" else "batchsubmit.sh"
        return 200, TextReply(text, name)
    if head == "schedules":
        return route_schedules(req, parts)
    if head == "config":
        return route_config(req, parts)
    raise HttpError(404, f"unknown endpoint {method} {path}")


def build_run_record(body: dict, source: str = "manual") -> dict:
    """The record runner.build_record would create for POST /api/runs, without
    launching it (R edition, Python engine: the R app writes and launches it).
    Raises exactly what POST /api/runs raises, including the 400 'order
    violations' HttpError with its violations list."""
    bs = _bs()
    require_root(body.get("root"))
    root = bs.norm_root(body.get("root") or "")
    state = bs.study(root)
    req = dict(body)
    req["root"] = root
    req["source"] = body.get("source") or source
    req.setdefault("user", bs.whoami())
    try:
        return bs.runner.build_record(req, settings=bs.settings(), programs=state["programs"])
    except bs.runner.RunRequestError as exc:
        if str(exc) == "order violations":
            raise _violations_error(root, body) from None
        raise


def build_run_record_json(body_text: str, ctx_json: str = "{}") -> str:
    """JSON-text form of build_run_record with dispatch's error mapping."""
    bs = _bs()
    try:
        body = Request("POST", "/api/runs", body_text=body_text or "").body()
        record = build_run_record(body)
        return json.dumps({"status": 200, "json": record}, ensure_ascii=False)
    except HttpError as exc:
        payload, status = {"ok": False, "error": str(exc), **exc.extra}, exc.status
    except (bs.runner.RunRequestError, ValueError) as exc:
        payload, status = {"ok": False, "error": str(exc)}, 400
    except FileNotFoundError as exc:
        payload, status = {"ok": False, "error": f"not found: {exc}"}, 404
    except PermissionError as exc:
        payload, status = {"ok": False, "error": str(exc)}, 403
    return json.dumps({"status": status, "json": payload}, ensure_ascii=False)


def _violations_error(root: str, body: dict) -> HttpError:
    bs = _bs()
    plan = bs.make_plan(root, bs.study(root)["programs"], selected=body.get("programs"),
                        mode="manual", manual=body.get("programs"))
    return HttpError(400, "order violations",
                     violations=[{"consumer": c, "producer": p} for c, p in plan.violations()])


def route_runs(req: Request, parts):
    bs = _bs()
    method, q = req.method, req.query
    if method == "POST" and len(parts) == 1:
        body = req.body()
        require_root(body.get("root"))
        body["user"] = bs.whoami()
        try:
            run_id = bs.start_run(body)
        except bs.runner.RunRequestError as exc:
            if str(exc) == "order violations":
                raise _violations_error(bs.norm_root(body["root"]), body) from None
            raise
        return 201, {"runId": run_id}
    if method == "GET" and len(parts) == 1:
        root = require_root(q.get("root"))
        return 200, {"runs": bs.runner.list_runs(root, int(q.get("limit") or 50), q.get("program", ""), user=q.get("user", "")),
                     "active": bs.runner.active_run(root)}
    if method == "GET" and len(parts) == 2:
        record = bs.runner.get(parts[1])
        if record is None:
            raise HttpError(404, "run not found")
        return 200, record
    if method == "POST" and len(parts) == 3 and parts[2] == "cancel":
        result = bs.runner.cancel(parts[1])
        if not result.get("ok"):
            raise HttpError(404, result.get("error", "run not found"))
        return 200, result
    raise HttpError(404, "unknown runs endpoint")


def route_schedules(req: Request, parts):
    bs = _bs()
    method, q = req.method, req.query
    if method == "GET" and len(parts) == 1:
        root = bs.norm_root(q["root"]) if q.get("root") else None
        return 200, {"schedules": bs.scheduler.list_schedules(root)}
    if method == "POST" and len(parts) == 1:
        body = req.body()
        require_root(body.get("studyRoot"))
        body["studyRoot"] = bs.norm_root(body["studyRoot"])
        body["user"] = bs.whoami()
        rec = bs.scheduler.save(body)
        if bs.SCHEDULER:
            bs.SCHEDULER.poke()
        return 200, rec
    if len(parts) >= 2:
        rec = bs.scheduler.get(parts[1])
        if rec is None:
            raise HttpError(404, "schedule not found")
        if method == "GET" and len(parts) == 2:
            return 200, rec
        if method == "DELETE" and len(parts) == 2:
            bs.scheduler.delete(parts[1])
            return 200, {"ok": True}
        if method == "POST" and parts[2:] == ["run-now"]:
            return 201, {"runId": bs.scheduled_start(rec)}
        if method == "POST" and parts[2:] == ["enable"]:
            body = req.body()
            updated = bs.scheduler.set_enabled(parts[1], bool(body.get("enabled", True)))
            if bs.SCHEDULER:
                bs.SCHEDULER.poke()
            return 200, updated
        if method == "GET" and parts[2:] == ["os-command"]:
            return 200, bs.scheduler.os_command(rec, q.get("os") or bs.scheduler.default_os(),
                                                app=str(bs.APP_FILE))
    raise HttpError(404, "unknown schedules endpoint")


def route_config(req: Request, parts):
    bs = _bs()
    method, q = req.method, req.query
    what = parts[1] if len(parts) > 1 else ""
    if what == "settings":
        if method == "GET":
            return 200, bs.settings()
        if method == "POST":
            settings = bs.store.save_settings(req.body())
            value = settings["sasExecutable"].strip()
            executable = value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value
            if not os.path.isfile(executable):
                try:
                    command = bs.runner.split_command(value)
                except ValueError:
                    command = []
                executable = command[0].strip("\"'") if command else ""
            settings["sasInfo"] = {"found": bool(executable and (os.path.isfile(executable) or shutil.which(executable)))}
            return 200, settings
    if what == "domain-order":
        root = require_root(q.get("root")) if q.get("root") else ""
        if method == "GET":
            return 200, bs.domain_order(root) if root else bs.classify.load_domain_order(
                None, str(bs.DEFAULT_DOMAIN_ORDER))
        if method == "POST":
            if not root:
                raise HttpError(400, "root is required to save a study domain order")
            body = req.body()
            normalized = bs.classify.normalize_domain_order(body)
            if not normalized["sdtm"] and not normalized["adam"]:
                raise HttpError(400, "domain order must list sdtm_domains or adam_datasets")
            bs.store.write_json(bs.store.study_file(root, "domain_order.json"), body)
            return 200, bs.domain_order(root)
    if what == "classes" and method == "POST":
        body = req.body()
        root = require_root(body.get("root"))
        current = bs.store.read_json(bs.store.study_file(root, "classes.json"), {})
        name, value = str(body.get("program") or ""), str(body.get("class") or "")
        if value and value not in bs.classify.CLASSES:
            raise HttpError(400, f"class must be one of {', '.join(bs.classify.CLASSES)}")
        if value:
            current[name] = value
        else:
            current.pop(name, None)
        bs.store.write_json(bs.store.study_file(root, "classes.json"), current)
        return 200, current
    raise HttpError(404, "unknown config endpoint")
