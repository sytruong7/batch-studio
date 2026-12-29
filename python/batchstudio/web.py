# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - the web application.

R: app.R + R/exit.R. One WSGI callable serves www/ and answers /api/*:

    python run_batch_studio.py            local threaded server (wsgiref)
    batchstudio.web:make_app(ctx)             any WSGI host (Posit Connect, waitress, gunicorn)

Nothing is cached (a tool people edit; a 304 on a changed stylesheet reads as a
broken edit). Identity comes from Posit Connect's credentials header or a
configured trusted proxy header, else the OS account.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import socketserver
import sys
import threading
import time
from typing import Callable, Optional
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from . import api, config, study

CONTENT_TYPES = {
    ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8",
    ".json": "application/json", ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json",
    ".sas": "text/plain", ".md": "text/markdown; charset=utf-8", ".png": "image/png", ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8", ".woff2": "font/woff2", ".woff": "font/woff", ".map": "application/json",
}
SCAN_PROGRESS_TTL = 60


def identity(environ: dict, ctx) -> Optional[str]:
    """The server-provided user, or None (then the OS account is used)."""
    header = (ctx.cfg.get("user_header") or "").strip()
    on_connect = os.environ.get("RSTUDIO_PRODUCT", "").upper() == "CONNECT"
    if on_connect or header.lower() == "rstudio-connect-credentials":
        raw = environ.get("HTTP_RSTUDIO_CONNECT_CREDENTIALS")
        if raw:
            try:
                user = json.loads(raw).get("user")
            except (ValueError, AttributeError):
                user = None
            if isinstance(user, str) and user:
                return user
    if header and header.lower() != "rstudio-connect-credentials":
        value = environ.get("HTTP_" + header.upper().replace("-", "_"), "")
        if value.strip():
            return value.strip()
    return None


LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
AUTHORITY = re.compile(r"(\[[a-f0-9:.]+\]|[a-z0-9._-]+)(?::[0-9]+)?")


def _host_name(netloc: str) -> str:
    match = AUTHORITY.fullmatch(netloc)
    return match[1].strip("[]") if match else ""


def request_allowed(environ: dict, cfg: dict) -> bool:
    guard = cfg.get("guard")
    names = set(cfg.get("allowed_hosts") or [])
    if not guard and not names:
        return True
    # Browsers name the reason for a page load: another site is trying to show the app in a frame.
    if (environ.get("HTTP_SEC_FETCH_SITE") == "cross-site"
            and environ.get("HTTP_SEC_FETCH_DEST") in {"iframe", "frame", "embed", "object"}):
        return False
    host = (environ.get("HTTP_HOST") or "").strip().lower()
    if (guard == "local" or names) and _host_name(host) not in LOOPBACK_NAMES | names:
        return False
    origin = (environ.get("HTTP_ORIGIN") or "").strip().lower()
    if not origin:
        return True
    scheme, _, netloc = origin.partition("://")
    origin_host = _host_name(netloc)
    return scheme in {"http", "https"} and bool(origin_host) and (netloc == host or origin_host in names)


def _respond(start_response, status: int, body: bytes, content_type: str, extra=None, head: bool = False):
    reason = {200: "OK", 201: "Created", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
              405: "Method Not Allowed", 409: "Conflict", 415: "Unsupported Media Type",
              500: "Internal Server Error"}.get(status, "OK")
    headers = [("Content-Type", content_type), ("Content-Length", str(len(body))),
               ("Cache-Control", "no-store, must-revalidate"),
               ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin")]
    headers += list(extra or [])
    start_response(f"{status} {reason}", headers)
    return [b"" if head else body]


def _static(environ, start_response, www: str):
    method = environ["REQUEST_METHOD"]
    if method not in ("GET", "HEAD"):
        return _respond(start_response, 405, b"method not allowed", "text/plain; charset=utf-8")
    path = environ.get("PATH_INFO") or "/"
    rel = path.lstrip("/") or "index.html"
    if rel.endswith("/"):
        rel += "index.html"
    full = os.path.realpath(os.path.join(www, *[p for p in rel.split("/") if p not in ("", ".")]))
    base = os.path.realpath(www)
    if not (full == base or full.startswith(base + os.sep)) or not os.path.isfile(full):
        return _respond(start_response, 404, b"not found", "text/plain; charset=utf-8", head=method == "HEAD")
    ext = os.path.splitext(full)[1].lower()
    ctype = CONTENT_TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
    with open(full, "rb") as handle:
        data = handle.read()
    return _respond(start_response, 200, data, ctype, head=method == "HEAD")


def make_app(ctx, on_exit: Optional[Callable[[], None]] = None):
    www = os.path.join(ctx.cfg["app_dir"], "www")

    def scan_progress_recorder(token: str):
        def record(done, total, logs_done=None, logs_total=None):
            message = {"done": int(done), "total": int(total)}
            if logs_total is not None:
                message["logsDone"] = int(logs_done if logs_done is not None else 0)
                message["logsTotal"] = int(logs_total)
            ctx.scan_progress[token] = {"message": message, "at": time.time()}
        return record

    def application(environ, send_headers):
        def start_response(status, headers):
            if ctx.cfg.get("guard") == "local":
                headers.append(("X-Frame-Options", "SAMEORIGIN"))
            return send_headers(status, headers)

        method = environ["REQUEST_METHOD"].upper()
        path = environ.get("PATH_INFO") or "/"
        if not request_allowed(environ, ctx.cfg):
            return _respond(start_response, 403, b'{"ok": false, "error": "request from another site refused"}',
                            "application/json; charset=utf-8", head=method == "HEAD")
        if not (path == "/api" or path.startswith("/api/")):
            return _static(environ, start_response, www)
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        media_type = (environ.get("CONTENT_TYPE") or "").partition(";")[0].strip().lower()
        if raw and path.startswith("/api/") and method in ("POST", "PUT", "DELETE") and media_type != "application/json":
            return _respond(start_response, 415, b'{"ok": false, "error": "send JSON (Content-Type: application/json)"}',
                            "application/json; charset=utf-8")
        try:
            body_text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            payload = json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"}).encode("utf-8")
            return _respond(start_response, 400, payload, "application/json; charset=utf-8")
        user = identity(environ, ctx)
        if (method, path.rstrip("/")) == ("POST", "/api/exit"):
            return _exit(ctx, start_response, user, on_exit)
        token = environ.get("HTTP_X_BS_SCAN_ID", "")
        progress = scan_progress_recorder(token) if token and path.rstrip("/") == "/api/scan" else None
        qs = environ.get("QUERY_STRING", "")
        try:
            reply = api.handle_request(ctx, method, path + ("?" + qs if qs else ""), body_text, user, progress=progress)
        finally:
            if token:
                entry = ctx.scan_progress.get(token)
                if entry is not None:
                    entry["at"] = time.time()
            now = time.time()
            for key in [k for k, v in list(ctx.scan_progress.items()) if now - v["at"] > SCAN_PROGRESS_TTL]:
                ctx.scan_progress.pop(key, None)
        status = reply["status"]
        if "text" in reply:
            extra = []
            if reply.get("filename"):
                extra.append(("Content-Disposition", f'attachment; filename="{reply["filename"]}"'))
            return _respond(start_response, status, reply["text"].encode("utf-8"),
                            reply.get("contentType") or api.TEXT_TYPE, extra)
        body = json.dumps(reply["json"], ensure_ascii=False).encode("utf-8")
        return _respond(start_response, status, body, "application/json; charset=utf-8")

    return application


def _exit(ctx, start_response, user, on_exit):
    """Reply first, then stop a local launch; a hosted server only ends the page."""
    who = study.whoami(ctx, user)["id"]
    config.log(f"exit requested: {who}", ctx=ctx)
    stop = bool(ctx.cfg.get("exit_stops_server")) and on_exit is not None
    body = json.dumps({"stopped": stop}).encode("utf-8")
    if stop:
        timer = threading.Timer(0.3, on_exit)
        timer.daemon = True
        timer.start()
    return _respond(start_response, 200, body, "application/json; charset=utf-8")


# ---------------------------------------------------------------------------
# The local server
# ---------------------------------------------------------------------------

class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        status = str(args[1]) if len(args) > 1 else ""
        if status.startswith(("4", "5")) and "/api/" not in self.requestline:
            sys.stderr.write(f"  {self.requestline}  ->  {status}\n")


class ThreadingServer(socketserver.ThreadingMixIn, WSGIServer):
    """Threaded, so a long scan cannot block the page or progress polling."""
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port that is in use.
    allow_reuse_address = os.name != "nt"


class ThreadingServer6(ThreadingServer):
    address_family = socket.AF_INET6


def create_server(ctx, host: str, port: int):
    server_class = ThreadingServer6 if ":" in host else ThreadingServer
    holder = {}

    def stop():
        server = holder.get("server")
        if server is not None:
            threading.Thread(target=server.shutdown, daemon=True).start()

    server = make_server(host, port, make_app(ctx, on_exit=stop), server_class=server_class,
                         handler_class=QuietHandler)
    holder["server"] = server
    ctx.server = server
    return server


def port_available(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
        return True
    except OSError:
        return False
