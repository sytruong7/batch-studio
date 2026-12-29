# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - small shared helpers.

R: R/util.R. Most of that file emulated Python built-ins (os.path, ntpath,
shlex, int(), str.strip, ISO times) so the R edition could answer exactly like
the Python edition. Here those are the real built-ins; what stays are the few
rules the R code layered on top (truthiness helpers, parent/stem/suffix as the
R code computes them, time formats, child environments).
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
import shlex
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

IS_WINDOWS = os.name == "nt"


# ---------------------------------------------------------------------------
# Python values (R: bs_truthy, bs_or, bs_get, bs_py_str, bs_py_int, bs_py_float)
# ---------------------------------------------------------------------------

def truthy(x: Any) -> bool:
    return bool(x)


def py_or(a: Any, b: Any) -> Any:
    """Python `a or b`."""
    return a if a else b


def get(x: Any, key: str, default: Any = None) -> Any:
    """dict.get for values that may not be dicts."""
    if isinstance(x, dict):
        return x.get(key, default)
    return default


def has(x: Any, key: str) -> bool:
    return isinstance(x, dict) and key in x


def py_str(x: Any) -> str:
    """str(x) as Python prints a JSON scalar (None -> 'None', True -> 'True')."""
    return str(x)


def py_int(x: Any) -> int:
    """int(x), with a TypeError reported as the ValueError the API maps to 400.

    The wording is fixed (Python 3.10+'s, which the R edition reproduces) so
    replies do not change with the interpreter version; a JSON object is a
    'list' as in R."""
    if x is None or isinstance(x, (list, dict, tuple)):
        name = "NoneType" if x is None else "list"
        raise ValueError(f"int() argument must be a string, a bytes-like object or a real number, not '{name}'")
    try:
        return int(x)
    except TypeError as exc:
        raise ValueError(str(exc)) from None
    except OverflowError as exc:
        raise ValueError(str(exc)) from None


def py_float(x: Any) -> float:
    try:
        return float(x)
    except TypeError as exc:
        raise ValueError(str(exc)) from None


def squash(text: str) -> str:
    """" ".join(text.split())"""
    return " ".join(text.split())


def comma(n: int) -> str:
    return f"{int(n):,}"


def ljust(text: str, width: int) -> str:
    return text.ljust(width)


def sort_str(values: Iterable[str]) -> List[str]:
    """Code-point order (R: method = "radix")."""
    return sorted(values)


def hex_token(n: int) -> str:
    import random
    return "".join(random.choice("0123456789abcdef") for _ in range(n))


_CNTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean_batch_name(x: Any) -> str:
    """R: bs_clean_batch_name - control characters to spaces, trimmed, 80 characters."""
    if not isinstance(x, str):
        return ""
    text = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in x)
    return text.strip(" \t\r\n")[:80]


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------

def now_local() -> datetime:
    return datetime.now().astimezone()


def now_iso(dt: Optional[datetime] = None) -> str:
    """2026-10-31T09:15:00-07:00 (R: bs_now_iso)."""
    dt = dt or now_local()
    return dt.replace(microsecond=0).isoformat()


def strftime_local(epoch: Optional[float] = None) -> str:
    """time.strftime("%Y-%m-%dT%H:%M:%S%z") - no colon in the offset (R: bs_strftime_local)."""
    dt = datetime.fromtimestamp(epoch).astimezone() if epoch is not None else now_local()
    return dt.strftime("%Y-%m-%dT%H:%M:%S%z")


def iso_from_epoch(epoch: float) -> str:
    """datetime.fromtimestamp(t, tz=utc).astimezone().isoformat() (R: bs_iso_from_epoch)."""
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone().isoformat()


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def pathmod(windows: Optional[bool] = None):
    if windows is None:
        windows = IS_WINDOWS
    return ntpath if windows else posixpath


def sep(windows: Optional[bool] = None) -> str:
    return "\\" if (IS_WINDOWS if windows is None else windows) else "/"


def expanduser(p: str) -> str:
    return os.path.expanduser(p) if p.startswith("~") else p


def norm_root(root: Any) -> str:
    """R: bs_norm_root - normpath(abspath(expanduser(str(root or "").strip())))."""
    text = str(root or "").strip()
    return os.path.normpath(os.path.abspath(expanduser(text)))


def within(target: str, base: str, windows: Optional[bool] = None) -> bool:
    s = sep(windows)
    trimmed = base.rstrip("\\/" if s == "\\" else "/")
    return target == base or target.startswith(trimmed + s)


def _split_parts(p: str, windows: bool) -> List[str]:
    parts = re.split(r"[\\/]" if windows else "/", p)
    return [x for x in parts if x and x != "."]


def path_name(p: str, windows: Optional[bool] = None) -> str:
    """PurePath(p).name (R: bs_path_name)."""
    windows = IS_WINDOWS if windows is None else windows
    parts = _split_parts(p, windows)
    if not parts:
        return ""
    last = parts[-1]
    if windows and len(parts) == 1 and re.fullmatch(r"[A-Za-z]:", last):
        return ""
    return last


