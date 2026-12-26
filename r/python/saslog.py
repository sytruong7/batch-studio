# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - SAS log classification for the log viewer and run status.

The SAS log patterns, exemptions, continuation parsing, issue counts,
match spans, viewer payload and read cache are adapted from DoLoup.
Differences: exemptions are recorded in the payload instead of print()ed, and
the payload uses short line keys (n, t, l).
"""

from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

MAX_LINES = 50_000
MAX_LINE_CHARS = 10_000
CACHE_MAX = 64
MAX_ISSUES = 500
HEAD_BYTES = 4096

IGNORED_WARNING_PREFIX = "WARNING: Unable to copy SASUSER registry to WORK registry."
IGNORED_ERROR_SUBSTRING = "ERROR: Errors printed on pages"
EXEMPT_ERROR_PREFIX = "ERROR: Insufficient authorization to access"
ERROR_PLAIN = re.compile(r"^ERROR:")
ERROR_NUMERIC = re.compile(r"^ERROR\s+([0-9][0-9A-Za-z-]*)(?=\s|:|$)")
WARNING_PLAIN = re.compile(r"^WARNING:")
NOTE_PLAIN = re.compile(r"^NOTE:")
SAS_SYSTEM = re.compile(r"\s+The SAS System\s+")
LINE_NUMBER_PREFIX = re.compile(r"^\d+\s*")
STEP_BOUNDARY = re.compile(r"^(\d+)(\s+)\*\*\*")
ECHO_STEP = re.compile(r"^\d+\s+(?:data|proc)\b", re.I)
REAL_TIME = re.compile(r"\breal\s+time\b\s*(.+?)\s*$", re.I)
ERROR_FLAG = re.compile(r"_error_\s*=\s*1\b", re.I)
PUT_ERROR = re.compile(r"%put\s+error:", re.I)
RTF_OUTPUT = re.compile(r"^NOTE: Writing (?:TAGSETS\.)?RTF Body file:\s*(.*)$", re.I)
PDF_OUTPUT = re.compile(r"^NOTE: Writing ODS PDF output to DISK:\s+(.+)$", re.I)
LISTING_OUTPUT = re.compile(r"^NOTE: (?:The )?(?:PROCEDURE PRINTTO|Listing) .*?file\s+(.+?\.(?:lst|txt|out))", re.I)

# DoLoup NOTABLE_NOTE_SEARCH_STRINGS -> SAS-01..SAS-16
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
NOTABLE_CRITERIA = [{"criterionId": f"SAS-{i:02d}", "condition": label, "pattern": needle, "priority": "High"}
                    for i, (needle, label) in enumerate(NOTABLE_NOTES, start=1)]

READ_COUNTER: Dict[str, int] = {"full": 0, "incremental": 0}
_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Line tests
# ---------------------------------------------------------------------------

def strip_number(line: str) -> str:
    raw = str(line or "")
    return LINE_NUMBER_PREFIX.sub("", raw, count=1) if raw[:1].isdigit() else raw


def is_error(line: str) -> bool:
    text = strip_number(line).lstrip()
    return bool(ERROR_PLAIN.match(text) or ERROR_NUMERIC.match(text))


def is_warning(line: str) -> bool:
    return bool(WARNING_PLAIN.match(strip_number(line).lstrip()))


def is_note(line: str) -> bool:
    return bool(NOTE_PLAIN.match(strip_number(line).lstrip()))


def error_code(line: str) -> Optional[str]:
    match = ERROR_NUMERIC.match(strip_number(line).lstrip())
    return match.group(1) if match else None


def notable_matches(line: str) -> List[Tuple[int, int, str, str]]:
    """[(start, end, criterionId, condition)] for a NOTE line; [] otherwise."""
    if not is_note(line):
        return []
    lower = line.lower()
    found = []
    for criterion in NOTABLE_CRITERIA:
        start = lower.find(criterion["pattern"])
        if start >= 0:
            found.append((start, start + len(criterion["pattern"]), criterion["criterionId"],
                          criterion["condition"]))
    return found


def actionable_kind(line: str) -> Tuple[str, str]:
    """('ERROR'|'WARNING'|'', exemption reason) - DoLoup _classify_log_issue_line."""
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
    has_error = is_error(text) or bool(ERROR_FLAG.search(text))
    warning_pos = _unquoted(text, "WARNING:")
    if has_error:
        return "ERROR", ""
    if warning_pos >= 0:
        return "WARNING", ""
    return "", ""


def _unquoted(text: str, token: str) -> int:
    start = 0
    while True:
        idx = text.find(token, start)
        if idx < 0:
            return -1
        if idx == 0 or text[idx - 1] != '"':
            return idx
        start = idx + len(token)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _context(lines: List[str], index: int) -> List[int]:
    """[first, last] 1-based lines around an issue: from the nearest step
    boundary (DoLoup's `<n>         ***`) or echoed DATA/PROC above, max 30
    lines up, to 2 lines below."""
    start = max(0, index - 3)
    for j in range(index, max(-1, index - 30), -1):
        raw = lines[j].lstrip()
        boundary = STEP_BOUNDARY.match(raw)
        if (boundary and len(boundary.group(2)) == 9) or ECHO_STEP.match(raw):
            start = j
            break
    return [start + 1, min(len(lines), index + 3)]


class Analysis:
    """One pass over a log, resumable after an append.

    A head is an ERROR / WARNING / NOTE line; blank or indented lines after it
    continue it and take its level (DoLoup's _parse_sas_*_entries_from_lines).
    feed() re-processes from the last head, because lines appended later may
    still be its continuation, so a growing log costs only its new lines.
    """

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
        """Forget everything from 1-based line start+1 on."""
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
        levels, heads, cont = self.levels, self.heads, self.cont
        cur_head, cur_level = 0, "plain"
        last_head_index = -1
        for idx in range(start, len(lines)):
            raw = lines[idx]
            n = idx + 1
            text = LINE_NUMBER_PREFIX.sub("", raw, count=1) if raw[:1].isdigit() else raw
            text = text.lstrip()
            kind = ""
            first = text[:1]
            if first == "E" and (ERROR_PLAIN.match(text) or ERROR_NUMERIC.match(text)):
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
                    hits = notable_matches(raw)
                    if hits:
                        self.flagged.append(n)
                        self.spans[n] = [[s, e, cid] for s, e, cid, _ in hits]
                        cur_level = "note_flagged"
                    else:
                        cur_level = "note"
                    if text.startswith("NOTE: Writing"):
                        for pattern, name in ((RTF_OUTPUT, "rtf"), (PDF_OUTPUT, "pdf")):
                            match = pattern.match(text)
                            if match:
                                path = match.group(1).strip()
                                if not path and idx + 1 < len(lines):
                                    path = strip_number(lines[idx + 1]).strip()
                                path = path.rstrip(").").strip()
                                if path:
                                    self.outputs.append((n, {"kind": name, "path": path,
                                                             "exists": os.path.isfile(path)}))
                else:
                    cur_level = kind
                levels.append(cur_level)
            elif cur_head and (not raw.strip() or raw[:1].isspace()):
                levels.append(cur_level)
                if raw.strip():
                    cont[cur_head].append(n)
            else:
                cur_head, cur_level = 0, "plain"
                last_head_index = -1
                levels.append("sas_system" if "The SAS System" in raw and SAS_SYSTEM.search(raw) else "plain")
            if "ERROR" in raw or "WARNING:" in raw or ("_" in raw and ERROR_FLAG.search(raw)):
                act, reason = actionable_kind(raw)
                if act:
                    self.act[act].append(n)
                elif reason:
                    self.exempted.append((n, reason))
            if "real time" in raw:
                match = REAL_TIME.search(raw)
                if match:
                    self.real_time.append((n, match.group(1).strip()))
        resume = last_head_index if last_head_index >= 0 else len(lines)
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
    """Classify every line and collect counts, issues and outputs."""
    return Analysis().feed(lines, len(lines)).result(lines)


def classify_lines(lines: List[str]) -> List[str]:
    return list(analyse(lines)["levels"])


# ---------------------------------------------------------------------------
# Reading with an incremental cache
# ---------------------------------------------------------------------------

def _read(path: str) -> Tuple[List[str], Analysis, int]:
    """(lines, analysis, mtime_ns), re-using the cache when the file grew."""
    st = os.stat(path)
    with _LOCK:
        entry = _CACHE.get(path)
    if entry and entry["size"] == st.st_size and entry["mtime_ns"] == st.st_mtime_ns:
        return entry["all"], entry["analysis"], st.st_mtime_ns
    grew = bool(entry and entry["size"] < st.st_size and entry["mtime_ns"] <= st.st_mtime_ns)
    with open(path, "rb") as handle:
        # A re-run overwrites the log, and a bigger, newer file is then not an
        # append. Only read incrementally when the cached head bytes are still
        # the file's head (DoLoup's _incremental_read_log assumes append).
        incremental = grew and handle.read(len(entry["head"])) == entry["head"]
        handle.seek(entry["offset"] if incremental else 0)
        data = handle.read()
    if incremental:
        READ_COUNTER["incremental"] += 1
        lines = entry["lines"]
        analysis = entry["analysis"]
        text = entry["tail"] + data.decode("utf-8", errors="replace")
        offset = entry["offset"] + len(data)
        head = entry["head"]
    else:
        READ_COUNTER["full"] += 1
        lines = []
        analysis = Analysis()
        text = data.decode("utf-8", errors="replace")
        offset = len(data)
        head = data[:HEAD_BYTES]
    parts = text.split("\n")
    tail = parts.pop()                       # partial last line (no newline yet)
    lines.extend(p[:-1] if p.endswith("\r") else p for p in parts)
    complete = len(lines)
    all_lines = lines + [tail] if tail else lines
    analysis.feed(all_lines, complete)
    with _LOCK:
        _CACHE[path] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "lines": lines, "all": all_lines,
                        "offset": offset, "tail": tail, "head": head, "analysis": analysis}
        _CACHE.move_to_end(path)
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)
    return all_lines, analysis, st.st_mtime_ns


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def summarize(path: str) -> dict:
    """{counts, actionable, realTime, outputs} for run status. {} when missing."""
    if not path or not os.path.isfile(path):
        return {}
    lines, analysis, _ = _read(path)
    result = analysis.result(lines)
    return {k: result[k] for k in ("counts", "actionable", "realTime", "outputs")}


def load(path: str, tail: int = 0) -> dict:
    """The log viewer API payload."""
    payload = {"found": False, "logPath": path, "modifiedAt": "", "lineCount": 0,
               "counts": {"errors": 0, "warnings": 0, "notes": 0, "notable": 0},
               "actionable": {"errors": 0, "warnings": 0}, "issues": [], "lines": [],
               "lineNumbers": {"error": [], "warning": [], "note": [], "notable": []},
               "truncated": False, "truncationNote": "", "outputs": [], "realTime": "",
               "exempted": [], "notableCriteria": [{k: c[k] for k in ("criterionId", "condition", "pattern")}
                                                   for c in NOTABLE_CRITERIA], "tail": int(tail or 0)}
    if not path or not os.path.isfile(path):
        payload["message"] = "No log is available for this program."
        return payload
    lines, analysis, mtime_ns = _read(path)
    result = analysis.result(lines)
    total = len(lines)
    payload.update({
        "found": True, "lineCount": total,
        "modifiedAt": datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).astimezone().isoformat(),
        "counts": result["counts"], "actionable": result["actionable"], "issues": result["issues"],
        "outputs": result["outputs"], "realTime": result["realTime"], "exempted": result["exempted"],
        "lineNumbers": result["lineNumbers"],
    })
    if tail and tail > 0:
        indices = range(max(0, total - int(tail)), total)
    elif total > MAX_LINES:
        head = MAX_LINES // 2
        indices = list(range(head)) + list(range(total - (MAX_LINES - head), total))
        payload["truncated"] = True
        payload["truncationNote"] = (f"Displayed the first {head:,} and last {MAX_LINES - head:,} lines; "
                                     f"{total - MAX_LINES:,} middle lines are omitted.")
    else:
        indices = range(total)
    rows = []
    levels = result["levels"]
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
        if n in result["spans"]:
            row["spans"] = result["spans"][n]
        rows.append(row)
    payload["lines"] = rows
    return payload
