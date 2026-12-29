# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - persistence.

R: R/store.R. Per-user data folder, settings, recent studies, study-level
config, atomic JSON writes. Same files and shapes as the R edition, so both
editions can share one data folder.
"""

from __future__ import annotations

import copy
import hashlib
import math
import ntpath
import os
import posixpath
import sys
import time
from typing import Any, Dict, List, Optional

from . import config, jsonio, util

APP_NAME = "Batch Studio"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "sasExecutable": "sas",
    "sasOptions": "",
    "rExecutable": "Rscript",
    "rOptions": None,
    "rTrace": True,
    "pythonExecutable": "python3",
    "pythonOptions": None,
    "pythonTrace": True,
    "maxWorkers": 2,
    "classMap": {},
    "qcPrefixes": ["v_", "qc_"],
    "setupNames": ["setup.sas", "autoexec.sas"],
    "timeoutMinutes": 0,
}

DATA_DIR: Optional[str] = None


def default_data_dir(sysname: Optional[str] = None, env: Optional[dict] = None, home: Optional[str] = None) -> str:
    sysname = (sysname or sys.platform).lower()
    env = os.environ if env is None else env
    home = os.path.expanduser("~") if home is None else home
    if sysname.startswith("win"):
        base = str(env.get("LOCALAPPDATA") or "").strip()
        root = base if base else os.path.join(home, "AppData", "Local")
    elif sysname in ("darwin", "macos"):
        root = os.path.join(home, "Library", "Application Support")
    else:
        xdg = str(env.get("XDG_DATA_HOME") or "").strip()
        root = xdg if xdg and xdg.startswith("/") else os.path.join(home, ".local", "share")
    return os.path.join(root, APP_NAME)


def resolve_data_dir(cli_value: Optional[str] = None, env: Optional[dict] = None) -> str:
    """--data-dir wins, then BATCH_STUDIO_DATA_DIR, then the OS default (resolved)."""
    env = os.environ if env is None else env
    chosen = str(cli_value or "").strip()
    if not chosen:
        chosen = str(env.get("BATCH_STUDIO_DATA_DIR") or "").strip()
    path = os.path.expanduser(chosen) if chosen else default_data_dir(env=env)
    return os.path.realpath(os.path.abspath(path))


def configure(path: str) -> str:
    global DATA_DIR
    os.makedirs(path, exist_ok=True)
    if not os.path.isdir(path):
        raise OSError(f"cannot create the data folder {path}")
    DATA_DIR = path
    return path


def data_dir() -> str:
    if DATA_DIR is None:
        configure(resolve_data_dir())
    return DATA_DIR


def study_hash(root: str, windows: Optional[bool] = None) -> str:
    """sha1(normcase(abspath(root)))[:10] - byte-identical to both editions."""
    windows = util.IS_WINDOWS if windows is None else windows
    mod = ntpath if windows else posixpath
    root = str(root)
    if windows and not util.IS_WINDOWS and not ntpath.isabs(root):
        root = os.getcwd().replace("/", "\\") + "\\" + root
    norm = mod.normcase(mod.abspath(root) if (windows == util.IS_WINDOWS) else mod.normpath(root))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]


def write_json(path: str, payload: Any) -> str:
    return jsonio.write_json_atomic(path, payload, pretty=True)


READ_ATTEMPTS = 10


def read_json(path: str, default: Any) -> Any:
    """Missing or busy -> default. Not JSON -> renamed *.corrupt-<ts>, default returned."""
    # On Windows another process may be replacing the file: busy or half written is not corrupt, so try again.
    for attempt in range(READ_ATTEMPTS):
        if not os.path.isfile(path):
            return default
        try:
            out = jsonio.from_json(jsonio.read_text(path))
            break
        except (OSError, ValueError) as exc:
            failure = exc
            if attempt < READ_ATTEMPTS - 1:
                time.sleep(0.05)
    else:
        if isinstance(failure, ValueError):
            try:
                os.rename(path, f"{path}.corrupt-{int(time.time())}")
            except OSError:
                pass
        return default
    if out is None:
        return default
    return out


# ---------------------------------------------------------------------------
# Settings and recent studies
# ---------------------------------------------------------------------------

def load_settings() -> Dict[str, Any]:
    stored = read_json(os.path.join(data_dir(), "settings.json"), {})
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if isinstance(stored, dict):
        for k, v in stored.items():
            if k in DEFAULT_SETTINGS:
                settings[k] = v
    if settings["rExecutable"] in ("", "Rscript"):
        settings["rExecutable"] = config.detect_rscript()
    if settings["pythonExecutable"] in ("", "python3"):
        settings["pythonExecutable"] = config.detect_python()
    env_cmd = os.environ.get("BATCH_STUDIO_SAS_CMD", "").strip()
    if env_cmd:
        settings["sasExecutable"] = env_cmd
    for lang in ("r", "python"):
        cmd = os.environ.get(f"BATCH_STUDIO_{lang.upper()}_CMD", "").strip()
        if cmd:
            settings[f"{lang}Executable"] = cmd
    r_opts = settings["rOptions"]
    if r_opts is None or not str(r_opts).strip() or r_opts == "--verbose --slave":
        command = util.split_command(settings["rExecutable"])
        exe = config._unquote(command[0]) if command else ""
        settings["rOptions"] = config.default_r_options(config.rscript_version(exe))
    py_opts = settings["pythonOptions"]
    if py_opts is None or not str(py_opts).strip():
        command = util.split_command(settings["pythonExecutable"])
        exe = config._unquote(command[0]) if command else ""
        settings["pythonOptions"] = config.default_python_options(config.python_version(exe))
    return settings


def timeout_number(value: Any) -> float:
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError
        number = float(value) if isinstance(value, str) else value
        if math.isfinite(number) and number >= 0:
            return number
    except (ValueError, OverflowError):
        pass
    raise ValueError("Timeout must be 0 or more minutes")


def save_settings(values: Any) -> Dict[str, Any]:
    settings = load_settings()
    if isinstance(values, dict):
        for k, value in values.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "timeoutMinutes":
                value = timeout_number(value)
            elif k in ("sasExecutable", "rExecutable", "pythonExecutable", "sasOptions"):
                if not isinstance(value, str):
                    raise ValueError(f"{k} must be text")
            elif k in ("rOptions", "pythonOptions"):
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"{k} must be text")
                if value is None or not value.strip():
                    value = None
            elif k == "setupNames":
                if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
                    raise ValueError("setupNames must be a list of text")
            elif k == "maxWorkers":
                value = max(1, min(16, util.py_int(value)))
            settings[k] = value
    write_json(os.path.join(data_dir(), "settings.json"), settings)
    return settings


def recent_studies() -> List[Dict[str, Any]]:
    rows = read_json(os.path.join(data_dir(), "studies.json"), [])
    return rows if isinstance(rows, list) else []


def forget_study(root: str) -> List[Dict[str, Any]]:
    """Take one study off the recent list; its files stay."""
    rows = [r for r in recent_studies() if not (isinstance(r, dict) and r.get("root") == root)]
    write_json(os.path.join(data_dir(), "studies.json"), rows)
    return rows


def study_name(root: str) -> str:
    rows = [r for r in recent_studies() if isinstance(r, dict) and r.get("root") == root]
    name = util.clean_batch_name(rows[0].get("name")) if rows else ""
    return name if name else util.path_name(root)


def remember_study(root: str, name: Any = "") -> None:
    name = util.clean_batch_name(name)
    if not name:
        name = study_name(root)
    rows = [r for r in recent_studies() if not (isinstance(r, dict) and r.get("root") == root)]
    rows.insert(0, {"root": root, "name": name, "lastOpened": util.strftime_local()})
    write_json(os.path.join(data_dir(), "studies.json"), rows[:20])


# ---------------------------------------------------------------------------
# Study-level files (.batchstudio/ inside the study, shared by the team)
# ---------------------------------------------------------------------------

LANGUAGES = ("sas", "r", "python")


def study_file(root: str, name: str) -> str:
    return os.path.join(root, ".batchstudio", name)


def valid_language(lang: Any) -> bool:
    return isinstance(lang, str) and lang in LANGUAGES


def study_language(root: str) -> str:
    data = read_json(study_file(root, "language.json"), {})
    lang = data.get("language") if isinstance(data, dict) else None
    return lang if valid_language(lang) else "sas"


def save_study_language(root: str, lang: Any) -> str:
    if not valid_language(lang):
        raise ValueError("language must be sas, r or python")
    write_json(study_file(root, "language.json"), {"language": lang})
    return lang


def load_study_map(root: str, name: str) -> Dict[str, str]:
    """classes.json / status.json: {"program.sas": "value"} with lower-case keys."""
    data = read_json(study_file(root, name), {})
    if not isinstance(data, dict) or not data:
        return {}
    return {str(k).lower(): util.py_str(v) for k, v in data.items()}


def runs_dir(root: str) -> str:
    return os.path.join(data_dir(), "runs", study_hash(root))


def schedules_file(root: str) -> str:
    return os.path.join(data_dir(), "schedules", f"{study_hash(root)}.json")
