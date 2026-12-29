# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - configuration, interpreter detection, app log.

R: R/config.R. Every setting comes from a launcher flag, then an environment
variable, then a default:

    flag                env var                      default
    --data-dir          BATCH_STUDIO_DATA_DIR        per-user OS folder "Batch Studio"
    --server-roots      BATCH_STUDIO_SERVER_ROOTS    none (desktop: any folder)
    --root (repeat)     BATCH_STUDIO_ROOTS           none (pre-allowed study folders)
                        BATCH_STUDIO_SAS_CMD         settings.json sasExecutable
                        BATCH_STUDIO_USERS           none = everyone
                        BATCH_STUDIO_ADMINS          none = everyone may change Settings
    --no-scheduler      BATCH_STUDIO_SCHEDULER       TRUE
                        BATCH_STUDIO_PYTHON          this interpreter (workers, OS commands)
                        BATCH_STUDIO_LOG_FILE        none
                        BATCH_STUDIO_USER_HEADER     none (trusted identity header behind a proxy)
"""

from __future__ import annotations

import glob
import ntpath
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from . import util

APP_NAME = "Batch Studio"
DISPLAY_NAME = "Batch Studio"
TAGLINE = "Batch Execution for SAS, R and Python"
VERSION = "0.3.1"
DISPLAY_VERSION = "Beta 0.3.1"
BUILD_DATE = "2026-12-29"
EDITION = "python"
ENGINE = "python"
START_PORT = 8840
END_PORT = 8859

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def opt(name: str, default: Any = None) -> Any:
    value = os.environ.get("BATCH_STUDIO_" + name.upper(), "")
    return value if value else default


def flag(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower()
    if v in ("1", "true", "yes", "on", "t", "y"):
        return True
    if v in ("0", "false", "no", "off", "f", "n"):
        return False
    return default


def split_list(value: Any, sep: str = ",") -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value]
    return [p.strip() for p in str(value).split(sep) if p.strip()]


def split_paths(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    parts = re.split("[\n" + re.escape(os.pathsep) + "]", str(value))
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# Interpreters (Settings: R and Python executables, default options)
# ---------------------------------------------------------------------------

_VERSIONS: Dict[str, str] = {}
_VERSIONS_LOCK = threading.Lock()


def _quote_spaces(path: str) -> str:
    return f'"{path}"' if re.search(r"\s", path) else path


def _unquote(exe: str) -> str:
    m = re.match(r'^"(.*)"$', exe or "")
    return m.group(1) if m else (exe or "")


def compare_version(a: str, b: str) -> int:
    pa = [int(x) for x in re.split(r"[.-]", a) if x.isdigit()]
    pb = [int(x) for x in re.split(r"[.-]", b) if x.isdigit()]
    for i in range(max(len(pa), len(pb))):
        x = pa[i] if i < len(pa) else -1
        y = pb[i] if i < len(pb) else -1
        if x != y:
            return 1 if x > y else -1
    return 0


def _probe(exe: str, pattern: str) -> str:
    exe = _unquote(exe)
    if not exe:
        return ""
    key = pattern + "|" + exe
    with _VERSIONS_LOCK:
        if key in _VERSIONS:
            return _VERSIONS[key]
    version = ""
    try:
        kwargs = {}
        if util.IS_WINDOWS:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run([exe, "--version"], capture_output=True, timeout=5, stdin=subprocess.DEVNULL, **kwargs)
        text = (result.stdout or b"").decode("utf-8", "replace") + "\n" + (result.stderr or b"").decode("utf-8", "replace")
        m = re.search(pattern, text)
        version = m.group(1) if m else ""
    except (OSError, subprocess.SubprocessError, ValueError):
        version = ""
    with _VERSIONS_LOCK:
        _VERSIONS[key] = version
    return version


def clear_version_cache() -> None:
    with _VERSIONS_LOCK:
        _VERSIONS.clear()


def detect_python(*, windows=util.IS_WINDOWS, which=shutil.which, run=subprocess.run) -> str:
    def usable(path):
        return bool(path) and (not windows or "/microsoft/windowsapps/" not in path.replace("\\", "/").lower())

    for name in ("python3", "python"):
        path = which(name)
        if usable(path):
            return _quote_spaces(path)
    if not windows:
        return "python3"

    launcher = which("py")
    if launcher:
        try:
            result = run([launcher, "-3", "-c", "import sys; print(sys.executable)"], capture_output=True,
                         timeout=5, text=True, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            path = next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")
            if result.returncode == 0 and usable(path):
                return _quote_spaces(path)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    return _quote_spaces(sys.executable)


def python_version(exe: str) -> str:
    return _probe(exe, r"Python ([0-9]+\.[0-9]+(?:\.[0-9]+)?)")


def default_python_options(version: str) -> str:
    if not version:
        return "-u -W always -X tracemalloc=25"
    if compare_version(version, "3.7") >= 0:
        return "-u -X dev -W always -X tracemalloc=25"
    if compare_version(version, "3.4") >= 0:
        return "-u -W always -X tracemalloc=25"
    return "-u -W always"


def python_info() -> dict:
    detected = detect_python()
    path = _unquote(detected)
    version = python_version(path)
    return {"python": detected, "found": os.path.exists(path), "version": version,
            "defaultOptions": default_python_options(version)}


def detect_rscript(*, windows=util.IS_WINDOWS, which=shutil.which, glob_paths=glob.glob, env=None) -> str:
    path = which("Rscript")
    if not path and windows:
        env = os.environ if env is None else env
        program_files = env.get("ProgramFiles") or r"C:\Program Files"
        roots = [ntpath.join(program_files, "R")]
        if env.get("LOCALAPPDATA"):
            roots.append(ntpath.join(env["LOCALAPPDATA"], "Programs", "R"))
        found = [p for root in roots for p in glob_paths(ntpath.join(root, "R-*", "bin", "Rscript.exe"))]

        def version(executable):
            folder = ntpath.basename(ntpath.dirname(ntpath.dirname(executable)))
            return tuple(int(part) for part in re.findall(r"\d+", folder))

        path = max(found, key=version, default=None)
    return _quote_spaces(path or "Rscript")


def rscript_version(exe: str) -> str:
    return _probe(exe, r"version ([0-9]+\.[0-9]+(?:\.[0-9]+)?)")


def default_r_options(version: str) -> str:
    if version and compare_version(version, "4.0") >= 0:
        return "--verbose --no-echo"
    return "--verbose --slave"


def r_info(executable: Optional[str] = None) -> dict:
    from . import store
    if executable is None:
        executable = store.load_settings()["rExecutable"]
    command = util.split_command(executable)
    exe = _unquote(command[0]) if command else ""
    configured_version = rscript_version(exe)
    detected = detect_rscript()
    path = _unquote(detected)
    found = os.path.exists(path)
    on_path = shutil.which("Rscript") or ""
    home = os.path.dirname(os.path.dirname(os.path.abspath(path))) if found else ""
    detected_version = rscript_version(path) if found else ""
    return {"home": home, "rscript": detected, "found": found, "onPath": on_path,
            "version": f"R version {detected_version}" if detected_version else "",
            "rscriptVersion": configured_version, "defaultOptions": default_r_options(configured_version)}


# ---------------------------------------------------------------------------
# Configuration and the per-process context
# ---------------------------------------------------------------------------

def load_config(overrides: Optional[dict] = None, app_dir: str = APP_DIR) -> dict:
    overrides = overrides or {}

    def get(name: str, default: Any = None) -> Any:
        if overrides.get(name) is not None:
            return overrides[name]
        return opt(name, default)

    from . import store
    roots_raw = split_paths(get("server_roots", None))
    roots, dropped = [], []
    for root in roots_raw:
        full = os.path.normpath(os.path.abspath(util.expanduser(root)))
        if os.path.isdir(full):
            roots.append(full)
        else:
            dropped.append(root)
    return {
        "app_dir": app_dir,
        "engine": ENGINE,
        "python": str(get("python", util.python_exe())),
        "data_dir": store.resolve_data_dir(get("data_dir", None)),
        "server_roots": roots,
        "dropped_roots": dropped,
        "roots": [os.path.normpath(os.path.abspath(util.expanduser(r))) for r in split_paths(get("roots", None))],
        "sas_cmd": str(get("sas_cmd", "") or ""),
        "users": split_list(get("users", None)),
        "admins": split_list(get("admins", None)),
        "scheduler": flag(get("scheduler", True), True),
        "log_file": str(get("log_file", "") or ""),
        "allowed_hosts": [h.lower() for h in split_list(get("allowed_hosts", None))],
        "guard": str(get("guard", "") or ""),
        "user_header": str(get("user_header", "") or ""),
        "cancel_backstop": flag(get("cancel_backstop", True), True),
    }


_LOG_FILE: Optional[str] = None
_LOG_LOCK = threading.Lock()


def log(*parts: Any, ctx: Any = None) -> str:
    """R: bs_log - "[YYYY-MM-DD HH:MM:SS] message" to stderr and the optional log file."""
    line = "[" + time.strftime("%Y-%m-%d %H:%M:%S") + "] " + "".join(str(p) for p in parts)
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    path = ctx.cfg.get("log_file") if ctx is not None else (_LOG_FILE if _LOG_FILE is not None else opt("log_file", ""))
    if path:
        try:
            with _LOG_LOCK, open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
    return line


class Context:
    """The shared state of one Python process (R: bs_context): allowed roots,
    scanned studies, the scheduler, launched workers."""

    def __init__(self, cfg: dict):
        from . import store
        global _LOG_FILE
        self.cfg = cfg
        self.allowed_roots: List[str] = []
        self.studies: Dict[str, dict] = {}
        self.engine = ENGINE
        self.clock = util.now_local
        self.scheduler = None
        self.workers: Dict[str, Any] = {}
        self.lock = threading.RLock()
        self.scan_progress: Dict[str, dict] = {}
        self.server = None
        store.configure(cfg["data_dir"])
        if cfg.get("log_file"):
            _LOG_FILE = cfg["log_file"]
        if cfg.get("sas_cmd"):
            os.environ["BATCH_STUDIO_SAS_CMD"] = cfg["sas_cmd"]
        from . import study
        for root in cfg.get("roots", []):
            study.allow_root(self, root)
