# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - the dependency engine.

R: R/sasdeps.R (after DoLoup's Data Flow and dependency ordering).
Same evidence, edges, cycles, order and
waves as the R edition, including its known limits.

A program's dependencies are a dict:
    {name, path, reads: {key: ev}, writes: {key: ev}, io: {line, kind, label, key},
     log_path, log_used, log_state, warnings, ods_outputs}
with ev = {label, key, libref, sources: [..], line}.
"""

from __future__ import annotations

import bisect
import copy
import hashlib
import os
import re
import threading
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import classify, codeio, config, jsonio, util

SYSTEM_LIBREFS = {"WORK", "SASHELP", "SASUSER", "MAPS", "MAPSGFK", "MAPSSAS", "WEBWORK"}
DS_NAME = r"[A-Za-z_][A-Za-z0-9_]{0,31}"
DS_REF = DS_NAME + r"(?:\." + DS_NAME + r")?"
TWO_LEVEL = "(" + DS_NAME + r")\.(" + DS_NAME + ")"
DEFAULT_SETUP_NAMES = ("setup.sas", "autoexec.sas")
SKIP_DIRS = {"debug", ".batchstudio", "_to_delete", "__pycache__", ".git"}
OPTION_KEYWORDS = {"END", "NOBS", "POINT", "KEY", "INDSNAME", "CUROBS", "OPEN", "_NULL_",
                   "_LAST_", "_DATA_", "VIEW", "PGM"}

LOG_PATTERNS = OrderedDict([
    ("read", re.compile(r"(?i)^NOTE: There (?:were|was) \d+ observations? read from the data set " + TWO_LEVEL)),
    ("write", re.compile(r"(?i)^NOTE: The data set " + TWO_LEVEL + r" has \d+ observations? and \d+ variables?")),
    ("sql", re.compile(r"(?i)^NOTE: Table " + TWO_LEVEL + r" created, with \d+ rows? and \d+ columns?")),
    ("append", re.compile(r"(?i)^NOTE: Appending " + TWO_LEVEL + " to " + TWO_LEVEL + r"\.")),
    ("copy", re.compile(r"(?i)^NOTE: Copying " + TWO_LEVEL + " to " + TWO_LEVEL)),
    ("libref", re.compile(r"(?i)^NOTE: Libref (" + DS_NAME + ") was successfully assigned as follows:")),
    ("physical", re.compile(r"(?i)^\s*Physical Name:\s*(.+?)\s*$")),
    ("rtf", re.compile(r"(?i)^NOTE: Writing (?:TAGSETS\.)?RTF Body file:\s*(.*)$")),
    ("pdf", re.compile(r"(?i)^NOTE: Writing ODS PDF output to DISK:\s+(.+)$")),
])

_LINE_NUMBER = re.compile(r"^\d+\s+")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def strip_line_number(line: str) -> str:
    """SAS echoes source with a leading line number."""
    return _LINE_NUMBER.sub("", line, count=1)


def norm_path(raw: str) -> str:
    """Comparable folder path: forward slashes, no trailing slash, lower case."""
    text = str(raw).strip().strip("'\"")
    text = text.replace("\\", "/")
    if not text:
        return ""
    unc = text.startswith("//")
    text = os.path.normpath(text).replace("\\", "/")
    if unc and not text.startswith("//"):
        text = "/" + text
    return re.sub(r"/+$", "", text.lower())


def make_ref(libref: str, member: str, physical: str = "") -> dict:
    key = f"{physical}/{member.lower()}" if physical else f"{libref}.{member}"
    return {"libref": libref, "member": member, "physical": physical, "key": key, "label": f"{libref}.{member}"}


def file_ref(value: str) -> dict:
    name = util.path_name(value.replace("\\", "/"))
    ref = make_ref("FILE", name.lower())
    ref["label"] = name
    return ref


def new_deps(name: str, path: str) -> dict:
    return {"name": name, "path": path, "reads": {}, "writes": {},
            "io": {"line": [], "kind": [], "label": [], "key": []},
            "log_path": "", "log_used": False, "log_state": "none", "warnings": [], "ods_outputs": []}


def deps_add(d: dict, kind: str, ref: dict, source: str, line: int) -> None:
    if (ref["libref"] in SYSTEM_LIBREFS or not ref["member"] or
            (ref["libref"].upper() == "DICTIONARY" and ref["member"].upper() in ("TABLES", "COLUMNS"))):
        return
    if source == "source":
        io = d["io"]
        io["line"].append(int(line))
        io["kind"].append(kind)
        io["label"].append(ref["label"])
        io["key"].append(ref["key"])
    bucket = d["reads" if kind == "read" else "writes"]
    ev = bucket.get(ref["key"])
    if ev is None:
        bucket[ref["key"]] = {"label": ref["label"], "key": ref["key"], "libref": ref["libref"],
                              "sources": [source], "line": int(line)}
    elif source not in ev["sources"]:
        ev["sources"].append(source)


def ev_source(ev: dict) -> str:
    return "both" if len(ev["sources"]) > 1 else ev["sources"][0]


def writes_librefs(p: dict) -> List[str]:
    out: List[str] = []
    for ev in p["writes"].values():
        if ev["libref"] not in out:
            out.append(ev["libref"])
    return out


# ---------------------------------------------------------------------------
# 1. Log evidence
# ---------------------------------------------------------------------------

def parse_log(log_text: str, d: dict) -> None:
    """Add LOG evidence. Librefs resolve to the latest assignment above the NOTE."""
    lines = log_text.splitlines()
    if not lines:
        return
    librefs: Dict[str, str] = {}
    pending = ""

    def ref_of(lib: str, mem: str) -> dict:
        lib = lib.upper()
        return make_ref(lib, mem.upper(), librefs.get(lib, ""))

    for index, raw in enumerate(lines):
        number = index + 1
        line = strip_line_number(raw).strip()
        if not line or not (line[:5].upper().startswith("NOTE:") or "physical name:" in line.lower()):
            continue
        m = LOG_PATTERNS["libref"].search(line)
        if m:
            pending = m.group(1).upper()
            continue
        if pending:
            m = LOG_PATTERNS["physical"].search(line)
            if m:
                librefs[pending] = norm_path(m.group(1))
                pending = ""
                continue
        done = False
        for kind in ("read", "write", "sql"):
            m = LOG_PATTERNS[kind].search(line)
            if m:
                deps_add(d, "read" if kind == "read" else "write", ref_of(m.group(1), m.group(2)), "log", number)
                done = True
                break
        if done:
            continue
        for kind in ("append", "copy"):
            m = LOG_PATTERNS[kind].search(line)
            if m:
                deps_add(d, "read", ref_of(m.group(1), m.group(2)), "log", number)
                deps_add(d, "write", ref_of(m.group(3), m.group(4)), "log", number)
                done = True
                break
        if done:
            continue
        for kind in ("rtf", "pdf"):
            m = LOG_PATTERNS[kind].search(line)
            if not m:
                continue
            path = m.group(1).strip()
            if not path and number < len(lines):
                path = strip_line_number(lines[number]).strip()
            path = path.rstrip(").").strip()
            if kind == "rtf" and path:
                if (not re.search(r"(?i)\.rtf$", path) and number < len(lines) and
                        re.match(r"^\s", lines[number])):
                    path = path + strip_line_number(lines[number]).strip()
                label = util.path_name(path.replace("\\", "/"))
                ref = make_ref("OUTPUT", label.lower())
                ref["label"] = label
                deps_add(d, "write", ref, "log", number)
            if path:
                d["ods_outputs"].append({"kind": kind, "path": path})
            break


# ---------------------------------------------------------------------------
# 2. Source evidence
# ---------------------------------------------------------------------------

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_STMT_COMMENT = re.compile(r"(?m)(^|;)([ \t\n\r\x0b\x0c]*%?\*[^;]*;)")
_QUOTE_OR_SEMI = re.compile(r"'[^']*(?:'|\Z)|\"[^\"]*(?:\"|\Z)|;")
_SPACE_CHARS = " \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f"
_ASCII_WS_RUN = re.compile(r"[ \t\n\r\x0b\x0c\x1c-\x1f]+")


_NOT_NEWLINE = re.compile(r"[^\n]")
_NON_SPACE = re.compile(r"[^ \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f]")


def _blank_spans(text: str, spans: List[Tuple[int, int]]) -> str:
    """Replace every character of each span except newlines with a space."""
    if not spans:
        return text
    out = []
    pos = 0
    for s, e in spans:
        out.append(text[pos:s])
        seg = text[s:e]
        out.append(_NOT_NEWLINE.sub(" ", seg) if "\n" in seg else " " * (e - s))
        pos = e
    out.append(text[pos:])
    return "".join(out)


def split_statements(source: str) -> List[Tuple[int, str]]:
    """Split SAS source into (line, statement) on semicolons outside quotes."""
    text = source
    if not text:
        return []
    text = _blank_spans(text, [m.span() for m in _BLOCK_COMMENT.finditer(text)])
    text = _blank_spans(text, [m.span(2) for m in _STMT_COMMENT.finditer(text)])
    out: List[Tuple[int, str]] = []
    start = 0
    line = 1
    counted = 0
    find_non_space = _NON_SPACE.search
    for m in _QUOTE_OR_SEMI.finditer(text):
        if m.group(0) != ";":
            continue
        semi = m.start()
        nm = find_non_space(text, start, semi)
        if nm is not None:
            first = nm.start()
            stmt = text[first:semi]
            if stmt.isascii():
                stmt = _ASCII_WS_RUN.sub(" ", stmt.rstrip(_SPACE_CHARS))
            else:
                stmt = util.squash(stmt)
            if stmt:
                line += text.count("\n", counted, first)
                counted = first
                out.append((line, stmt))
        start = semi + 1
    return out


def strip_dataset_options(text: str) -> str:
    """Remove (keep=...) style option lists so only dataset names remain."""
    while True:
        nxt = re.sub(r"\([^()]*\)", "", text)
        if nxt == text:
            break
        text = nxt
    text = text.replace(")", "")
    return re.sub(r"\(.*$", "", text, count=1, flags=re.S)


_DATASET_TOKEN = re.compile(r"(?<![\w.&])" + DS_REF + r"(?![\w.])")
_OPTION_ASSIGN = re.compile(r"\b\w+\s*=\s*\S+")


def dataset_names(text: str) -> List[str]:
    text = _OPTION_ASSIGN.sub(" ", strip_dataset_options(text))
    return [t for t in _DATASET_TOKEN.findall(text) if t.upper() not in OPTION_KEYWORDS]


_MACRO_VAR = re.compile(r"&(\w+)\.?")


def resolve_macro_vars(text: str, macro_vars: Dict[str, str]) -> str:
    if "&" not in text:
        return text

    def repl(m: re.Match) -> str:
        key = m.group(1).upper()
        return macro_vars[key] if key in macro_vars else m.group(0)
    return _MACRO_VAR.sub(repl, text)


FROM_RE = re.compile(r"(?i)\b(?:from|join)\s+(" + DS_REF + r")(?:\s*\([^)]*\))?(?:\s+(?:as\s+)?\w+)?"
                     r"((?:\s*,\s*" + DS_REF + r"(?:\s*\([^)]*\))?(?:\s+(?:as\s+)?\w+)?)*)")
UNRESOLVED_HEADS = {"data", "set", "merge", "update", "modify", "proc", "create",
                    "insert", "output", "select", "from"}
_LET = re.compile(r"^(\w+)\s*=\s*(.*)$")
_LIBNAME = re.compile(r"^(" + DS_NAME + r")\s+(?:\w+\s+)?(['\"])(.+?)\2")
_LIBNAME_CONCAT = re.compile(r"^" + DS_NAME + r"\s+(?:\w+\s+)?\(")
_RUN_QUIT = re.compile(r"(?i)^(run|quit)(\s+cancel)?$")
_OPT_DATA = re.compile(r"(?i)\bdata\s*=\s*(" + DS_REF + ")")
_OPT_OUT = re.compile(r"(?i)\bout\s*=\s*(" + DS_REF + ")")
_OPT_BASE = re.compile(r"(?i)\bbase\s*=\s*(" + DS_REF + ")")
_SQL_TARGET = re.compile(r"(?i)^(?:create\s+table|insert\s+into)\s+(" + DS_REF + ")")
_MORE_NAMES = re.compile(r",\s*(" + DS_REF + ")")


def parse_source(source: str, d: dict, shared_librefs: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Add SOURCE evidence to d and return the libref map the program defines."""
    librefs = dict(shared_librefs or {})
    macro_vars: Dict[str, str] = {}
    step = ""

    def ref_of(token: str) -> dict:
        dot = token.rfind(".")
        if dot >= 0:
            lib, mem = token[:dot], token[dot + 1:]
        else:
            lib, mem = "", token
        lib = (lib if lib else "WORK").upper()
        return make_ref(lib, mem.upper(), librefs.get(lib, ""))

    for line, raw_stmt in split_statements(source):
        stmt = resolve_macro_vars(raw_stmt, macro_vars)
        sp = stmt.find(" ")
        head_raw = stmt[:sp] if sp >= 0 else stmt
        head = head_raw.lower()
        rest = stmt[len(head_raw):].strip()

        if head == "%let":
            m = _LET.search(rest)
            if m:
                macro_vars[m.group(1).upper()] = m.group(2).strip().strip("'\"")
            continue
        if head == "libname":
            m = _LIBNAME.search(rest)
            if m:
                librefs[m.group(1).upper()] = norm_path(m.group(3))
            elif _LIBNAME_CONCAT.search(rest):
                first_word = rest.strip().split()[0]
                d["warnings"].append(f"line {line}: concatenated libref not resolved: {first_word.upper()}")
            continue
        if "&" in stmt and head in UNRESOLVED_HEADS:
            d["warnings"].append(f"line {line}: unresolved macro reference, not parsed: {stmt[:80]}")
            continue
        if _RUN_QUIT.search(stmt):
            step = ""
            continue
        if head == "data" and step != "sql":
            step = "data"
            for name in dataset_names(rest):
                deps_add(d, "write", ref_of(name), "source", line)
            continue
        if head == "proc":
            sp2 = rest.find(" ")
            proc_raw = rest[:sp2] if sp2 >= 0 else rest
            proc_name = proc_raw.lower()
            step = "sql" if proc_name == "sql" else "proc:" + proc_name
            options = rest[len(proc_raw):]
            data_in = _OPT_DATA.search(options)
            data_out = _OPT_OUT.search(options)
            base = _OPT_BASE.search(options)
            if data_in:
                deps_add(d, "read", ref_of(data_in.group(1)), "source", line)
            if base:
                deps_add(d, "read", ref_of(base.group(1)), "source", line)
                deps_add(d, "write", ref_of(base.group(1)), "source", line)
            if data_out:
                deps_add(d, "write", ref_of(data_out.group(1)), "source", line)
            elif proc_name == "sort" and data_in:
                deps_add(d, "write", ref_of(data_in.group(1)), "source", line)
            continue
        if step == "data" and head in ("set", "merge", "update", "modify"):
            for name in dataset_names(rest):
                deps_add(d, "read", ref_of(name), "source", line)
            continue
        if step.startswith("proc") and head in ("output", "tables", "table"):
            m = _OPT_OUT.search(rest)
            if m:
                deps_add(d, "write", ref_of(m.group(1)), "source", line)
            continue
        if step == "sql":
            target = _SQL_TARGET.search(stmt)
            if target:
                deps_add(d, "write", ref_of(target.group(1)), "source", line)
            for m in FROM_RE.finditer(stmt):
                names = [m.group(1)] + _MORE_NAMES.findall(m.group(2) or "")
                for name in names:
                    if name.lower() not in ("select", "where", "connection"):
                        deps_add(d, "read", ref_of(name), "source", line)
    return librefs


# ---------------------------------------------------------------------------
# 3. Study scan, with a parse cache
# ---------------------------------------------------------------------------

_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
CACHE_MAX = 8192
PARSE_COUNT = 0


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _sig(path: Optional[str], size: Any, mtime: Any) -> str:
    if not path:
        return "|0|0"
    if size is None:
        return f"{path}|0|0"
    return f"{path}|{int(size)}|{float(mtime):.6f}"


def stat_sig(path: Optional[str]) -> str:
    if not path:
        return "|0|0"
    try:
        st = os.stat(path)
    except OSError:
        return f"{path}|0|0"
    return _sig(path, st.st_size, st.st_mtime)


def find_log(program: str) -> Optional[str]:
    """<base>.log beside the program, then debug/<base>.log - DoLoup's two tiers."""
    s = util.sep()
    candidates = [util.with_suffix(program, ".log"),
                  util.path_parent(program) + s + "debug" + s + util.path_stem(util.path_name(program)) + ".log"]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


_OUTPUT_NAME = re.compile(r"\.(log|lst|rtf|pdf|txt|csv|xpt|sas7bdat|sas7bcat|xlsx|xls|docx|doc|png|jpg|html|htm|out|"
                          r"rds|rda|rdata|parquet|json|xml|zip|gz)$", re.I)
EXTENSIONS = {"sas": re.compile(r"\.sas$", re.I), "r": re.compile(r"\.r$", re.I), "python": re.compile(r"\.py$", re.I)}


def _dir_candidates(names: List[str]) -> List[str]:
    return [n for n in names if not n.startswith(".") and n.lower() not in SKIP_DIRS and not _OUTPUT_NAME.search(n)]


def _stat(path: str):
    try:
        return os.stat(path)
    except (OSError, ValueError):
        return None


def list_study(root: str, language: str = "sas") -> List[dict]:
    """Programs under root with their logs: [{path, size, mtime, log, log_size, log_mtime}]."""
    s = util.sep()
    out: List[dict] = []
    visited = set()
    pattern = EXTENSIONS[language]
    windows = util.IS_WINDOWS

    def has_name(want: str, entries: List[str]) -> bool:
        if windows:
            return want.lower() in {e.lower() for e in entries}
        return want in entries

    def walk(folder: str, depth: int) -> None:
        if depth > 64:
            config.log("Skipped folder beyond scan depth 64: ", folder)
            return
        canonical = os.path.realpath(folder).replace("\\", "/")
        if windows:
            canonical = canonical.lower()
        if not canonical or canonical in visited:
            return
        visited.add(canonical)
        try:
            entries = os.listdir(folder)
        except OSError:
            entries = []
        if not entries:
            return

        def full(name: str) -> str:
            return folder + name if folder.endswith(s) else folder + s + name

        scripts = [e for e in entries if pattern.search(e)]
        candidates = _dir_candidates(entries)
        stats = {name: _stat(full(name)) for name in dict.fromkeys(scripts + candidates)}
        files = [f for f in scripts if stats[f] is not None and not _isdir(stats[f])]
        files.sort(key=str.lower)
        if files:
            debug = full("debug")
            debug_entries: Optional[List[str]] = None

            def in_debug(want: str) -> bool:
                nonlocal debug_entries
                if not has_name("debug", entries):
                    return False
                if debug_entries is None:
                    try:
                        debug_entries = os.listdir(debug)
                    except OSError:
                        debug_entries = []
                return has_name(want, debug_entries)

            for f in files:
                path = full(f)
                st = stats[f]
                want = util.file_path_sans_ext(f) + ".log"
                log = None
                log_st = None
                sibling = has_name(want, entries)
                if sibling:
                    cand = util.with_suffix(path, ".log")
                    cst = _stat(cand)
                    if cst is not None and not _isdir(cst):
                        log, log_st = cand, cst
                    elif in_debug(want):
                        cand = debug + s + want
                        cst = _stat(cand)
                        if cst is not None and not _isdir(cst):
                            log, log_st = cand, cst
                elif in_debug(want):
                    cand = debug + s + want
                    cst = _stat(cand)
                    if cst is not None and not _isdir(cst):
                        log, log_st = cand, cst
                out.append({"path": path, "size": st.st_size, "mtime": st.st_mtime, "log": log,
                            "log_size": log_st.st_size if log_st else None,
                            "log_mtime": log_st.st_mtime if log_st else None})
        dirs = sorted(c for c in candidates if stats[c] is not None and _isdir(stats[c]))
        for sub in dirs:
            path = full(sub)
            if not os.path.islink(path):
                walk(path, depth + 1)

    walk(root, 0)
    return out


def _isdir(st) -> bool:
    import stat as _stat_mod
    return _stat_mod.S_ISDIR(st.st_mode)


def iter_programs(root: str, language: str = "sas") -> List[str]:
    return [row["path"] for row in list_study(root, language)]


def read_source(path: str) -> str:
    return jsonio.read_text(path, universal_newlines=True)


def _clone(deps: dict) -> dict:
    out = dict(deps)
    out["warnings"] = list(deps["warnings"])
    return out


def scan_study(root: str, use_logs: bool = True, setup_names: Iterable[str] = DEFAULT_SETUP_NAMES,
               language: str = "sas", progress: Optional[Callable] = None, paths: Optional[List[str]] = None,
               listing: Optional[List[dict]] = None, log_progress: Optional[Callable] = None) -> List[dict]:
    """Collect deps for every program under root; SAS setup files are scanned first
    for shared librefs and are not themselves programs."""
    global PARSE_COUNT
    if language not in ("sas", "r", "python"):
        raise ValueError("language must be sas, r or python")
    setup = [] if language != "sas" else [str(n).lower() for n in (setup_names or [])]
    if listing is None and paths is None:
        listing = list_study(root, language)
    all_paths = [row["path"] for row in listing] if listing is not None else list(paths or [])
    base_names = [util.path_name(p) for p in all_paths]
    shared: Dict[str, str] = {}
    for k, p in enumerate(all_paths):
        if base_names[k].lower() in setup:
            d = new_deps(base_names[k], p)
            shared = parse_source(read_source(p), d, shared)
    if shared:
        text = "\n".join(f"{k}={shared[k]}" for k in sorted(shared))
        shared_sig = hashlib.sha1(text.encode("utf-8")).hexdigest()
    else:
        shared_sig = "none"
    lnames = [n.lower() for n in base_names]
    skip = [language == "sas" and (n in setup or "autoexec" in n) for n in lnames]
    logs: List[Optional[str]] = [None] * len(all_paths)
    if use_logs:
        for k in range(len(all_paths)):
            if skip[k]:
                continue
            logs[k] = find_log(all_paths[k]) if listing is None else listing[k]["log"]
    logs_total = sum(1 for x in logs if x is not None)
    logs_done = 0
    if log_progress is not None:
        log_progress(0, logs_total)
    programs: List[dict] = []
    seen: Dict[str, int] = {}
    n = len(all_paths)
    for k, path in enumerate(all_paths):
        if skip[k]:
            if progress is not None:
                progress(k + 1, n)
            continue
        log = logs[k]
        mtimes = None
        if listing is None:
            program_sig = stat_sig(path)
            log_sig = stat_sig(log)
        else:
            row = listing[k]
            program_sig = _sig(path, row["size"], row["mtime"])
            log_sig = _sig(log, row["log_size"], row["log_mtime"]) if log else "|0|0"
            mtimes = (row["log_mtime"], row["mtime"])
        key = "#".join([program_sig, log_sig, shared_sig, "TRUE" if use_logs else "FALSE", language])
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
        if cached is None:
            cached = parse_program(path, log, shared, language, mtimes=mtimes)
            with _CACHE_LOCK:
                _CACHE[key] = cached
                while len(_CACHE) > CACHE_MAX:
                    _CACHE.popitem(last=False)
        deps = _clone(cached)
        lower = deps["name"].lower()
        count = seen.get(lower, 0)
        seen[lower] = count + 1
        if count:
            deps["warnings"].append(f"duplicate program name in {util.path_parent(path)}; keyed as {deps['name']}")
        programs.append(deps)
        if log is not None:
            logs_done += 1
            if log_progress is not None:
                log_progress(logs_done, logs_total)
        if progress is not None:
            progress(k + 1, n)
    return disambiguate(programs)


def parse_program(path: str, log: Optional[str], shared: Dict[str, str], language: str = "sas",
                  mtimes: Optional[Tuple[Any, Any]] = None) -> dict:
    global PARSE_COUNT
    PARSE_COUNT += 1
    d = new_deps(util.path_name(path), path)
    if language == "sas":
        parse_source(read_source(path), d, shared)
    else:
        codeio.parse_code_io(read_source(path), d, language)
    if log is not None:
        d["log_path"] = log
        d["log_used"] = True
        d["log_state"] = "current"
        if mtimes is None or mtimes[0] is None or mtimes[1] is None:
            lst, pst = _stat(log), _stat(path)
            mtimes = (lst.st_mtime if lst else None, pst.st_mtime if pst else None)
        if mtimes[0] is not None and mtimes[1] is not None and mtimes[0] < mtimes[1]:
            d["log_state"] = "stale"
            d["warnings"].append("log is older than the program; log evidence may be stale")
        if language == "sas":
            parse_log(read_source(log), d)
        else:
            codeio.parse_code_log(read_source(log), d)
    return d


def disambiguate(programs: List[dict]) -> List[dict]:
    """Two programs with one file name in different folders get folder-qualified names."""
    counts: Dict[str, int] = {}
    for p in programs:
        counts[p["name"].lower()] = counts.get(p["name"].lower(), 0) + 1
    for p in programs:
        if counts[p["name"].lower()] > 1:
            p["name"] = util.path_name(util.path_parent(p["path"])) + "/" + p["name"]
    return programs


# ---------------------------------------------------------------------------
# 4. Graph and plan
# ---------------------------------------------------------------------------

def build_edge_rows(programs: List[dict]) -> List[dict]:
    """One row per (edge, dataset): {producer, consumer, label, log, source}."""
    by_key: Dict[str, List[str]] = {}
    for p in programs:
        for key in p["writes"]:
            by_key.setdefault(key, []).append(p["name"])
    rows = []
    for p in programs:
        for key, ev in p["reads"].items():
            for producer in by_key.get(key, []):
                if producer == p["name"]:
                    continue
                rows.append({"producer": producer, "consumer": p["name"], "label": ev["label"],
                             "log": "log" in ev["sources"], "source": "source" in ev["sources"]})
    return rows


def strongly_connected(n: int, adj: List[List[int]]) -> List[List[int]]:
    """Iterative Tarjan over nodes 0..n-1; members of each component sorted."""
    index = [-1] * n
    low = [0] * n
    on_stack = [False] * n
    stack: List[int] = []
    result: List[List[int]] = []
    counter = 0
    for root in range(n):
        if index[root] >= 0:
            continue
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack[root] = True
        work = [[root, 0]]
        while work:
            node, pos = work[-1]
            children = adj[node]
            advanced = False
            while pos < len(children):
                child = children[pos]
                pos += 1
                if index[child] < 0:
                    work[-1][1] = pos
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack[child] = True
                    work.append([child, 0])
                    advanced = True
                    break
                if on_stack[child]:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members = []
                while True:
                    m = stack.pop()
                    on_stack[m] = False
                    members.append(m)
                    if m == node:
                        break
                result.append(sorted(members))
    return result


def plan_run(programs: List[dict], selected: Optional[Iterable[str]] = None, mode: str = "dependency",
             manual_order: Optional[Iterable[str]] = None, domain_order: Optional[dict] = None,
             overrides: Optional[Dict[str, Any]] = None, class_map: Optional[Dict[str, Any]] = None) -> dict:
    """Order the selected programs (default: all)."""
    all_names = [p["name"] for p in programs]
    first_index: Dict[str, int] = {}
    for i, name in enumerate(all_names):
        first_index.setdefault(name, i)
    sel = all_names if selected is None else [str(x) for x in selected]
    sel = [x for x in sel if x in first_index]
    names_v = sorted(sel, key=str.lower)
    order_cfg = domain_order if domain_order is not None else classify.standard_domain_order()
    uniq = list(dict.fromkeys(names_v))
    nn = len(uniq)
    last_i = {}
    for i, name in enumerate(names_v):
        last_i[name] = i
    progs = [programs[first_index[name]] for name in uniq]
    cls, src, grp, rank = [], [], [], []
    for name, p in zip(uniq, progs):
        c, s = classify.classify(p["path"], writes_librefs(p), overrides, class_map)
        short = re.sub(r"^.*/", "", name)
        cls.append(c)
        src.append(s)
        grp.append(classify.group_label(short, c, order_cfg))
        rank.append(classify.domain_rank(short, c, order_cfg))
    keys = [(classify.CLASS_ORDER[cls[i]], rank[i][0], rank[i][1], rank[i][2], last_i[uniq[i]]) for i in range(nn)]
    rank_pos = [0] * nn
    for pos, i in enumerate(sorted(range(nn), key=lambda i: keys[i])):
        rank_pos[i] = pos
    at = {name: i for i, name in enumerate(uniq)}

    rows = [r for r in build_edge_rows(programs) if r["producer"] in at and r["consumer"] in at]
    pair_rows: "OrderedDict[Tuple[int, int], List[dict]]" = OrderedDict()
    for r in rows:
        pair_rows.setdefault((at[r["producer"]], at[r["consumer"]]), []).append(r)
    pairs = list(pair_rows.keys())
    adj: List[List[int]] = [[] for _ in range(nn)]
    for a, b in pairs:
        adj[a].append(b)
    adj = [sorted(set(v)) for v in adj]
    components = strongly_connected(nn, adj)
    comp_of = [0] * nn
    for ci, members in enumerate(components):
        for m in members:
            comp_of[m] = ci
    nc = len(components)
    comp_key = [min(rank_pos[m] for m in members) for members in components]
    comp_adj: List[List[int]] = [[] for _ in range(nc)]
    indegree = [0] * nc
    seen_cross = set()
    for a, b in pairs:
        ca, cb = comp_of[a], comp_of[b]
        if ca != cb and (ca, cb) not in seen_cross:
            seen_cross.add((ca, cb))
            comp_adj[ca].append(cb)
            indegree[cb] += 1
    level = [0] * nc
    ready = [c for c in range(nc) if indegree[c] == 0]
    dep_i: List[int] = []
    while ready:
        k = min(range(len(ready)), key=lambda j: comp_key[ready[j]])
        comp = ready.pop(k)
        members = sorted(components[comp], key=lambda m: rank_pos[m])
        dep_i.extend(members)
        for nxt in comp_adj[comp]:
            level[nxt] = max(level[nxt], level[comp] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    dep_order = [uniq[i] for i in dep_i]
    wave_v = [level[comp_of[i]] for i in range(nn)]
    waves_by: Dict[int, List[str]] = {}
    for i in dep_i:
        waves_by.setdefault(wave_v[i], []).append(uniq[i])
    waves = [waves_by[w] for w in sorted(waves_by)]

    if mode == "class":
        order_v = [uniq[i] for i in sorted(range(nn), key=lambda i: rank_pos[i])]
    elif mode == "manual" and manual_order:
        mo = [str(x) for x in manual_order]
        order_v = [x for x in mo if x in at]
        order_v += [x for x in dep_order if x not in order_v]
    else:
        mode = "dependency"
        order_v = dep_order

    produced = {key for p in programs for key in p["writes"]}
    unproduced: Dict[str, List[str]] = {}
    for name, p in zip(uniq, progs):
        if not p["reads"]:
            continue
        labels = [ev["label"] for key, ev in p["reads"].items() if key not in produced]
        if labels:
            unproduced[name] = sorted(set(labels))
    edge_list = []
    for a, b in sorted(pairs, key=lambda ab: (rank_pos[ab[0]], rank_pos[ab[1]])):
        group = pair_rows[(a, b)]
        labels = sorted({r["label"] for r in group})
        has_log = any(r["log"] for r in group)
        has_src = any(r["source"] for r in group)
        edge_list.append({"producer": uniq[a], "consumer": uniq[b], "datasets": labels,
                          "evidence": "both" if has_log and has_src else ("log" if has_log else "source"),
                          "crossesClass": classify.CLASS_ORDER[cls[a]] > classify.CLASS_ORDER[cls[b]]})
    cycles = [[uniq[m] for m in c] for c in components if len(c) > 1]
    return {"order": order_v, "waves": waves, "edges": edge_list, "cycles": cycles,
            "unproduced_inputs": unproduced, "classes": dict(zip(uniq, cls)), "class_sources": dict(zip(uniq, src)),
            "groups": dict(zip(uniq, grp)), "wave_of": dict(zip(uniq, wave_v)), "mode": mode}


def same_cycle(cycles: List[List[str]], a: str, b: str) -> bool:
    return any(a in c and b in c for c in cycles)


def violations(plan: dict, manual_order: Optional[List[str]] = None) -> List[Tuple[str, str]]:
    """(consumer, producer) for each edge whose consumer comes first."""
    order = plan["order"] if manual_order is None else [str(x) for x in manual_order]
    position: Dict[str, int] = {}
    for i, name in enumerate(order):
        position[name] = i
    found = []
    for e in plan["edges"]:
        p, c = e["producer"], e["consumer"]
        if p in position and c in position and position[c] < position[p] and not same_cycle(plan["cycles"], p, c):
            found.append((c, p))
    found.sort(key=lambda f: position[f[0]])
    return found


def plan_as_list(plan: dict) -> dict:
    return {
        "mode": plan["mode"],
        "order": list(plan["order"]),
        "waves": [list(w) for w in plan["waves"]],
        "edges": [{"producer": e["producer"], "consumer": e["consumer"], "datasets": list(e["datasets"]),
                   "evidence": e["evidence"], "crossesClass": e["crossesClass"]} for e in plan["edges"]],
        "cycles": [list(c) for c in plan["cycles"]],
        "externalInputs": {k: list(v) for k, v in plan["unproduced_inputs"].items()},
        "classes": dict(plan["classes"]),
        "classSources": dict(plan["class_sources"]),
        "groups": dict(plan["groups"]),
        "waveOf": dict(plan["wave_of"]),
        "violations": [{"consumer": c, "producer": p} for c, p in violations(plan)],
    }


def _reach(adj: Dict[str, List[str]], start: str) -> List[str]:
    seen: List[str] = []
    stack = [start]
    while stack:
        node = stack.pop()
        if node not in seen:
            seen.append(node)
            stack.extend(adj.get(node, []))
    return seen


def downstream(plan: dict, start: str) -> List[str]:
    """start plus everything that consumes its outputs, in plan order."""
    adj: Dict[str, List[str]] = {}
    for e in plan["edges"]:
        lst = adj.setdefault(e["producer"], [])
        if e["consumer"] not in lst:
            lst.append(e["consumer"])
    reach = set(_reach(adj, start))
    return [n for n in plan["order"] if n in reach]


def upstream(plan: dict, start: str) -> List[str]:
    """start plus everything it depends on, in plan order."""
    adj: Dict[str, List[str]] = {}
    for e in plan["edges"]:
        lst = adj.setdefault(e["consumer"], [])
        if e["producer"] not in lst:
            lst.append(e["producer"])
    reach = set(_reach(adj, start))
    return [n for n in plan["order"] if n in reach]


def stale_programs(plan: dict, programs: List[dict]) -> List[str]:
    """Programs to re-run: no log, program newer than its log, an upstream log
    newer than theirs, or an upstream program that is itself stale."""
    by_name: Dict[str, dict] = {}
    for p in programs:
        by_name.setdefault(p["name"], p)

    def stamp(p: dict) -> float:
        if not p["log_path"]:
            return 0.0
        st = _stat(p["log_path"])
        return st.st_mtime if st else 0.0

    stale = set()
    for name in plan["order"]:
        prog = by_name[name]
        if not prog["log_path"] or prog["log_state"] == "stale":
            stale.add(name)
    for e in plan["edges"]:
        if stamp(by_name[e["producer"]]) > stamp(by_name[e["consumer"]]):
            stale.add(e["consumer"])
    changed = True
    while changed:
        changed = False
        for e in plan["edges"]:
            if e["producer"] in stale and e["consumer"] not in stale:
                stale.add(e["consumer"])
                changed = True
    return [n for n in plan["order"] if n in stale]
