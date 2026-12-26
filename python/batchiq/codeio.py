# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - dataset evidence for R and Python programs.

R: bs_parse_code_io / bs_parse_code_log / bs_code_log_output in R/sasdeps.R.

The R code finds read/write calls with a PCRE pattern that uses recursion
((?&args)) and (*SKIP)(*F); Python's re has neither, so this module scans the
text by hand with the same rules:
  * '#' comments are removed outside quotes, line by line;
  * quoted strings ("..." / '...' with backslash escapes, no escaped newline)
    are skipped as a whole when looking for calls and assignments;
  * a call is [prefix::|prefix.]function, optional whitespace, then balanced
    parentheses that contain no bare quote or '#';
  * the first literal argument (or an identifier bound to a literal earlier in
    the file) with a dataset extension is the dataset.
"""

from __future__ import annotations

import bisect
import re
from typing import Dict, List, Optional

from . import util

DATASET_EXTS = {"csv", "tsv", "rds", "rda", "rdata", "xpt", "sas7bdat", "parquet", "feather",
                "pkl", "pickle", "dta", "sav", "por", "xlsx", "xls", "json"}
OUTPUT_EXTS = {"rtf"}
CODE_IO_FUNCTIONS = {
    "r": {
        "read": r"readRDS|read_sas|read_xpt|read_parquet|read\.csv|read_csv|load|fread|read\.table|read\.delim|"
                r"read\.csv2|read_delim|read_dta|read_sav|read_excel|read_xlsx|read_xls|read\.xlsx",
        "write": r"saveRDS|write_sas|write_xpt|write_parquet|write\.csv|write_csv|save|fwrite|write\.table|"
                 r"write\.csv2|write_delim|write_dta|write_sav|write_xlsx|write\.xlsx"},
    "python": {
        "read": r"read_sas|read_xport|read_parquet|read_csv|read_pickle|pyreadstat\.read_\w+|read_excel|read_feather",
        "write": r"to_parquet|to_csv|to_pickle|pyreadstat\.write_\w+|to_excel|to_feather"},
}
IDENTIFIER = {"r": r"(?:[A-Za-z_]|\.(?![0-9]))[\w.]*", "python": r"[A-Za-z_]\w*"}
PREFIX = r"(?:[A-Za-z_][\w.]*(?:::|\.))?"
QUOTED = r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"


def quoted_end(text: str, i: int) -> Optional[int]:
    """End (exclusive) of the quoted string starting at i, or None (QUOTED at i)."""
    q = text[i]
    if q not in "\"'":
        return None
    j = i + 1
    n = len(text)
    while j < n:
        c = text[j]
        if c == q:
            return j + 1
        if c == "\\":
            if j + 1 < n and text[j + 1] != "\n":
                j += 2
                continue
            return None
        j += 1
    return None


def strip_comment(line: str) -> str:
    """gsub(QUOTED(*SKIP)(*F)|#.*$, "", line)."""
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if c in "\"'":
            end = quoted_end(line, i)
            if end is not None:
                i = end
                continue
        if c == "#":
            return line[:i]
        i += 1
    return line


def args_end(text: str, i: int) -> Optional[int]:
    """End (exclusive) of balanced parentheses starting at text[i] == '(' (the (?&args) group)."""
    if i >= len(text) or text[i] != "(":
        return None
    j = i + 1
    n = len(text)
    while j < n:
        c = text[j]
        if c == ")":
            return j + 1
        if c == "(":
            end = args_end(text, j)
            if end is None:
                return None
            j = end
            continue
        if c in "\"'":
            end = quoted_end(text, j)
            if end is None:
                return None
            j = end
            continue
        if c == "#":
            return None
        j += 1
    return None


def _scan(text: str, matcher) -> List[tuple]:
    """Left-to-right non-overlapping matches, skipping quoted strings ((*SKIP)(*F))."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] in "\"'":
            end = quoted_end(text, i)
            if end is not None:
                i = end
                continue
        found = matcher(i)
        if found is not None:
            out.append(found)
            i = max(found[1], i + 1)
            continue
        i += 1
    return out


def split_args(inner: str) -> List[str]:
    quote = ""
    escaped = False
    depth = 0
    start = 0
    parts = []
    for i, ch in enumerate(inner):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(inner[start:i])
            start = i + 1
    parts.append(inner[start:])
    return parts


def _r_lines(text: str) -> List[str]:
    """strsplit(text, "\\n") - a trailing empty field is dropped."""
    if text == "":
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def file_ref(value: str) -> dict:
    from .sasdeps import make_ref
    name = util.path_name(value.replace("\\", "/"))
    ref = make_ref("FILE", name.lower())
    ref["label"] = name
    return ref


def parse_code_io(source: str, d: dict, language: str) -> dict:
    """Literal file arguments and simple path bindings, with original source lines."""
    from .sasdeps import deps_add
    identifier = IDENTIFIER[language]
    lines = [strip_comment(line) for line in _r_lines(source)]
    text = "\n".join(lines)
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line) + 1)

    # Bindings in source order; a later non-literal assignment invalidates an
    # earlier literal. Calls never borrow values assigned further down the file.
    assign_re = re.compile(r"(?:^|[;\n])[ \t]*(" + identifier + r")[ \t]*(?:<-|=(?!=))[ \t]*")
    literal_re = re.compile(QUOTED)
    tail_re = re.compile(r"[ \t]*(?:[;\n]|$)")

    def assign_at(i: int):
        if i != 0 and text[i] not in ";\n":
            return None
        m = assign_re.match(text, i)
        if not m:
            return None
        return (i, m.end(), m.group(1))

    bindings = []
    for start, end, name in _scan(text, assign_at):
        value = None
        lit = literal_re.match(text, end)
        if lit and lit.group(0) and tail_re.match(text, lit.end()):
            value = lit.group(0)[1:-1]
        bindings.append({"name": name, "at": start, "value": value})

    arg_name_re = re.compile(r"^\s*" + identifier + r"\s*=(?!=)\s*")
    full_quoted = re.compile("^" + QUOTED + "$")
    full_ident = re.compile("^" + identifier + "$")
    for kind, functions in CODE_IO_FUNCTIONS[language].items():
        head_re = re.compile(r"(?<![\w.])" + PREFIX + "(?:" + functions + r")\s*\(")

        def call_at(i: int):
            m = head_re.match(text, i)
            if not m:
                return None
            end = args_end(text, m.end() - 1)
            if end is None:
                return None
            return (i, end, m.end() - 1)

        for start, end, open_paren in _scan(text, call_at):
            inner = text[open_paren + 1:end - 1]
            values: List[str] = []
            for argument in split_args(inner):
                argument = arg_name_re.sub("", argument, count=1).strip(" \t\r\n")
                if full_quoted.match(argument):
                    values.append(argument[1:-1])
                elif full_ident.match(argument):
                    known = [b for b in bindings if b["name"] == argument and b["at"] < start]
                    if known and known[-1]["value"] is not None:
                        values.append(known[-1]["value"])
            if not values:
                continue
            paths = [v for v in values if util.file_ext(v).lower() in DATASET_EXTS]
            if not paths:
                continue
            value = paths[0].replace("\\", "/")
            if util.path_name(value):
                deps_add(d, kind, file_ref(value), "source", bisect.bisect_right(line_starts, start))
    return d


_CREATED = re.compile(r"^\s*Created:\s+(.+?)(\s+\(\d+ rows?, \d+ variables?\))?\s*$")
_READ_CREATED = re.compile(r"^\s*(Read|Created):\s+(.+?)(\s+\(\d+ rows?, \d+ variables?\))?\s*$")
_META_RDS = re.compile(r"(?i)/[^/]+/Meta/[^/]+\.rds$")


def code_log_output(line: str) -> Optional[dict]:
    m = _CREATED.match(line)
    if not m:
        return None
    path = m.group(1).replace("\\", "/")
    ext = util.file_ext(util.path_name(path)).lower()
    if ext not in OUTPUT_EXTS:
        return None
    return {"kind": ext, "path": path}


def parse_code_log(log_text: str, d: dict) -> dict:
    from .sasdeps import deps_add, make_ref
    for i, line in enumerate(_r_lines(log_text), start=1):
        m = _READ_CREATED.match(line)
        if not m:
            continue
        path = m.group(2).replace("\\", "/")
        if _META_RDS.search(path):
            continue
        output = code_log_output(line)
        if output is not None:
            label = util.path_name(output["path"])
            ref = make_ref("OUTPUT", label.lower())
            ref["label"] = label
            deps_add(d, "write", ref, "log", i)
            if output not in d["ods_outputs"]:
                d["ods_outputs"].append(output)
            continue
        label = util.path_name(path)
        if util.file_ext(label).lower() not in DATASET_EXTS:
            continue
        deps_add(d, "read" if m.group(1) == "Read" else "write", file_ref(path), "log", i)
    return d
