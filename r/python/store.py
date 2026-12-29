# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - persistence: per-user data folder, settings, recent studies,
study-level config, atomic JSON writes.

default_data_dir / resolve_data_dir follow Migrate Studio's migrate_studio.py
(~87, ~106) so both tools keep their files in the same kind of place.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

APP_NAME = "Batch Studio"
DATA_DIR_ENV = "BATCH_STUDIO_DATA_DIR"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "sasExecutable": "sas",
    "sasOptions": "",
    "maxWorkers": 2,
    "classMap": {},
    "qcPrefixes": ["v_", "qc_"],
    "setupNames": ["setup.sas", "autoexec.sas"],
    "timeoutMinutes": 0,
}
OPTIONAL_COMMAND_SETTINGS = {"rExecutable", "rOptions", "pythonExecutable", "pythonOptions"}

DATA_DIR: Optional[Path] = None
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def default_data_dir(platform: Optional[str] = None, env: Optional[dict] = None,
                     home: Optional[Path] = None) -> Path:
    """Per-user, per-OS folder for the files Batch Studio writes."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    if platform.startswith("win"):
        base = str(env.get("LOCALAPPDATA") or "").strip()
        root = Path(base) if base else home / "AppData" / "Local"
    elif platform == "darwin":
        root = home / "Library" / "Application Support"
    else:
        xdg = str(env.get("XDG_DATA_HOME") or "").strip()
        root = Path(xdg) if xdg and PurePosixPath(xdg).is_absolute() else home / ".local" / "share"
    return root / APP_NAME


def resolve_data_dir(cli_value: Optional[str] = None, env: Optional[dict] = None) -> Path:
    """--data-dir wins, then BATCH_STUDIO_DATA_DIR, then the OS default."""
    env = os.environ if env is None else env
    chosen = str(cli_value or env.get(DATA_DIR_ENV) or "").strip()
    path = Path(chosen).expanduser() if chosen else default_data_dir(env=env)
    return path.resolve()


def configure(path: os.PathLike) -> Path:
    global DATA_DIR
    DATA_DIR = Path(path)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def data_dir() -> Path:
    if DATA_DIR is None:
        configure(resolve_data_dir())
    return DATA_DIR


def study_hash(root: os.PathLike) -> str:
    norm = os.path.normcase(os.path.abspath(str(root)))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]


def _lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _LOCKS_GUARD:
        if key not in _LOCKS:
            _LOCKS[key] = threading.Lock()
        return _LOCKS[key]


def write_json(path: os.PathLike, payload: Any) -> Path:
    """Atomic: write name.tmp, then os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(path):
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    return path


READ_ATTEMPTS = 10


def read_json(path: os.PathLike, default: Any) -> Any:
    """Missing or busy -> default. Not JSON -> renamed *.corrupt-<ts>, default returned."""
    path = Path(path)
    # On Windows another process may be replacing the file: busy or half written is not corrupt, so try again.
    for attempt in range(READ_ATTEMPTS):
        if not path.is_file():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            failure = exc
            if attempt < READ_ATTEMPTS - 1:
                time.sleep(0.05)
    if isinstance(failure, ValueError):
        try:
            path.rename(path.with_name(f"{path.name}.corrupt-{int(time.time())}"))
        except OSError:
            pass
    return default


# ---------------------------------------------------------------------------
# Settings and recent studies
# ---------------------------------------------------------------------------

def load_settings() -> Dict[str, Any]:
    stored = read_json(data_dir() / "settings.json", {})
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(stored, dict):
        settings.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS or k in OPTIONAL_COMMAND_SETTINGS})
    env_cmd = os.environ.get("BATCH_STUDIO_SAS_CMD", "").strip()
    if env_cmd:
        settings["sasExecutable"] = env_cmd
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


def save_settings(values: Dict[str, Any]) -> Dict[str, Any]:
    settings = load_settings()
    for key, value in (values or {}).items():
        if key not in DEFAULT_SETTINGS and key not in OPTIONAL_COMMAND_SETTINGS:
            continue
        if key == "timeoutMinutes":
            value = timeout_number(value)
        elif key in ("sasExecutable", "rExecutable", "pythonExecutable", "sasOptions"):
            if not isinstance(value, str):
                raise ValueError(f"{key} must be text")
        elif key in ("rOptions", "pythonOptions"):
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{key} must be text")
            if value is None or not value.strip():
                value = None
        elif key == "setupNames":
            if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
                raise ValueError("setupNames must be a list of text")
        elif key == "maxWorkers":
            value = max(1, min(16, int(value)))
        settings[key] = value
    write_json(data_dir() / "settings.json", settings)
    return settings


def recent_studies() -> List[Dict[str, Any]]:
    rows = read_json(data_dir() / "studies.json", [])
    return rows if isinstance(rows, list) else []


def forget_study(root: str) -> List[Dict[str, Any]]:
    """Take one study off the recent list; its files stay."""
    rows = [r for r in recent_studies() if r.get("root") != root]
    write_json(data_dir() / "studies.json", rows)
    return rows


def remember_study(root: str, name: str = "") -> None:
    rows = [r for r in recent_studies() if r.get("root") != root]
    rows.insert(0, {"root": root, "name": name or Path(root).name,
                    "lastOpened": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    write_json(data_dir() / "studies.json", rows[:20])


# ---------------------------------------------------------------------------
# Study-level files (.batchstudio/ inside the study, shared by the team)
# ---------------------------------------------------------------------------

def study_file(root: os.PathLike, name: str) -> Path:
    return Path(root) / ".batchstudio" / name


def load_study_map(root: os.PathLike, name: str) -> Dict[str, str]:
    """classes.json / status.json: {"program.sas": "value"}."""
    data = read_json(study_file(root, name), {})
    return {str(k).lower(): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def runs_dir(root: os.PathLike) -> Path:
    return data_dir() / "runs" / study_hash(root)


def schedules_file(root: os.PathLike) -> Path:
    return data_dir() / "schedules" / f"{study_hash(root)}.json"
