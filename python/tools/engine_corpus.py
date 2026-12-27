#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Differential parser corpus: the R edition's parsers are the oracle.

    python3 tools/engine_corpus.py make   [--seed 7] [--count 400]   write tests/parity/engine-inputs.json
    Rscript tools/engine_oracle.R --r-app ../r                  write tests/parity/engine-corpus.json
    python3 tools/engine_corpus.py check                               compare the Python parsers with it

The corpus holds generated SAS sources and logs, R and Python sources and
console logs (comments, quotes, macros, CRLF, Unicode, nested calls...).
engine_oracle.R runs the R edition's parsers on every input; check (and
tests/test_engine_corpus.py) runs the Python edition's and requires identical
output: statements, dataset evidence, librefs, warnings, log levels, issues,
spans, counts and outputs.
"""

from __future__ import annotations

import json
import os
import random
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from batchstudio import codeio, saslog, sasdeps  # noqa: E402

INPUTS = os.path.join(APP, "tests", "parity", "engine-inputs.json")
CORPUS = os.path.join(APP, "tests", "parity", "engine-corpus.json")

# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------

LIBS = ["sdtm", "adam", "raw", "work", "ad", "out", "SASHELP", "dictionary", "_x1", "lib2"]
MEMS = ["dm", "ae", "adsl", "adae", "class", "tables", "columns", "t_1", "Ünï", "x", "_null_", "end", "data"]


def ds(r):
    if r.random() < 0.3:
        return r.choice(MEMS)
    return f"{r.choice(LIBS)}.{r.choice(MEMS)}"


def ds_opts(r):
    return r.choice(["", "(keep=a b)", "(where=(x>1))", "(in=a)", "(rename=(a=b) drop=c)", "(label=\"x;y\")",
                     "(keep=a (b))", "(obs=5"])


def sas_statement(r):
    kind = r.randrange(26)
    if kind == 0:
        return f"data {ds(r)}{ds_opts(r)} {ds(r)};"
    if kind == 1:
        return f"  set {ds(r)}{ds_opts(r)} {ds(r)} end=eof nobs=n;"
    if kind == 2:
        return f"  merge {ds(r)}(in=a) {ds(r)}; by usubjid;"
    if kind == 3:
        return "run;" if r.random() < 0.8 else "quit;"
    if kind == 4:
        return f"proc sort data={ds(r)} out={ds(r)}; by x; run;"
    if kind == 5:
        return f"proc sort data={ds(r)}; by x; run;"
    if kind == 6:
        return f"proc means data={ds(r)} noprint; output out={ds(r)} mean=m; run;"
    if kind == 7:
        return f"proc append base={ds(r)} data={ds(r)}; run;"
    if kind == 8:
        return "proc sql;"
    if kind == 9:
        return (f"create table {ds(r)} as select * from {ds(r)}{ds_opts(r)} as a, {ds(r)} b "
                f"left join {ds(r)} c on a.x=c.x;")
    if kind == 10:
        return f"insert into {ds(r)} select * from {ds(r)} where x in (select y from {ds(r)});"
    if kind == 11:
        return f"libname {r.choice(LIBS)} \"/data/{r.choice(['sdtm', 'adam', 'Raw', 'a b'])}\" access=readonly;"
    if kind == 12:
        return f"libname {r.choice(LIBS)} (\"/a\" \"/b\");"
    if kind == 13:
        value = r.choice(["raw", "adam", '"sdtm"', "work"])
        return f"%let {r.choice(['src', 'lib', 'out'])} = {value};"
    if kind == 14:
        return f"data &{r.choice(['src', 'lib', 'nope'])}..{r.choice(MEMS)}; set &lib..x; run;"
    if kind == 15:
        return "/* block ; comment " + r.choice(["", "data x.y;", "\n multi\n line"]) + " */"
    if kind == 16:
        return r.choice(["* statement comment;", "%* macro comment;", "  *comment with 'quote;"])
    if kind == 17:
        return f"x = 'a;b' || \"c;d\"; y = \"unclosed"
    if kind == 18:
        return f"proc freq data={ds(r)}; tables a / out={ds(r)}; run;"
    if kind == 19:
        return f"data _null_; set {ds(r)}; put x; run;"
    if kind == 20:
        return f"from {ds(r)} join {ds(r)};"
    if kind == 21:
        return "select a, b from connection to odbc (select * from t);"
    if kind == 22:
        return f"update {ds(r)}; modify {ds(r)};"
    if kind == 23:
        return f"data {ds(r)};\n  set {ds(r)}\n    {ds(r)};\nrun cancel;"
    if kind == 24:
        return "   \t\x0b ;;  ; "
    return f"data ünï_{r.randrange(9)}; set {ds(r)}; label x='é;'; run;"


def sas_source(r):
    lines = [sas_statement(r) for _ in range(r.randrange(1, 18))]
    text = "\n".join(lines)
    if r.random() < 0.2:
        text = text.replace("\n", "\r\n")
    return text + ("\n" if r.random() < 0.8 else "")


def log_line(r):
    k = r.randrange(32)
    two = f"{r.choice(['SDTM', 'ADAM', 'work', 'Raw'])}.{r.choice(['DM', 'AE', 'ADSL', 'X_1'])}"
    num = str(r.randrange(1, 300)).ljust(r.choice([1, 3, 10]))
    return [
        f"NOTE: There were {r.randrange(9)} observations read from the data set {two}.",
        f"NOTE: There was 1 observation read from the data set {two}.",
        f"NOTE: The data set {two} has {r.randrange(99)} observations and {r.randrange(9)} variables.",
        f"NOTE: Table {two} created, with {r.randrange(9)} rows and 2 columns.",
        f"NOTE: Appending {two} to {two}.",
        f"NOTE: Copying {two} to {two} (memtype=DATA).",
        f"NOTE: Libref {r.choice(['SDTM', 'ADAM', 'raw'])} was successfully assigned as follows:",
        "      Engine:        V9",
        "      Physical Name: " + r.choice(["/data/sdtm", "C:\\\\Data\\\\ADaM\\\\", "//srv/share/x", "/data/adam/"]),
        "NOTE: Writing RTF Body file: " + r.choice(["/out/t.rtf", "", "C:\\out\\t_ae.rtf).", "/out/wrapped"]),
        "NOTE: Writing TAGSETS.RTF Body file:",
        "      /out/" + r.choice(["second.rtf", "cont", "x"]),
        "NOTE: Writing ODS PDF output to DISK: /out/f.pdf",
        f"{num} data work.a; set x.y;",
        f"{num}         ***",
        "ERROR: Variable " + r.choice(["X", "Ünï"]) + " not found.",
        f"ERROR {r.choice(['22-322', '180-322', '76'])}: Syntax error.",
        "ERROR:no space",
        "ERRORS are not heads",
        "WARNING: Something " + r.choice(["odd", "with \"WARNING: quoted\""]) + ".",
        '   "WARNING: quoted" text',
        "WARNING: Unable to copy SASUSER registry to WORK registry.",
        "NOTE: Variable " + r.choice(["X is uninitialized.", "Y has 0 observations.", "merge statement repeats",
                                       "Division by zero detected", "values have been converted to char"]),
        "%put ERROR: echo only;",
        "ERROR: Insufficient authorization to access /x.",
        "ERROR: Errors printed on pages 3.",
        "_ERROR_=1 _N_=2",
        "      real time           " + r.choice(["0.01 seconds", "1:02.03", "  "]),
        "1                          The SAS System          10:00 Friday",
        r.choice(["", "   ", "\t continuation", "  more detail"]),
        f"{r.randrange(9)}{r.choice(['', ' ', '  '])}NOTE: numbered note",
        r.choice(["ünïcödé plain", "x" * r.choice([5, 10050]), "plain text"]),
    ][k]


def sas_log(r):
    return [log_line(r) for _ in range(r.randrange(1, 60))]


def code_call(r, lang):
    fn = r.choice(["readRDS", "read.csv", "read_csv", "readr::read_csv", "haven::read_xpt", "data.table::fread",
                   "saveRDS", "write.csv", "write.csv2", "readxl::read_excel", "load", "save", "fwrite"]
                  if lang == "r" else
                  ["pd.read_csv", "read_csv", "df.to_csv", "pyreadstat.read_sas7bdat", "pd.read_parquet",
                   "x.to_parquet", "read_excel", "to_pickle", "pd.read_sas"])
    path = r.choice(["dm.rds", "a.csv", "ADSL.XPT", "x.txt", "dir/sub/ae.parquet", "C:\\\\data\\\\b.csv", "",
                     "out.sas7bdat", "f.feather", "t.json", "noext"])
    arg = r.choice([f'"{path}"', f"'{path}'", "src", "file = src", "path=src", f'file.path("{path}")', "x"])
    extra = r.choice(["", ", row.names = FALSE", ", sep = ','", ", na = '#'", ", (1, 2)", ',\n    index=False',
                      ", f(x, 'y')"])
    return f"{fn}({arg}{extra})" if r.random() < 0.85 else f"{fn} ({arg}{extra})"


def code_source(r, lang):
    lines = []
    for _ in range(r.randrange(1, 14)):
        k = r.randrange(9)
        if k == 0:
            name = r.choice(["src", "path", "x", ".hidden", "src2"])
            value = r.choice(['"raw.csv"', "'dm.rds'", "paste0('a', '.csv')", '"b.parquet" # note', "other"])
            lines.append(f"{name} {'<-' if lang == 'r' else '='} {value}")
        elif k == 1:
            lines.append("# comment read.csv(\"no.csv\")")
        elif k == 2:
            lines.append(f"y <- {code_call(r, lang)}" if lang == "r" else f"y = {code_call(r, lang)}")
        elif k == 3:
            lines.append(code_call(r, lang) + r.choice(["", "  # trailing", "; z = 1"]))
        elif k == 4:
            inside = r.choice(["read.csv('x.csv')", "ok"])
            lines.append(f'msg = "hash # inside {inside}"')
        elif k == 5:
            lines.append(f"if (x == 1) {code_call(r, lang)}")
        elif k == 6:
            lines.append(f"f({code_call(r, lang)}, {code_call(r, lang)})")
        elif k == 7:
            lines.append('s = "unclosed ' + code_call(r, lang))
        else:
            lines.append("")
    return "\n".join(lines) + ("\n" if r.random() < 0.7 else "")


def code_log(r, lang):
    out = []
    for _ in range(r.randrange(1, 25)):
        k = r.randrange(14)
        p = r.choice(["/s/dm.rds", "C:\\s\\ae.csv", "/s/out/t.rtf", "/lib/R/pkg/Meta/package.rds", "/s/x.txt",
                      "/s/a.parquet", "/s/b.xpt"])
        out.append([
            f"Read: {p}", f"Created: {p} ({r.randrange(9)} rows, 3 variables)", f"  Created:   {p}  ",
            "Traceback (most recent call last):", '  File "x.py", line 3, in <module>', "ValueError: boom",
            "UserWarning: careful", "Error in f(): boom", "Execution halted", "Warning message:",
            "Warning: something", "plain output", "", f"Read: {p} (1 row, 1 variable)"][k])
    return out


def make(seed: int, count: int) -> dict:
    r = random.Random(seed)
    corpus = {"sas_sources": [], "sas_logs": [], "code_sources": [], "code_logs": []}
    for _ in range(count):
        corpus["sas_sources"].append(sas_source(r))
        corpus["sas_logs"].append(sas_log(r))
        lang = r.choice(["r", "python"])
        corpus["code_sources"].append({"language": lang, "text": code_source(r, lang)})
        lang = r.choice(["r", "python"])
        corpus["code_logs"].append({"language": lang, "lines": code_log(r, lang)})
    return corpus


# ---------------------------------------------------------------------------
# The Python side, in the oracle's output shape
# ---------------------------------------------------------------------------

def deps_out(d: dict) -> dict:
    def bucket(b):
        return [{"key": ev["key"], "label": ev["label"], "libref": ev["libref"], "sources": list(ev["sources"]),
                 "line": ev["line"]} for ev in b.values()]
    io = d["io"]
    return {"reads": bucket(d["reads"]), "writes": bucket(d["writes"]),
            "io": [[io["line"][i], io["kind"][i], io["label"][i], io["key"][i]] for i in range(len(io["line"]))],
            "warnings": list(d["warnings"]), "outputs": [dict(o) for o in d["ods_outputs"]]}


def analysis_out(res: dict) -> dict:
    spans = []
    for n in sorted(res["spans"]):
        for s, e, cid in res["spans"][n]:
            spans.append([n, s, e, cid])
    return {"levels": list(res["levels"]), "spans": spans, "counts": res["counts"], "actionable": res["actionable"],
            "issues": res["issues"], "exempted": res["exempted"], "realTime": res["realTime"],
            "outputs": res["outputs"], "lineNumbers": res["lineNumbers"]}


def python_outputs(inputs: dict) -> dict:
    out = {"statements": [], "sources": [], "logs": [], "analyses": [], "code_sources": [], "code_logs": [],
           "code_results": []}
    for text in inputs["sas_sources"]:
        out["statements"].append([[line, stmt] for line, stmt in sasdeps.split_statements(text)])
        d = sasdeps.new_deps("p.sas", "/s/p.sas")
        librefs = sasdeps.parse_source(text, d, {"SHARED": "/shared"})
        res = deps_out(d)
        res["librefs"] = [[k, librefs[k]] for k in sorted(librefs)]
        out["sources"].append(res)
    for lines in inputs["sas_logs"]:
        d = sasdeps.new_deps("p.sas", "/s/p.sas")
        sasdeps.parse_log("\n".join(lines), d)
        out["logs"].append(deps_out(d))
        out["analyses"].append(analysis_out(saslog.analyse(lines)))
    for item in inputs["code_sources"]:
        d = sasdeps.new_deps("p", "/s/p")
        codeio.parse_code_io(item["text"], d, item["language"])
        out["code_sources"].append(deps_out(d))
    for item in inputs["code_logs"]:
        d = sasdeps.new_deps("p", "/s/p")
        codeio.parse_code_log("\n".join(item["lines"]), d)
        out["code_logs"].append(deps_out(d))
        out["code_results"].append(analysis_out(saslog.code_log_result(item["lines"], item["language"])))
    return out


def first_diff(a, b, path="$"):
    if type(a) is not type(b):
        return f"{path}: {type(a).__name__} {a!r} vs {type(b).__name__} {b!r}"
    if isinstance(a, dict):
        if list(a) != list(b):
            return f"{path}: keys {list(a)} vs {list(b)}"
        for k in a:
            d = first_diff(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} vs {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    return None if a == b else f"{path}: {a!r} vs {b!r}"


def check(corpus_path: str = CORPUS, limit: int = 20):
    with open(corpus_path, encoding="utf-8") as handle:
        corpus = json.load(handle)
    got = python_outputs(corpus["inputs"])
    problems = []
    for section, expected in corpus["outputs"].items():
        for i, (e, g) in enumerate(zip(expected, got[section])):
            d = first_diff(g, e)
            if d:
                problems.append(f"{section}[{i}] {d}")
        if len(expected) != len(got[section]):
            problems.append(f"{section}: {len(got[section])} outputs vs {len(expected)}")
    return problems[:limit], len(problems)


def main(argv) -> int:
    if argv[:1] == ["make"]:
        seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 7
        count = int(argv[argv.index("--count") + 1]) if "--count" in argv else 400
        with open(INPUTS, "w", encoding="utf-8") as handle:
            json.dump(make(seed, count), handle, ensure_ascii=False)
        print(f"wrote {INPUTS}")
        return 0
    if argv[:1] == ["check"]:
        problems, total = check()
        for p in problems:
            print(p[:400])
        print("identical" if not total else f"{total} difference(s)")
        return 1 if total else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
