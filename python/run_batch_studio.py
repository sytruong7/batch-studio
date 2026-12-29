#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) launcher - the twin of the R edition's run_batch_studio.R.

    python run_batch_studio.py                        first free port 8840-8859, opens the browser
    python run_batch_studio.py --port 8850 --no-open
    python run_batch_studio.py --root /studies/xyz101 pre-allow a study folder; repeatable
    python run_batch_studio.py --server-roots /studies:/shared   only these folders (shared servers)
    python run_batch_studio.py --data-dir D:/bs_data
    python run_batch_studio.py --no-scheduler
    python run_batch_studio.py --check
    python bs_cli.py check|plan|run ...               headless

The port range is the R edition's, so a desktop user who switches editions on
the same port keeps the browser's localStorage (theme).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import webbrowser

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from batchstudio import config, scheduler, store, web  # noqa: E402

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def usage() -> None:
    print("usage: run_batch_studio.py [--port PORT] [--host HOST] [--no-open] [--root DIR]...\n"
          "                           [--server-roots DIRS] [--data-dir DIR]\n"
          "                           [--no-scheduler] [--check]")


def parse(args):
    opts = {"port": None, "host": "127.0.0.1", "open": True, "roots": [], "server_roots": None,
            "engine": None, "data_dir": None, "scheduler": True, "check": False}
    i = 0

    def need():
        if i + 1 >= len(args):
            usage()
            sys.exit(2)
        return args[i + 1]

    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            usage()
            sys.exit(0)
        elif a == "--port":
            value = need()
            try:
                port = int(value)
                if not 1 <= port <= 65535:
                    raise ValueError
                opts["port"] = port
            except ValueError:
                usage()
                print(f"error: argument --port: invalid int value: '{value}'")
                sys.exit(2)
            i += 1
        elif a == "--host":
            opts["host"] = need()
            i += 1
        elif a == "--no-open":
            opts["open"] = False
        elif a == "--root":
            opts["roots"].append(need())
            i += 1
        elif a == "--server-roots":
            opts["server_roots"] = need()
            i += 1
        elif a == "--engine":
            opts["engine"] = need()
            i += 1
        elif a == "--data-dir":
            opts["data_dir"] = need()
            i += 1
        elif a == "--no-scheduler":
            opts["scheduler"] = False
        elif a == "--check":
            opts["check"] = True
        else:
            usage()
            print(f"error: unrecognized argument {a}")
            sys.exit(2)
        i += 1
    return opts


def select_port(host: str, wanted):
    """An explicit --port is used or refused, never swapped; the default scans."""
    if wanted is not None:
        if wanted == 0 or web.port_available(host, wanted):
            return wanted
        print(f"ERROR: port {wanted} is already in use.", file=sys.stderr)
        return None
    for port in range(config.START_PORT, config.END_PORT + 1):
        if web.port_available(host, port):
            return port
        print(f"Port {port} is in use. Checking the next available port.")
    print(f"ERROR: all ports {config.START_PORT}-{config.END_PORT} are in use. Pass --port.", file=sys.stderr)
    return None


def open_default_browser(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
        reason = "the system did not accept the browser launch request"
    except webbrowser.Error as exc:
        reason = str(exc)
    print(f"WARNING: could not open a browser ({reason}). Open {url} manually.", file=sys.stderr)


def main(args=None) -> int:
    opts = parse(sys.argv[1:] if args is None else list(args))
    if opts["check"]:
        return subprocess.call([sys.executable, os.path.join(APP_DIR, "tools", "check_env.py")])
    overrides = {"scheduler": opts["scheduler"]}
    if opts["data_dir"] is not None:
        overrides["data_dir"] = opts["data_dir"]
    if opts["server_roots"] is not None:
        overrides["server_roots"] = opts["server_roots"]
    if opts["roots"]:
        overrides["roots"] = opts["roots"]
    try:
        cfg = config.load_config(overrides, app_dir=APP_DIR)
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    cfg["guard"] = "local" if opts["host"] in LOOPBACK else "origin"
    cfg["exit_stops_server"] = opts["host"] in LOOPBACK
    if opts["engine"] is not None or os.environ.get("BATCH_STUDIO_ENGINE"):
        print("Note: --engine / BATCH_STUDIO_ENGINE is ignored; the Python edition is its own engine.")
    port = select_port(opts["host"], opts["port"])
    if port is None:
        return 2
    ctx = config.Context(cfg)
    if cfg["dropped_roots"]:
        config.log("server roots not found and ignored: ", ", ".join(cfg["dropped_roots"]), ctx=ctx)
    try:
        server = web.create_server(ctx, opts["host"], port)
    except OSError as exc:
        print(f"ERROR: could not serve on {opts['host']}:{port} - {exc}", file=sys.stderr)
        return 2
    port = server.server_address[1]
    host_label = "localhost" if opts["host"] in ("127.0.0.1", "0.0.0.0") else opts["host"]
    url = f"http://{host_label}:{port}/"
    print(f"\nStarting {config.DISPLAY_NAME} {config.VERSION} (Python edition)...")
    print(f"User data folder: {cfg['data_dir']}")
    print(f"SAS command: {store.load_settings()['sasExecutable']}")
    if cfg["server_roots"]:
        print("Server roots: " + ", ".join(cfg["server_roots"]))
    elif opts["host"] not in LOOPBACK:
        print("WARNING: serving beyond this computer without --server-roots: every folder is reachable.")
    print(f"\n    {url}\n\nPress Ctrl+C to stop.\n", flush=True)
    if cfg["scheduler"]:
        ctx.scheduler = scheduler.Scheduler(ctx)
        ctx.scheduler.start()
    if opts["open"]:
        threading.Timer(0.4, open_default_browser, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if ctx.scheduler is not None:
            ctx.scheduler.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
