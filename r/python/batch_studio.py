#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio
Orders, runs, schedules and inspects batches of SAS programs.

    python batch_studio.py                       serve on localhost and open the browser
    python batch_studio.py --port 8840 --no-open
    python batch_studio.py --root /studies/xyz101  pre-allow a study folder
    python batch_studio.py check [--root R]      environment and configuration check
    python batch_studio.py plan --root R [--json]
    python batch_studio.py run --root R [--classes sdtm,adam] [--mode waves] [--workers 4]
    python batch_studio.py run --schedule <id>   what cron / Task Scheduler calls

Run history, schedules and settings live in a per-user folder:
    Windows  %LOCALAPPDATA%\\Batch Studio
    macOS    ~/Library/Application Support/Batch Studio
    Linux    $XDG_DATA_HOME/Batch Studio  (else ~/.local/share/Batch Studio)
Override with --data-dir or BATCH_STUDIO_DATA_DIR.

The launcher, handler and port logic follow Migrate Studio's migrate_studio.py
(Copyright (c) 2026 Meta-Xceed, Inc., Apache-2.0). Requires Python 3.9+ and
nothing else.
"""

from __future__ import annotations

import argparse
import getpass
import http.server
import json
import os
import platform
import re
import shutil
import socket
import socketserver
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
# The R Shiny edition vendors this file in its python/ folder, next to the
# engine modules; the app root (www/, config/) is then one level up.
ROOT = HERE if (HERE / "config").is_dir() else HERE.parent
APP_FILE = Path(__file__).resolve()
WEB_ROOT = ROOT / "www"
sys.path.insert(0, str(ROOT / "python"))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
# Run as a script, this module is __main__; api.py imports it by name.
sys.modules.setdefault("batch_studio", sys.modules[__name__])

import api
import classify
import runner
import saslog
import sasdeps
import scheduler
import store

APP_NAME = "Batch Studio"
VERSION = "0.3.1"
DISPLAY_VERSION = "Beta 0.3.1"
BUILD_DATE = "2026-12-29"
MIN_PYTHON = (3, 9)
START_PORT, END_PORT = 8840, 8859
DEFAULT_DOMAIN_ORDER = ROOT / "config" / "domain_order.json"
REQUIRED = ["www/index.html", "www/css/batch-studio.css", "www/css/theme.css", "www/js/bs-app.js",
            "python/sasdeps.py", "python/runner.py", "python/api.py", "config/domain_order.json"]

ALLOWED_ROOTS: set = set()
ALLOW_REMOTE = False
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
AUTHORITY = re.compile(r"(\[[a-f0-9:.]+\]|[a-z0-9._-]+)(?::[0-9]+)?")


def _host_name(authority: str) -> str:
    match = AUTHORITY.fullmatch(authority)
    return match[1].strip("[]") if match else ""
STUDIES: Dict[str, dict] = {}        # root -> {"programs": [...], "scannedAt": str}
STUDIES_LOCK = threading.Lock()
SCHEDULER: Optional[scheduler.Scheduler] = None


# ---------------------------------------------------------------------------
# Study state
# ---------------------------------------------------------------------------

def norm_root(root: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(str(root or "").strip())))


def allow_root(root: str) -> str:
    root = norm_root(root)
    ALLOWED_ROOTS.add(os.path.normcase(root))
    return root


def path_allowed(path: str) -> bool:
    target = os.path.normcase(os.path.realpath(os.path.abspath(str(path or ""))))
    for root in ALLOWED_ROOTS:
        real_root = os.path.normcase(os.path.realpath(root))
        if target == real_root or target.startswith(real_root.rstrip(os.sep) + os.sep):
            return True
    return False


def settings() -> dict:
    return store.load_settings()


def scan(root: str, use_logs: bool = True) -> dict:
    root = allow_root(root)
    if not Path(root).is_dir():
        raise FileNotFoundError(f"study folder not found: {root}")
    programs = sasdeps.scan_study(root, use_logs=use_logs,
                                  setup_names=settings().get("setupNames") or sasdeps.DEFAULT_SETUP_NAMES)
    state = {"programs": programs, "scannedAt": runner.now_iso()}
    with STUDIES_LOCK:
        STUDIES[root] = state
    store.remember_study(root)
    return state


def study(root: str) -> dict:
    root = norm_root(root)
    with STUDIES_LOCK:
        state = STUDIES.get(root)
    return state if state is not None else scan(root)


def domain_order(root: str) -> dict:
    return classify.load_domain_order(root, str(DEFAULT_DOMAIN_ORDER))


def make_plan(root: str, programs, selected=None, mode="dependency", manual=None) -> sasdeps.RunPlan:
    cfg = settings()
    return sasdeps.plan_run(programs, selected=selected, mode=mode, manual_order=manual,
                            domain_order=domain_order(root),
                            overrides=store.load_study_map(root, "classes.json"),
                            class_map=cfg.get("classMap") or None)


def program_view(root: str, prog: sasdeps.ProgramDeps, plan: sasdeps.RunPlan, change="") -> dict:
    log_info = {"path": prog.log_path, "state": prog.log_state, "modifiedAt": ""}
    if prog.log_path:
        try:
            log_info["modifiedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                                   time.localtime(os.path.getmtime(prog.log_path)))
        except OSError:
            pass
        summary = saslog.summarize(prog.log_path)
        if summary:
            log_info["counts"] = {"errors": summary["actionable"]["errors"],
                                  "warnings": summary["actionable"]["warnings"],
                                  "notable": summary["counts"]["notable"]}
            log_info["realTime"] = summary["realTime"]

    try:
        modified_at = time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                    time.localtime(os.path.getmtime(prog.path)))
    except OSError:
        modified_at = ""

    def evidence(bucket):
        return [{"label": ev.ref.label, "key": key, "source": ev.source, "line": ev.line}
                for key, ev in sorted(bucket.items(), key=lambda kv: kv[1].ref.label)]
    cls = plan.classes.get(prog.name, "other")
    return {
        "name": prog.name, "path": prog.path, "change": change, "modifiedAt": modified_at,
        "folder": os.path.relpath(str(Path(prog.path).parent), root).replace("\\", "/"),
        "class": cls, "classSource": plan.class_sources.get(prog.name, "default"),
        "domainGroup": plan.groups.get(prog.name, ""),
        "domainRank": list(classify.domain_rank(prog.name.split("/")[-1], cls, domain_order(root))),
        "wave": plan.wave_of.get(prog.name, 0),
        "reads": evidence(prog.reads), "writes": evidence(prog.writes),
        "log": log_info, "warnings": prog.warnings, "outputs": prog.ods_outputs,
    }


def plan_payload(root: str, body: dict) -> dict:
    state = study(root)
    programs = state["programs"]
    selected = body.get("selected")
    mode = body.get("orderMode") or "dependency"
    plan = make_plan(root, programs, selected=selected, mode=mode, manual=body.get("manualOrder"))
    payload = plan.as_dict()
    full = make_plan(root, programs) if selected else plan
    payload["stale"] = [n for n in sasdeps.stale_programs(full, programs) if n in set(plan.order)]
    payload["scannedAt"] = state["scannedAt"]
    return payload


def program_io(root: str, path: str) -> dict:
    state = study(root)
    prog = next((p for p in state["programs"] if os.path.normcase(p.path) == os.path.normcase(path)), None)
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if prog is None:
        return {"path": path, "name": Path(path).name, "text": text, "io": []}
    plan = make_plan(root, state["programs"])
    producers: Dict[str, List[str]] = {}
    for p in state["programs"]:
        for key in p.writes:
            producers.setdefault(key, []).append(p.name)
    readers: Dict[str, List[str]] = {}
    for p in state["programs"]:
        for key in p.reads:
            readers.setdefault(key, []).append(p.name)
    io = []
    for line, kind, ref in sorted(prog.io, key=lambda t: (t[0], t[1])):
        entry = {"line": line, "kind": kind, "label": ref.label, "key": ref.key}
        if kind == "write":
            entry["consumers"] = [n for n in plan.order if n in readers.get(ref.key, []) and n != prog.name]
        else:
            entry["producers"] = [n for n in plan.order if n in producers.get(ref.key, []) and n != prog.name]
        io.append(entry)
    return {"path": path, "name": prog.name, "text": text, "io": io,
            "class": plan.classes.get(prog.name), "wave": plan.wave_of.get(prog.name),
            "logState": prog.log_state, "logPath": prog.log_path,
            "downstream": sasdeps.downstream(plan, prog.name),
            "upstream": sasdeps.upstream(plan, prog.name)}


def start_run(body: dict, source: str = "manual") -> str:
    root = norm_root(body.get("root") or "")
    state = study(root)
    req = dict(body)
    req["root"] = root
    req["source"] = body.get("source") or source
    req.setdefault("user", whoami())
    run_id = runner.start(req, settings=settings(), programs=state["programs"])
    threading.Thread(target=_rescan_after, args=(run_id, root), daemon=True).start()
    return run_id


def _rescan_after(run_id: str, root: str) -> None:
    """Refresh evidence once a run ends, so the plan learns from new logs."""
    try:
        runner.wait_for(run_id, timeout=7 * 24 * 3600)
        scan(root)
    except (TimeoutError, OSError):
        pass


def scheduled_start(rec: dict) -> str:
    root = norm_root(rec["studyRoot"])
    allow_root(root)
    state = scan(root)
    names = scheduler.resolve_selection(rec, state["programs"], lambda progs: make_plan(root, progs))
    if not names:
        raise runner.RunRequestError("schedule selected no programs")
    return start_run({"root": root, "programs": names, "orderMode": "dependency",
                      "options": rec.get("options") or {}, "user": rec.get("user") or {}},
                     source=f"schedule:{rec['id']}")


def whoami() -> dict:
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return {"id": user, "name": user, "source": "os", "host": platform.node()}


def browse(path: str) -> dict:
    path = norm_root(path or str(Path.home()))
    target = Path(path)
    if not target.is_dir():
        raise FileNotFoundError(path)
    dirs, extensions = [], set()
    try:
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and not entry.name.startswith("."):
                dirs.append(entry.name)
            elif entry.suffix.lower() in (".sas", ".r", ".py") and entry.is_file():
                extensions.add(entry.suffix.lower())
    except PermissionError:
        pass
    parent = str(target.parent) if target.parent != target else ""
    return {"path": str(target), "parent": parent, "dirs": dirs[:500],
            "hasSas": ".sas" in extensions, "hasPrograms": bool(extensions)}


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

HttpError = api.HttpError      # moved to api.py; re-exported


class Handler(http.server.SimpleHTTPRequestHandler):
    """Static files from www/, JSON under /api/. Nothing is cached: this is a
    tool people edit, and a 304 on a changed stylesheet reads as a broken edit
    (same reasoning as Migrate Studio's Handler)."""

    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
        ".html": "text/html", ".json": "application/json", ".svg": "image/svg+xml",
        ".webmanifest": "application/manifest+json", ".sas": "text/plain",
        ".md": "text/markdown; charset=utf-8", "": "application/octet-stream",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def log_message(self, fmt, *args):
        status = str(args[1]) if len(args) > 1 else ""
        if status.startswith(("4", "5")) and "/api/" not in self.requestline:
            sys.stderr.write(f"  {self.requestline}  ->  {status}\n")

    # helpers ---------------------------------------------------------------
    def client_is_local(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1")

    def send_json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, status: int, text: str, filename: str = "") -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def query(self) -> Dict[str, str]:
        return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def read_body_text(self) -> str:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length).decode("utf-8") if length > 0 else ""

    # dispatch ----------------------------------------------------------------
    def do_GET(self):
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            self.dispatch("GET", path)
            return
        if (self.headers.get("Sec-Fetch-Site") == "cross-site"
                and self.headers.get("Sec-Fetch-Dest") in {"iframe", "frame", "embed", "object"}):
            self.send_text(403, "request from another site refused")
            return
        super().do_GET()

    def do_POST(self):
        self.dispatch("POST", urlsplit(self.path).path)

    def do_DELETE(self):
        self.dispatch("DELETE", urlsplit(self.path).path)

    def dispatch(self, method: str, path: str) -> None:
        """Adapter: the routes and the error mapping live in api.dispatch."""
        allowed_hosts = {name.strip().lower() for name in os.environ.get("BATCH_STUDIO_ALLOWED_HOSTS", "").split(",")
                         if name.strip()}
        host = self.headers.get("Host", "").strip().lower()
        origin = self.headers.get("Origin", "").strip().lower()
        scheme, _, authority = origin.partition("://")
        origin_host = _host_name(authority)
        host_ok = ALLOW_REMOTE or _host_name(host) in LOOPBACK_NAMES | allowed_hosts
        origin_ok = not origin or (scheme in {"http", "https"} and origin_host and
                                   (authority == host or origin_host in allowed_hosts))
        if not (host_ok and origin_ok):
            self.send_json(403, {"ok": False, "error": "request from another site refused"})
            return
        try:
            body_text = self.read_body_text()
        except UnicodeDecodeError as exc:
            self.send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
            return
        status, payload, content_type = api.dispatch(
            method, path, self.query(), ctx={"is_local": self.client_is_local(), "allow_remote": ALLOW_REMOTE},
            body_text=body_text)
        if content_type.startswith("text/plain"):
            self.send_text(status, str(payload), getattr(payload, "filename", ""))
        else:
            self.send_json(status, payload)


