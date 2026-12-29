# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - log classification for the log viewer and run status.

R: R/saslog.R (adapted from DoLoup). SAS logs get the
full ERROR / WARNING / NOTE analysis; R and Python console logs share the
viewer payload without the SAS-specific rules.
"""

from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

from . import codeio, jsonio, util

MAX_LINES = 50_000
MAX_LINE_CHARS = 10_000
CACHE_MAX = 64
SUMMARY_CACHE_MAX = 8192
MAX_ISSUES = 500
HEAD_BYTES = 4096

IGNORED_WARNING_PREFIX = "WARNING: Unable to copy SASUSER registry to WORK registry."
IGNORED_ERROR_SUBSTRING = "ERROR: Errors printed on pages"
EXEMPT_ERROR_PREFIX = "ERROR: Insufficient authorization to access"
ERROR_PLAIN = re.compile(r"^ERROR:")
ERROR_NUMERIC = re.compile(r"^ERROR\s+([0-9][0-9A-Za-z-]*)(?=\s|:|$)")
SAS_SYSTEM = re.compile(r"\s+The SAS System\s+")
LINE_NUMBER_PREFIX = re.compile(r"^\d+\s*")
STEP_BOUNDARY = re.compile(r"^(\d+)(\s+)\*\*\*")
ECHO_STEP = re.compile(r"^\d+\s+(?:data|proc)\b", re.I)
REAL_TIME = re.compile(r"\breal\s+time\b\s*(.+?)\s*$", re.I)
ERROR_FLAG = re.compile(r"_error_\s*=\s*1\b", re.I)
PUT_ERROR = re.compile(r"%put\s+error:", re.I)
RTF_OUTPUT = re.compile(r"^NOTE: Writing (?:TAGSETS\.)?RTF Body file:\s*(.*)$", re.I)
PDF_OUTPUT = re.compile(r"^NOTE: Writing ODS PDF output to DISK:\s+(.+)$", re.I)
UNQUOTED_WARNING = re.compile(r"(?<!\")WARNING:")
R_ERROR = re.compile(r"Error( in .+| during wrapup)?\s*:")     # not "Error bars drawn"
PY_ERROR = re.compile(r"^\w+Error:")
CREATED_NOTE = re.compile(r"^\s*Created:\s+\S")

# DoLoup NOTABLE_NOTE_SEARCH_STRINGS -> SAS-01..SAS-16 (order is the id)
NOTABLE_NOTES: List[Tuple[str, str]] = [
    ("uninit", "Uninitialized variable"),
    ("invalid", "Invalid argument"),
    ("mathematical operations could not", "Mathematical operation failure"),
    ("division by zero", "Division by zero"),
    ("values have been converted to", "Type conversion"),
    ("merge statement", "Merge repeat BY values"),
    ("more than one data set with repeats", "Merge repeat BY values"),
    ("observations with duplicate key values were deleted", "Duplicate key deletion"),
    ("not resolved", "Unresolved symbolic reference"),
    ("will be lost", "Precision loss on conversion"),
    ("truncated", "Truncated record"),
    ("lost card", "Lost card in input"),
    ("past the end of the line", "Past end of line"),
    ("has 0 obs", "Empty dataset — zero observations"),
    ("is empty", "Empty dataset"),
    ("no observ", "No observations"),
]
NOTABLE_ANY = re.compile("|".join(re.escape(needle) for needle, _ in NOTABLE_NOTES))
HEAD_FIRST = frozenset("EWN")

NOTABLE_IDS = [f"SAS-{i:02d}" for i in range(1, len(NOTABLE_NOTES) + 1)]
NOTABLE_CRITERIA_PAYLOAD = [{"criterionId": NOTABLE_IDS[i], "condition": label, "pattern": needle}
                            for i, (needle, label) in enumerate(NOTABLE_NOTES)]

READ_COUNTER: Dict[str, int] = {"full": 0, "incremental": 0}
_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_SUMMARY_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Line tests
# ---------------------------------------------------------------------------

def strip_number(line: str) -> str:
    raw = str(line or "")
    return LINE_NUMBER_PREFIX.sub("", raw, count=1) if raw[:1].isdigit() else raw


def _is_error_text(text: str) -> bool:
    return bool(ERROR_PLAIN.match(text) or ERROR_NUMERIC.match(text))


def is_error(line: str) -> bool:
    return _is_error_text(strip_number(line).lstrip())


def is_warning(line: str) -> bool:
    return strip_number(line).lstrip().startswith("WARNING:")


def is_note(line: str) -> bool:
    return strip_number(line).lstrip().startswith("NOTE:")


def error_code(line: str) -> Optional[str]:
    match = ERROR_NUMERIC.match(strip_number(line).lstrip())
    return match.group(1) if match else None


def notable_matches(line: str) -> List[Tuple[int, int, str, str]]:
    """[(start, end, criterionId, condition)] for a NOTE line; [] otherwise."""
    if not is_note(line):
        return []
    lower = line.lower()
    found = []
    for i, (needle, label) in enumerate(NOTABLE_NOTES):
        start = lower.find(needle)
        if start >= 0:
            found.append((start, start + len(needle), NOTABLE_IDS[i], label))
    return found


def actionable_kind(line: str) -> Tuple[str, str]:
    """('ERROR'|'WARNING'|'', exemption reason)."""
    text = strip_number(line).lstrip()
    if not text:
        return "", ""
    if PUT_ERROR.search(text):
        return "", "%put ERROR: echo"
    if text.startswith(EXEMPT_ERROR_PREFIX):
        return "", "exempt: insufficient authorization"
    if IGNORED_ERROR_SUBSTRING.lower() in text.lower():
        return "", "ignored: errors printed on pages"
    if text.startswith(IGNORED_WARNING_PREFIX):
        return "", "ignored: SASUSER registry warning"
    if is_error(text) or ERROR_FLAG.search(text):
        return "ERROR", ""
    if UNQUOTED_WARNING.search(text):
        return "WARNING", ""
    return "", ""


# ---------------------------------------------------------------------------
# Analysis: one pass over a log, resumable after an append
# ---------------------------------------------------------------------------

def _context(lines: List[str], index: int) -> List[int]:
    """[first, last] 1-based lines around an issue (index is 0-based)."""
    start = max(0, index - 3)
    for j in range(index, max(-1, index - 30), -1):
        raw = lines[j].lstrip()
        boundary = STEP_BOUNDARY.match(raw)
        if (boundary and len(boundary.group(2)) == 9) or ECHO_STEP.match(raw):
            start = j
            break
    return [start + 1, min(len(lines), index + 3)]


class Analysis:
    """A head is an ERROR / WARNING / NOTE line; blank or indented lines after it
    continue it and take its level. feed() re-processes from the last head,
    because lines appended later may still be its continuation."""

    def __init__(self) -> None:
        self.levels: List[str] = []
        self.heads: Dict[str, List[int]] = {"error": [], "warning": [], "note": []}
        self.cont: Dict[int, List[int]] = {}
        self.flagged: List[int] = []
        self.spans: Dict[int, list] = {}
        self.act: Dict[str, List[int]] = {"ERROR": [], "WARNING": []}
        self.exempted: List[Tuple[int, str]] = []
        self.real_time: List[Tuple[int, str]] = []
        self.outputs: List[Tuple[int, dict]] = []
        self.resume = 0

    def _truncate(self, start: int) -> None:
        cut = start + 1
        del self.levels[start:]
        for bucket in (*self.heads.values(), *self.act.values(), self.flagged):
            while bucket and bucket[-1] >= cut:
                bucket.pop()
        for mapping in (self.cont, self.spans):
            for key in [k for k in mapping if k >= cut]:
                del mapping[key]
        for seq in (self.exempted, self.real_time, self.outputs):
            while seq and seq[-1][0] >= cut:
                seq.pop()

    def feed(self, lines: List[str], complete: int) -> "Analysis":
        start = min(self.resume, len(self.levels))
        self._truncate(start)
        total = len(lines)
        if total <= start:
            self.resume = min(total, complete)
            return self
        levels, heads, cont = self.levels, self.heads, self.cont
        flagged, spans, outputs = self.flagged, self.spans, self.outputs
        act_add, exempted, real_time = self.act, self.exempted, self.real_time
        append_level = levels.append
        number_sub = LINE_NUMBER_PREFIX.sub
        error_plain, error_numeric = ERROR_PLAIN.match, ERROR_NUMERIC.match
        notable_any = NOTABLE_ANY.search
        flag_search, rt_search, sys_search = ERROR_FLAG.search, REAL_TIME.search, SAS_SYSTEM.search
        cur_head, cur_level = 0, "plain"
        last_head_index = -1
        for idx in range(start, total):
            raw = lines[idx]
            n = idx + 1
            first_raw = raw[:1]
            kind = ""
            if first_raw in HEAD_FIRST or first_raw.isdigit() or first_raw.isspace():
                text = number_sub("", raw, count=1) if first_raw.isdigit() else raw
                if text[:1].isspace():
                    text = text.lstrip()
                first = text[:1]
                if first == "E" and (error_plain(text) or error_numeric(text)):
                    kind = "error"
                elif first == "W" and text.startswith("WARNING:"):
                    kind = "warning"
                elif first == "N" and text.startswith("NOTE:"):
                    kind = "note"
            if kind:
                cur_head = n
                last_head_index = idx
                heads[kind].append(n)
                cont[n] = []
                if kind == "note":
                    lower = raw.lower()
                    hits = []
                    if notable_any(lower):
                        for i, (needle, _) in enumerate(NOTABLE_NOTES):
                            p = lower.find(needle)
                            if p >= 0:
                                hits.append([p, p + len(needle), NOTABLE_IDS[i]])
                    if hits:
                        flagged.append(n)
                        spans[n] = hits
                        cur_level = "note_flagged"
                    else:
                        cur_level = "note"
                    if text.startswith("NOTE: Writing"):
                        for pattern, name in ((RTF_OUTPUT, "rtf"), (PDF_OUTPUT, "pdf")):
                            match = pattern.match(text)
                            if match:
                                path = match.group(1).strip()
                                if not path and idx + 1 < total:
                                    path = strip_number(lines[idx + 1]).strip()
                                path = path.rstrip(").").strip()
                                if path:
                                    outputs.append((n, {"kind": name, "path": path, "exists": os.path.isfile(path)}))
                else:
                    cur_level = kind
                append_level(cur_level)
            elif cur_head and (not first_raw or first_raw.isspace()):
                append_level(cur_level)
                if raw and not raw.isspace():
                    cont[cur_head].append(n)
            else:
                cur_head, cur_level = 0, "plain"
                last_head_index = -1
                append_level("sas_system" if "The SAS System" in raw and sys_search(raw) else "plain")
            if "ERROR" in raw or "WARNING:" in raw or ("_" in raw and flag_search(raw)):
                act, reason = actionable_kind(raw)
                if act:
                    act_add[act].append(n)
                elif reason:
                    exempted.append((n, reason))
            if "real time" in raw:
                match = rt_search(raw)
                if match:
                    real_time.append((n, match.group(1).strip()))
        resume = last_head_index if last_head_index >= 0 else total
        self.resume = min(resume, complete)
        return self

    def result(self, lines: List[str]) -> dict:
        issues = []
        error_heads = self.heads["error"]
        warning_heads = self.heads["warning"]
        act_lines = set(self.act["ERROR"]) | set(self.act["WARNING"])
        merged = sorted([(n, "error") for n in error_heads[:MAX_ISSUES]] +
                        [(n, "warning") for n in warning_heads[:MAX_ISSUES]] +
                        [(n, "notable") for n in self.flagged[:MAX_ISSUES]])
        for n, kind in merged[:MAX_ISSUES]:
            raw = lines[n - 1]
            if kind == "notable":
                hits = notable_matches(raw)
                issues.append({"kind": "notable", "line": n, "text": raw.rstrip(),
                               "criterion": hits[0][2] if hits else "", "condition": hits[0][3] if hits else "",
                               "criteria": sorted({h[2] for h in hits}), "context": [n, n]})
            else:
                issues.append({"kind": kind, "line": n, "text": raw.rstrip(),
                               "code": error_code(raw) if kind == "error" else None,
                               "continuation": [lines[c - 1].strip() for c in self.cont.get(n, [])],
                               "context": _context(lines, n - 1), "actionable": n in act_lines})
        return {
            "levels": self.levels, "spans": self.spans,
            "counts": {"errors": len(error_heads), "warnings": len(warning_heads),
                       "notes": len(self.heads["note"]), "notable": len(self.flagged)},
            "actionable": {"errors": len(self.act["ERROR"]), "warnings": len(self.act["WARNING"])},
            "issues": issues, "exempted": [{"line": n, "reason": r} for n, r in self.exempted[:200]],
            "realTime": self.real_time[-1][1] if self.real_time else "",
            "outputs": [o for _, o in self.outputs],
            "lineNumbers": {"error": list(error_heads), "warning": list(warning_heads),
                            "note": list(self.heads["note"]), "notable": list(self.flagged)},
        }


def analyse(lines: List[str]) -> dict:
    return Analysis().feed(lines, len(lines)).result(lines)


def classify_lines(lines: List[str]) -> List[str]:
    return list(analyse(lines)["levels"])


# ---------------------------------------------------------------------------
# R and Python console logs
# ---------------------------------------------------------------------------

def code_log_result(lines: List[str], language: str) -> dict:
    levels = ["plain"] * len(lines)
    errors: List[int] = []
    warnings: List[int] = []
    notes: List[int] = []
    traceback = 0
    outputs: List[dict] = []
    for i, line in enumerate(lines, start=1):
        output = codeio.code_log_output(line)
        if output is not None and not any(x["path"] == output["path"] for x in outputs):
            output["exists"] = util.is_file(output["path"])
            outputs.append(output)
        if language == "python":
            if line.startswith("Traceback"):
                errors.append(i)
                traceback = i
                levels[i - 1] = "error"
            elif PY_ERROR.match(line):
                if not traceback:
                    errors.append(i)
                if traceback:
                    for k in range(traceback, i + 1):
                        levels[k - 1] = "error"
                levels[i - 1] = "error"
                traceback = 0
            elif "Warning:" in line:
                warnings.append(i)
                levels[i - 1] = "warning"
            elif traceback:
                levels[i - 1] = "error"
        else:
            if R_ERROR.match(line):
                errors.append(i)
                levels[i - 1] = "error"
            elif line.startswith("Execution halted"):
                if not errors:
                    errors.append(i)
                levels[i - 1] = "error"
            elif line.startswith("Warning"):
                warnings.append(i)
                levels[i - 1] = "warning"
        if not traceback and levels[i - 1] not in ("error", "warning") and CREATED_NOTE.match(line):
            levels[i - 1] = "note"
            notes.append(i)
    error_set = set(errors)
    heads = sorted(errors + warnings)
    issues = [{"kind": "error" if n in error_set else "warning", "line": n, "text": lines[n - 1], "code": None,
               "continuation": [], "context": [n, n], "actionable": True} for n in heads[:MAX_ISSUES]]
    return {"levels": levels, "spans": {},
            "counts": {"errors": len(errors), "warnings": len(warnings), "notes": len(notes), "notable": 0},
            "actionable": {"errors": len(errors), "warnings": len(warnings)},
            "issues": issues, "exempted": [], "realTime": "", "outputs": outputs,
            "lineNumbers": {"error": errors, "warning": warnings, "note": notes, "notable": []}}


# ---------------------------------------------------------------------------
# Reading with an incremental cache
# ---------------------------------------------------------------------------

def _read(path: str) -> Tuple[List[str], Analysis, float]:
    """(lines, analysis, mtime), re-using the cache when the file grew."""
    st = os.stat(path)
    with _LOCK:
        entry = _CACHE.get(path)
        if entry and entry["size"] == st.st_size and entry["mtime_ns"] == st.st_mtime_ns:
            return entry["all"], entry["analysis"], st.st_mtime
        grew = bool(entry and entry["size"] < st.st_size and entry["mtime_ns"] <= st.st_mtime_ns)
        with open(path, "rb") as handle:
            # A re-run overwrites the log, and a bigger, newer file is then not
            # an append. Only read incrementally when the cached head bytes are
            # still the file's head.
            incremental = grew and handle.read(len(entry["head"])) == entry["head"]
            handle.seek(entry["offset"] if incremental else 0)
            data = handle.read()
        if incremental:
            READ_COUNTER["incremental"] += 1
            lines = list(entry["lines"])
            analysis = entry["analysis"]
            text = entry["tail"] + jsonio.decode_utf8(data)
            offset = entry["offset"] + len(data)
            head = entry["head"]
        else:
            READ_COUNTER["full"] += 1
            lines = []
            analysis = Analysis()
            text = jsonio.decode_utf8(data)
            offset = len(data)
            head = data[:HEAD_BYTES]
        if "\r" in text:
            text = text.replace("\r\n", "\n")
        parts = text.split("\n") if text else [""]
        tail = parts.pop()
        lines.extend(parts)
        complete = len(lines)
        all_lines = lines + [tail] if tail else lines
        analysis.feed(all_lines, complete)
        _CACHE.pop(path, None)
        _CACHE[path] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "lines": lines, "all": all_lines,
                        "offset": offset, "tail": tail, "head": head, "analysis": analysis}
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)
        return all_lines, analysis, st.st_mtime


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        _SUMMARY_CACHE.clear()


def cached_summary(path: Optional[str], language: str = "sas", size=None, mtime=None) -> Optional[dict]:
    """{counts, actionable, realTime, outputs} for run status; None when missing."""
    if not path:
        return None
    if size is None or mtime is None:
        if not os.path.isfile(path):
            return None
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    with _LOCK:
        entry = _SUMMARY_CACHE.get(path)
        if entry and entry["language"] == language and entry["size"] == size and entry["mtime"] == mtime:
            return entry["summary"]
        lines, analysis, _ = _read(path)
        res = analysis.result(lines) if language == "sas" else code_log_result(lines, language)
        summary = {k: res[k] for k in ("counts", "actionable", "realTime", "outputs")}
        _SUMMARY_CACHE.pop(path, None)
        _SUMMARY_CACHE[path] = {"size": size, "mtime": mtime, "language": language, "summary": summary}
        while len(_SUMMARY_CACHE) > SUMMARY_CACHE_MAX:
            _SUMMARY_CACHE.popitem(last=False)
        return summary


def summarize(path: Optional[str], size=None, mtime=None) -> Optional[dict]:
    return cached_summary(path, "sas", size, mtime)


def code_summary(path: Optional[str], language: str, size=None, mtime=None) -> Optional[dict]:
    return cached_summary(path, language, size, mtime)


def load(path: Optional[str], tail: int = 0, language: str = "sas") -> dict:
    """The log viewer payload."""
    tail = int(tail or 0)
    payload = {"found": False, "logPath": path, "modifiedAt": "", "lineCount": 0,
               "counts": {"errors": 0, "warnings": 0, "notes": 0, "notable": 0},
               "actionable": {"errors": 0, "warnings": 0}, "issues": [], "lines": [],
               "lineNumbers": {"error": [], "warning": [], "note": [], "notable": []},
               "truncated": False, "truncationNote": "", "outputs": [], "realTime": "",
               "exempted": [], "notableCriteria": [dict(c) for c in NOTABLE_CRITERIA_PAYLOAD], "tail": tail}
    if not path or not os.path.isfile(path):
        payload["message"] = "No log is available for this program."
        return payload
    with _LOCK:
        lines, analysis, mtime = _read(path)
        result = analysis.result(lines) if language == "sas" else code_log_result(lines, language)
        levels = list(result["levels"])
        spans = dict(result["spans"])
    if language != "sas":
        payload["notableCriteria"] = []
    total = len(lines)
    payload.update({
        "found": True, "lineCount": total, "modifiedAt": util.iso_from_epoch(mtime),
        "counts": result["counts"], "actionable": result["actionable"], "issues": result["issues"],
        "outputs": result["outputs"], "realTime": result["realTime"], "exempted": result["exempted"],
        "lineNumbers": result["lineNumbers"],
    })
    if tail > 0:
        indices = range(max(0, total - tail), total)
    elif total > MAX_LINES:
        head = MAX_LINES // 2
        indices = list(range(head)) + list(range(total - (MAX_LINES - head), total))
        payload["truncated"] = True
        payload["truncationNote"] = (f"Displayed the first {head:,} and last {MAX_LINES - head:,} lines; "
                                     f"{total - MAX_LINES:,} middle lines are omitted.")
    else:
        indices = range(total)
    rows = []
    for i in indices:
        n = i + 1
        text = lines[i]
        row = {"n": n, "t": text, "l": levels[i] if i < len(levels) else "plain"}
        if len(text) > MAX_LINE_CHARS:
            row["t"] = f"{text[:MAX_LINE_CHARS]} ... [truncated, {len(text) - MAX_LINE_CHARS:,} more characters]"
            row["cut"] = True
            payload["truncated"] = True
            payload["truncationNote"] = payload["truncationNote"] or \
                f"One or more log lines were truncated above {MAX_LINE_CHARS:,} characters."
        if n in spans:
            row["spans"] = spans[n]
        rows.append(row)
    payload["lines"] = rows
    return payload
