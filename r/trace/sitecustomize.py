# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Batch Studio dataset trace for Python programs (Python 3.8+).
# Loaded automatically when this folder is on PYTHONPATH. Prints one line per
# dataset to stderr, which Batch Studio captures in <program>.log:
#   Read: /path/dm.csv (10 rows, 12 variables)
#   Created: /path/ae.xpt (13 rows, 10 variables)
# pandas and pyreadstat calls report rows/variables; any other file opened for
# writing from Python code is reported by path only.
import builtins
import os
import sys
import threading

_state = threading.local()
_seen = set()


def _say(kind, path, df=None):
    try:
        path = os.path.abspath(os.fsdecode(path))
    except TypeError:
        return  # a buffer or open file object, not a path
    dims = ""
    shape = getattr(df, "shape", None)
    if shape is not None and len(shape) == 2:
        dims = " (%d rows, %d variables)" % (shape[0], shape[1])
    line = "%s: %s%s" % (kind, path, dims)
    if line not in _seen:
        _seen.add(line)
        print(line, file=sys.stderr, flush=True)


def _wrap(owner, name, kind, path_of, data_of):
    fn = getattr(owner, name, None)
    if fn is None or getattr(fn, "_batchstudio", False):
        return
    def wrapper(*args, **kwargs):
        _state.depth = getattr(_state, "depth", 0) + 1
        try:
            out = fn(*args, **kwargs)
        finally:
            _state.depth -= 1
        try:
            _say(kind, path_of(args, kwargs), data_of(args, kwargs, out))
        except Exception:
            pass  # tracing must never break the program
        return out
    wrapper._batchstudio = True
    wrapper.__wrapped__ = fn
    setattr(owner, name, wrapper)


def _arg(i, key):
    return lambda a, k: k.get(key, a[i] if len(a) > i else None)


def _patch_pandas(pd):
    df = pd.DataFrame
    for name, key in (("to_csv", "path_or_buf"), ("to_parquet", "path"), ("to_pickle", "path"),
                      ("to_excel", "excel_writer"), ("to_feather", "path")):
        _wrap(df, name, "Created", _arg(1, key), lambda a, k, o: a[0])
    for name, key in (("read_csv", "filepath_or_buffer"), ("read_parquet", "path"),
                      ("read_pickle", "filepath_or_buffer"), ("read_sas", "filepath_or_buffer"),
                      ("read_excel", "io"), ("read_feather", "path")):
        _wrap(pd, name, "Read", _arg(0, key), lambda a, k, o: o)


def _patch_pyreadstat(prs):
    for name in ("write_xport", "write_sav", "write_dta", "write_por"):
        _wrap(prs, name, "Created", _arg(1, "dst_path"), lambda a, k, o: a[0])
    for name in ("read_sas7bdat", "read_xport", "read_sav", "read_dta", "read_por"):
        _wrap(prs, name, "Read", _arg(0, "filename_path"), lambda a, k, o: o[0] if isinstance(o, tuple) else o)


_PATCHES = {"pandas": _patch_pandas, "pyreadstat": _patch_pyreadstat}
_done = set()
_original_import = builtins.__import__


def _import(name, *args, **kwargs):
    module = _original_import(name, *args, **kwargs)
    for pkg, patch in _PATCHES.items():
        mod = sys.modules.get(pkg)
        spec = getattr(mod, "__spec__", None)
        if pkg not in _done and mod is not None and not getattr(spec, "_initializing", False):
            _done.add(pkg)
            try:
                patch(mod)
            except Exception:
                pass
    return module


builtins.__import__ = _import


def _audit(event, args):
    if event != "open" or getattr(_state, "depth", 0) or not args:
        return
    path = args[0]
    if not isinstance(path, (str, bytes, os.PathLike)):
        return
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
    writing = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(flags & (os.O_WRONLY | os.O_RDWR))
    if not writing:
        return  # plain reads are too noisy (config files, libraries); pandas/pyreadstat reads are traced above
    full = os.path.abspath(os.fsdecode(path))
    if (full.startswith(("/proc", "/dev")) or full.endswith((".pyc", ".log"))
            or os.path.basename(os.path.dirname(full)) == "__pycache__"):  # .pyc files are first written as .pyc.<id>
        return
    _say("Created", full)


if hasattr(sys, "addaudithook"):
    sys.addaudithook(_audit)