def path_parent(p: str, windows: Optional[bool] = None) -> str:
    """PurePath(normpath(p)).parent as str (R: bs_path_parent)."""
    windows = IS_WINDOWS if windows is None else windows
    mod = pathmod(windows)
    if windows:
        p = p.replace("/", "\\")
    x = mod.normpath(p)
    if windows:
        drive, rest = ntpath.splitdrive(x)
        root = "\\" if rest.startswith("\\") else ""
        rest = rest[len(root):]
        prefix = drive + root
        comps = rest.split("\\") if rest else []
        if len(comps) <= 1:
            return prefix if prefix else "."
        return prefix + "\\".join(comps[:-1])
    lead = re.match(r"^/+", x)
    lead = lead.group(0) if lead else ""
    comps = [c for c in x.lstrip("/").split("/") if c]
    if len(comps) <= 1:
        return lead if lead else "."
    return lead + "/".join(comps[:-1])


def path_stem(name: str) -> str:
    """R: bs_path_stem - the name without its last ".ext" (a leading dot is not an extension)."""
    i = name.rfind(".")
    if i <= 0 or i == len(name) - 1:
        return name
    return name[:i]


def path_suffix(name: str) -> str:
    i = name.rfind(".")
    if i <= 0 or i == len(name) - 1:
        return ""
    return name[i:]


def with_suffix(p: str, suffix: str, windows: Optional[bool] = None) -> str:
    """Path(p).with_suffix(suffix) (R: bs_with_suffix)."""
    windows = IS_WINDOWS if windows is None else windows
    name = path_name(p, windows)
    stem = path_stem(name)
    parent = path_parent(p, windows)
    file = stem + suffix
    if parent == "." and not p.startswith("."):
        return file
    s = sep(windows)
    return parent + file if parent.endswith(s) else parent + s + file


def path_join(*parts: str) -> str:
    return os.path.join(*parts)


def relpath(path: str, start: str) -> str:
    try:
        return os.path.relpath(path, start)
    except ValueError:          # another drive on Windows
        return path


def file_ext(name: str) -> str:
    """tools::file_ext - a trailing alphanumeric extension only."""
    m = re.search(r"\.([A-Za-z0-9]+)$", name)
    return m.group(1) if m else ""


def file_path_sans_ext(name: str) -> str:
    """tools::file_path_sans_ext."""
    return re.sub(r"\.[A-Za-z0-9]+$", "", name)


def is_file(path: Optional[str]) -> bool:
    return bool(path) and os.path.isfile(path)


def realpath(p: str) -> str:
    return os.path.realpath(os.path.abspath(p))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def shlex_split(s: str, posix: Optional[bool] = None) -> List[str]:
    if posix is None:
        posix = not IS_WINDOWS
    return shlex.split(s, posix=posix)


def shlex_quote(s: str) -> str:
    return shlex.quote(s)


def list2cmdline(args: Iterable[str]) -> str:
    return subprocess.list2cmdline(list(args))


def split_command(value: Any) -> List[str]:
    """R: bs_split_command."""
    if isinstance(value, (list, tuple)):
        return [py_str(v) for v in value]
    command = py_str(value or "sas")
    executable = command.strip()
    if len(executable) >= 2 and executable[0] in {'"', "'"} and executable[-1] == executable[0]:
        executable = executable[1:-1]
    if os.path.isfile(executable):
        return [executable]
    return shlex_split(command)


def unquote_args(args: Iterable[str]) -> List[str]:
    """On Windows, shlex (posix=False) keeps the quotes of "C:\\Program Files\\...\\sas.exe"."""
    if IS_WINDOWS:
        return [re.sub(r'^"(.*)"$', r"\1", a) for a in args]
    return list(args)


def child_env(extra: Optional[Dict[str, str]] = None, current: Optional[Dict[str, str]] = None,
              windows: Optional[bool] = None, log=None) -> Optional[Dict[str, str]]:
    """R: bs_child_env - inherit the OS block unless a child needs overrides."""
    if not extra:
        return None
    windows = IS_WINDOWS if windows is None else windows
    current = dict(os.environ if current is None else current)
    dropped: List[str] = []

    def clean(values: Dict[str, Any]) -> Dict[str, str]:
        out = {}
        for k, v in values.items():
            if k is None or not k or "=" in k or v is None:
                dropped.append(k or "")
                continue
            out[k] = str(v)
        return out

    current = clean(current)
    extra = clean(extra)
    if dropped and log is not None:
        log(f"Dropped {len(dropped)} invalid environment entries: " + ", ".join(f'"{d}"' for d in dropped))
    overrides = {k.upper() if windows else k for k in extra}
    merged = {k: v for k, v in current.items() if (k.upper() if windows else k) not in overrides}
    merged.update(extra)
    return merged


def default_os() -> str:
    return "windows" if IS_WINDOWS else "linux"


def host() -> str:
    """R: bs_host - Sys.info()[["nodename"]]."""
    import platform
    return platform.node()


def same_host(a: str, b: str) -> bool:
    """Host names compare case-insensitively (R and Python report Windows names in different cases)."""
    return (a or "").lower() == (b or "").lower()


def os_user() -> str:
    user = os.environ.get("USER", "") or os.environ.get("USERNAME", "")
    if not user:
        try:
            import getpass
            user = getpass.getuser()
        except Exception:
            user = ""
    if not user or user == "unknown":
        user = "user"
    return user


def python_exe() -> str:
    return sys.executable or "python3"