class Server(socketserver.ThreadingTCPServer):
    """Threaded, so one slow request cannot block the page from loading."""
    allow_reuse_address = True
    daemon_threads = True


# ---------------------------------------------------------------------------
# Launcher (Migrate Studio pattern)
# ---------------------------------------------------------------------------

def port_available(host: str, port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
        return True
    except OSError:
        return False


def select_port(host: str, wanted: Optional[int]) -> Optional[int]:
    """An explicit --port is used or refused, never swapped; the default scans."""
    if wanted is not None:
        if wanted == 0 or port_available(host, wanted):
            return wanted
        print(f"ERROR: port {wanted} is already in use.", file=sys.stderr)
        return None
    for port in range(START_PORT, END_PORT + 1):
        if port_available(host, port):
            return port
        print(f"Port {port} is in use. Checking the next available port.")
    print(f"ERROR: all ports {START_PORT}-{END_PORT} are in use. Pass --port.", file=sys.stderr)
    return None


def check_layout() -> List[str]:
    return [name for name in REQUIRED if not (ROOT / name).exists()]


def open_default_browser(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
        reason = "the system did not accept the browser launch request"
    except webbrowser.Error as exc:
        reason = str(exc)
    print(f"WARNING: could not open a browser ({reason}). Open {url} manually.", file=sys.stderr)


def start_scheduler() -> scheduler.Scheduler:
    global SCHEDULER
    SCHEDULER = scheduler.Scheduler(scheduled_start)
    for rec in scheduler.list_schedules():
        allow_root(rec["studyRoot"])
    SCHEDULER.start()
    return SCHEDULER


def serve(host: str, port: int, open_browser: bool, with_scheduler: bool = True) -> int:
    try:
        server = Server((host, port), Handler)
    except OSError as exc:
        print(f"ERROR: could not serve on {host}:{port} - {exc}", file=sys.stderr)
        return 2
    port = server.server_address[1]
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}/"
    print()
    print(f"Starting {APP_NAME} {VERSION}...")
    print(f"User data folder: {store.data_dir()}")
    print(f"SAS command: {settings().get('sasExecutable')}")
    print(f"\n    {url}\n")
    print("Press Ctrl+C to stop.\n", flush=True)
    if with_scheduler:
        start_scheduler()
    if open_browser:
        threading.Timer(0.4, open_default_browser, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if SCHEDULER:
            SCHEDULER.stop()
        server.server_close()
    return 0


def cmd_check(args) -> int:
    print(f"{APP_NAME} {VERSION}")
    print(f"Python {platform.python_version()} ({sys.executable})")
    print(f"User data folder: {store.data_dir()}")
    missing = check_layout()
    print("App files: " + ("all present" if not missing else "MISSING " + ", ".join(missing)))
    cfg = settings()
    exe = runner.split_command(cfg.get("sasExecutable"))
    found = Path(exe[0]).is_file() or bool(shutil.which(exe[0]))
    print(f"SAS command: {' '.join(exe)} ({'found' if found else 'NOT FOUND on PATH - set it in Settings'})")
    order = classify.load_domain_order(args.root, str(DEFAULT_DOMAIN_ORDER))
    print(f"Domain order: {order.get('source')} ({len(order['sdtm'])} SDTM, {len(order['adam'])} ADaM)")
    if args.root:
        programs = sasdeps.scan_study(args.root, setup_names=cfg.get("setupNames"))
        print(f"Study {args.root}: {len(programs)} programs, "
              f"{sum(1 for p in programs if p.log_path)} with logs")
    return 0 if not missing else 2


def cmd_plan(args) -> int:
    root = norm_root(args.root)
    if not Path(root).is_dir():
        print(f"ERROR: study folder not found: {root}", file=sys.stderr)
        return 3
    programs = sasdeps.scan_study(root, setup_names=settings().get("setupNames"))
    plan = make_plan(root, programs)
    if args.json:
        print(json.dumps(plan.as_dict(), indent=2))
        return 0
    for wave, names in enumerate(plan.waves):
        print(f"wave {wave}: " + ", ".join(f"{n} [{plan.classes[n]}]" for n in names))
    for cycle in plan.cycles:
        print("cycle: " + " -> ".join(cycle))
    return 0


def cmd_run(args) -> int:
    if args.schedule:
        rec = scheduler.get(args.schedule)
        if rec is None:
            print(f"ERROR: schedule {args.schedule} not found", file=sys.stderr)
            return 3
        try:
            run_id = scheduled_start({**rec, "options": {**rec["options"]}})
        except (runner.RunConflict, runner.RunRequestError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
        root = rec["studyRoot"]
    else:
        root = allow_root(args.root)
        state = scan(root)
        plan = make_plan(root, state["programs"])
        names = plan.order
        if args.classes:
            wanted = {c.strip().lower() for c in args.classes.split(",")}
            names = [n for n in names if plan.classes[n] in wanted]
        if args.programs:
            wanted = {p.strip() for p in args.programs.split(",")}
            names = [n for n in names if n in wanted]
        try:
            run_id = start_run({"root": root, "programs": names, "orderMode": "dependency",
                                "options": {"executionMode": args.mode, "maxWorkers": args.workers,
                                            "failurePolicy": args.policy}}, source="cli")
        except (runner.RunConflict, runner.RunRequestError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
    print(f"Run {run_id} started for {root}")
    record = runner.wait_for(run_id, timeout=7 * 24 * 3600)
    for row in record["programs"]:
        extra = f" ({row['skipReason']})" if row["skipReason"] else ""
        print(f"  {row['status']:<10} {row['name']}{extra}")
    s = record["summary"]
    print(f"Done: {s['ran']} ran, {s['errors']} error(s), {s['skipped']} skipped, {s['cancelled']} cancelled")
    if s["errors"] or s["skipped"]:
        return 2
    return 1 if any(r["issues"]["warnings"] for r in record["programs"]) else 0


def cmd_run_worker(args) -> int:
    """Execute a prepared run record in the foreground.

    The R Shiny edition writes runs/<hash>/<runId>.json (status "queued") and
    starts `python batch_studio.py run-worker <runfile>` as a detached process.
    The worker honours <runId>.cancel and removes active.lock when it ends."""
    try:
        record = runner.run_record_file(args.runfile)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    return run_exit_code(record)


def run_exit_code(record: dict) -> int:
    s = record["summary"]
    if s["errors"] or s["skipped"]:
        return 2
    return 1 if any(r["issues"]["warnings"] for r in record["programs"]) else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="batch_studio.py", description="Serve Batch Studio.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--data-dir", default=None, help="folder for settings, runs and schedules")
    sub = parser.add_subparsers(dest="command")
    serve_p = sub.add_parser("serve", help="serve the app (default)")
    for target in (parser, serve_p):
        target.add_argument("--port", type=int, default=None, help=f"default: first free in {START_PORT}-{END_PORT}")
        target.add_argument("--host", default="127.0.0.1")
        target.add_argument("--no-open", action="store_true", help="do not open a browser")
        target.add_argument("--root", action="append", default=[], help="study folder to allow; repeatable")
        target.add_argument("--allow-remote", action="store_true", help="accept API calls from other machines")
        target.add_argument("--no-scheduler", action="store_true", help="do not fire schedules")
    check_p = sub.add_parser("check", help="environment and configuration check")
    check_p.add_argument("--root", default=None)
    plan_p = sub.add_parser("plan", help="print the run order")
    plan_p.add_argument("--root", required=True)
    plan_p.add_argument("--json", action="store_true")
    run_p = sub.add_parser("run", help="run a batch headless")
    run_p.add_argument("--root")
    run_p.add_argument("--schedule")
    run_p.add_argument("--classes", default="")
    run_p.add_argument("--programs", default="")
    run_p.add_argument("--mode", choices=sorted(runner.MODES), default="sequential")
    run_p.add_argument("--workers", type=int, default=2)
    run_p.add_argument("--policy", choices=sorted(runner.POLICIES), default="skip-dependents")
    worker_p = sub.add_parser("run-worker", help="execute a prepared run record (used by the R edition)")
    worker_p.add_argument("runfile")
    return parser


def main(argv=None) -> int:
    global ALLOW_REMOTE
    if sys.version_info < MIN_PYTHON:
        print(f"{APP_NAME} needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+", file=sys.stderr)
        return 2
    args = build_parser().parse_args(sys.argv[1:] if argv is None else list(argv))
    try:
        store.configure(store.resolve_data_dir(args.data_dir))
    except OSError as exc:
        print(f"ERROR: cannot create the data folder - {exc}", file=sys.stderr)
        return 2
    if args.command == "check":
        return cmd_check(args)
    if args.command == "plan":
        return cmd_plan(args)
    if args.command == "run-worker":
        return cmd_run_worker(args)
    if args.command == "run":
        if not args.schedule and not args.root:
            print("ERROR: run needs --root or --schedule", file=sys.stderr)
            return 3
        return cmd_run(args)
    missing = check_layout()
    if missing:
        print("ERROR: missing app files: " + ", ".join(missing), file=sys.stderr)
        return 2
    for root in args.root:
        allow_root(root)
    ALLOW_REMOTE = bool(args.allow_remote)
    port = select_port(args.host, args.port)
    if port is None:
        return 2
    return serve(args.host, port, not args.no_open, not args.no_scheduler)


if __name__ == "__main__":
    raise SystemExit(main())
