#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Case scripts for the R-recorded goldens (tests/parity/r-*.json).

    python3 tools/parity_cases.py --out tests/parity/cases
    Rscript tools/make_r_goldens.R --r-app ../r --cases tests/parity/cases --out tests/parity

Each case is a request script in the golden step format (see
tests/parity_replay.py). make_r_goldens.R replays it through the R edition's
bs_handle_request() and records the normalised replies; tests/test_parity.py
replays the recorded goldens through the Python edition.

Extra fields understood by both replayers:
    case.config        {server_roots, admins}: context overrides (<tmp> substituted)
    step.user          the server-provided user (R: session$user)
    step.project       "log-summary" | "drop:<k1>,<k2>" (drop keys before comparing)
    step.fullText      compare text replies in full (no export contract)
    do: env            {name, value}: set an environment variable (<tmp>/<root> substituted)
    do: sleep          {seconds}
"""

from __future__ import annotations

import argparse
import json
import os
import shutil

XYZ = {
    "pgm/setup.sas": '/* Study setup */\nlibname raw  "<tmp>/data/raw" access=readonly;\nlibname sdtm "<tmp>/data/sdtm";\n'
                     'libname adam "<tmp>/data/adam";\n',
    "pgm/sdtm/ts.sas": "data sdtm.ts;\n  set raw.protocol;\nrun;\n",
    "pgm/sdtm/dm.sas": "* Demographics;\nproc sort data=raw.demog out=work.demog; by usubjid; run;\n"
                       "data sdtm.dm(label=\"Demographics\");\n  merge work.demog(in=a) raw.rand;\n  by usubjid;\n  if a;\nrun;\n",
    "pgm/sdtm/ex.sas": "data sdtm.ex;\n  set raw.dosing end=eof;\nrun;\n",
    "pgm/sdtm/ae.sas": "%let src = raw;\ndata sdtm.ae;\n  set &src..adverse;\nrun;\n",
    "pgm/adam/adsl.sas": "data adam.adsl;\n  merge sdtm.dm sdtm.ex;\n  by usubjid;\nrun;\n",
    "pgm/adam/adae.sas": "proc sql;\n  create table adam.adae as\n  select * from sdtm.ae a\n  left join adam.adsl b on a.usubjid=b.usubjid;\nquit;\n",
    "pgm/adam/adtte.sas": "data adam.adtte;\n  set adam.adsl adam.adae;\nrun;\n",
    "pgm/tlf/t_ae.sas": "libname ad \"<tmp>/data/adam\";\nproc freq data=ad.adae;\n  tables aesoc / out=work.t_ae;\nrun;\n",
    "pgm/tlf/l_ae.sas": "proc print data=adam.adae;\nrun;\n",
}
ORDER = ["ts.sas", "dm.sas", "ex.sas", "ae.sas", "adsl.sas", "adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas"]


def writes(files, base="<root>"):
    return [{"do": "write", "path": f"{base}/{k}", "text": v} for k, v in files.items()]


def req(name, method, path, body=None, query=None, **extra):
    step = {"name": name, "method": method, "path": path}
    if body is not None:
        step["body"] = body
    if query is not None:
        step["query"] = query
    step.update(extra)
    return step


def case_sas_runs():
    files = dict(XYZ)
    files["pgm/sdtm/dm.sas"] = "/* fake: error=1 */\n" + files["pgm/sdtm/dm.sas"]
    steps = writes(files) + [{"do": "fake_sas"}]
    steps += [
        req("scan", "POST", "/api/scan", {"root": "<root>", "name": "  Study\tXYZ 101  "}),
        req("studies", "GET", "/api/studies"),
        req("run skip dependents", "POST", "/api/runs", {"root": "<root>", "programs": ORDER}),
        {"do": "wait_run"},
        req("record skip dependents", "GET", "/api/runs/<lastRun>"),
        req("progress all", "GET", "/api/runs/<lastRun>/progress", query={"offset": "0"}),
        req("progress bad offset", "GET", "/api/runs/<lastRun>/progress", query={"offset": "-1"}),
        req("progress huge offset", "GET", "/api/runs/<lastRun>/progress", query={"offset": "99999999999999999999"}),
        req("run stop", "POST", "/api/runs", {"root": "<root>", "programs": ORDER,
                                               "options": {"failurePolicy": "stop"}}),
        {"do": "wait_run"},
        req("record stop", "GET", "/api/runs/<lastRun>"),
        req("run continue waves", "POST", "/api/runs", {"root": "<root>", "programs": ORDER,
                                                         "options": {"failurePolicy": "continue",
                                                                     "executionMode": "waves", "maxWorkers": 3}}),
        {"do": "wait_run"},
        req("record continue", "GET", "/api/runs/<lastRun>"),
        req("bad policy", "POST", "/api/runs", {"root": "<root>", "programs": ORDER, "options": {"failurePolicy": "x"}}),
        req("bad mode", "POST", "/api/runs", {"root": "<root>", "programs": ORDER, "options": {"executionMode": "x"}}),
        req("no programs", "POST", "/api/runs", {"root": "<root>", "programs": []}),
        req("unknown program", "POST", "/api/runs", {"root": "<root>", "programs": ["nope.sas"]}),
        req("order violations", "POST", "/api/runs", {"root": "<root>", "programs": ["adsl.sas", "dm.sas"]}),
        req("confirmed violations", "POST", "/api/runs", {"root": "<root>", "programs": ["adsl.sas", "dm.sas"],
                                                          "confirmViolations": True}),
        {"do": "wait_run"},
        req("record confirmed", "GET", "/api/runs/<lastRun>"),
        {"do": "write", "path": "<root>/.batchstudio/status.json", "text": '{"ts.sas": "Production", "ex.sas": "QC"}'},
        req("production only", "POST", "/api/runs", {"root": "<root>", "programs": ["ts.sas", "ex.sas"],
                                                     "options": {"productionOnly": True}}),
        {"do": "wait_run"},
        req("record production", "GET", "/api/runs/<lastRun>"),
        req("production none", "POST", "/api/runs", {"root": "<root>", "programs": ["ex.sas"],
                                                     "options": {"productionOnly": True}}),
        req("run list", "GET", "/api/runs", query={"root": "<root>"}),
        req("run list program", "GET", "/api/runs", query={"root": "<root>", "program": "ts.sas", "limit": "2"}),
        req("run list user", "GET", "/api/runs", query={"root": "<root>", "user": "nobody"}),
        req("scan after runs", "POST", "/api/scan", {"root": "<root>"}),
        req("log dm", "GET", "/api/log", query={"path": "<root>/pgm/sdtm/dm.log"}),
        req("log dm tail", "GET", "/api/log", query={"path": "<root>/pgm/sdtm/dm.log", "tail": "3"}),
        req("program-info", "GET", "/api/program-info", query={"root": "<root>"}),
        req("unknown run", "GET", "/api/runs/r-00000000-000000-0000"),
        req("cancel unknown", "POST", "/api/runs/r-00000000-000000-0000/cancel"),
        req("runs unknown", "GET", "/api/runs/a/b/c"),
    ]
    # Run ids carry the second they were created: keep runs a second apart so
    # the newest-first history order is deterministic in both editions.
    spaced = []
    for step in steps:
        spaced.append(step)
        if step.get("do") == "wait_run":
            spaced.append({"do": "sleep", "seconds": 1.1})
    for step in spaced:
        if step.get("name") == "program-info":
            step["project"] = "drop:size"
    return {"case": "r-sas-runs", "tz": "America/New_York", "steps": spaced}


def case_cancel_conflict():
    files = {"pgm/a.sas": "/* fake: sleep=6 */\ndata work.a; x=1; run;\n", "pgm/b.sas": "data work.b; set work.a; run;\n"}
    steps = writes(files) + [{"do": "fake_sas"}]
    steps += [
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("start", "POST", "/api/runs", {"root": "<root>", "programs": ["a.sas", "b.sas"]}),
        {"do": "sleep", "seconds": 3},
        req("conflict", "POST", "/api/runs", {"root": "<root>", "programs": ["b.sas"]}, project="drop:activeRunId"),
        req("cancel", "POST", "/api/runs/<lastRun>/cancel"),
        {"do": "wait_run"},
        req("record cancelled", "GET", "/api/runs/<lastRun>"),
        req("cancel finished", "POST", "/api/runs/<lastRun>/cancel"),
        req("list", "GET", "/api/runs", query={"root": "<root>"}),
    ]
    return {"case": "r-cancel-conflict", "tz": "America/New_York", "steps": steps}


def case_scripts():
    files = dict(XYZ)
    files["pgm/tlf/p%ct.sas"] = "data work.pct; x=1; run;\n"
    steps = writes(files) + [{"do": "env", "name": "BATCH_STUDIO_SAS_CMD", "value": "sas"}]
    order = ORDER + ["p%ct.sas"]
    steps += [
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("export linux", "POST", "/api/export/script", {"root": "<root>", "order": order, "os": "linux"},
            fullText=True),
        req("export windows", "POST", "/api/export/script", {"root": "<root>", "order": order, "os": "windows",
                                                              "options": {"sasOptions": "-config 'my cfg.cfg'"}},
            fullText=True),
        req("export empty", "POST", "/api/export/script", {"root": "<root>", "order": [], "os": "linux"}, fullText=True),
        req("read missing script", "GET", "/api/run-script", query={"root": "<root>"}),
        req("save script", "POST", "/api/run-script", {"root": "<root>", "order": ORDER[:3]}),
        req("read script", "GET", "/api/run-script", query={"root": "<root>"}),
        {"do": "write", "path": "<root>/batchsubmit.sh", "text": "#!/bin/sh\n# PROGRAM: ts.sas\n# PROGRAM: gone.sas\n"},
        req("read edited script", "GET", "/api/run-script", query={"root": "<root>"}),
        req("export unscanned", "POST", "/api/export/script", {"root": "<tmp>/other", "order": [], "os": "linux"}),
    ]
    return {"case": "r-scripts", "tz": "America/New_York", "steps": steps}


def case_config():
    steps = writes(XYZ) + [{"do": "mkdir", "path": "<root>/.hidden"}, {"do": "mkdir", "path": "<root>/Zeta"},
                           {"do": "write", "path": "<root>/top.sas", "text": "data a; run;\n"}]
    steps += [
        {"do": "env", "name": "BATCH_STUDIO_R_CMD", "value": "Rscript-test"},
        {"do": "env", "name": "BATCH_STUDIO_PYTHON_CMD", "value": "python-test"},
        req("settings", "GET", "/api/config/settings", project="drop:rInfo,pyInfo,rOptions,pythonOptions"),
        req("save settings", "POST", "/api/config/settings",
            {"maxWorkers": 99, "sasOptions": "-nonews", "bogus": 1, "rOptions": "  ", "classMap": {"sdtm": "sdtm"}},
            project="drop:pythonOptions"),
        req("save settings low", "POST", "/api/config/settings", {"maxWorkers": "0"}, project="drop:pythonOptions"),
        req("save settings bad int", "POST", "/api/config/settings", {"maxWorkers": "x"}),
        req("save settings null int", "POST", "/api/config/settings", {"maxWorkers": None}),
        req("unscanned plan", "POST", "/api/plan", {"root": "<root>"}),
        req("plan no root", "POST", "/api/plan", {}),
        req("scan no root", "POST", "/api/scan", {}),
        req("scan bad name", "POST", "/api/scan", {"root": "<root>", "name": 5}),
        req("scan null name", "POST", "/api/scan", {"root": "<root>", "name": None}),
        req("scan missing", "POST", "/api/scan", {"root": "<tmp>/nope"}),
        req("scan", "POST", "/api/scan", {"root": "<root>", "useLogs": False}),
        req("plan class mode", "POST", "/api/plan", {"root": "<root>", "orderMode": "class"}),
        req("plan manual", "POST", "/api/plan", {"root": "<root>", "orderMode": "manual",
                                                 "manualOrder": ["adsl.sas", "dm.sas"], "selected": ["adsl.sas", "dm.sas"]}),
        req("language get", "GET", "/api/config/language", query={"root": "<root>"}),
        req("language bad", "POST", "/api/config/language", {"language": "sql"}, query={"root": "<root>"}),
        req("domain order default", "GET", "/api/config/domain-order"),
        req("domain order study", "GET", "/api/config/domain-order", query={"root": "<root>"}),
        req("domain order no root", "POST", "/api/config/domain-order", {"sdtm_domains": ["DM"]}),
        req("domain order empty", "POST", "/api/config/domain-order", {"x": 1}, query={"root": "<root>"}),
        req("domain order save", "POST", "/api/config/domain-order",
            {"sdtmDomains": [{"domain": "ex"}, "dm", "DM", {"name": "ZZ", "category": "Custom"}],
             "adam_datasets": ["ADTTE", "ADSL"], "description": "custom"}, query={"root": "<root>"}),
        req("plan after domain order", "POST", "/api/plan", {"root": "<root>"}),
        req("class bad", "POST", "/api/config/classes", {"root": "<root>", "program": "ts.sas", "class": "x"}),
        req("class set", "POST", "/api/config/classes", {"root": "<root>", "program": "ts.sas", "class": "tlf"}),
        req("class set 2", "POST", "/api/config/classes", {"root": "<root>", "program": "l_ae.sas", "class": "other"}),
        req("class clear", "POST", "/api/config/classes", {"root": "<root>", "program": "ts.sas", "class": ""}),
        req("plan after classes", "POST", "/api/plan", {"root": "<root>", "selected": ["l_ae.sas", "ts.sas"]}),
        req("config unknown", "GET", "/api/config/nope"),
        req("browse", "GET", "/api/browse", query={"path": "<root>"}),
        req("browse pgm", "GET", "/api/browse", query={"path": "<root>/pgm/sdtm"}),
        req("browse missing", "GET", "/api/browse", query={"path": "<tmp>/missing"}),
        req("program", "GET", "/api/program", query={"path": "<root>/pgm/adam/adsl.sas"}),
        req("program dir", "GET", "/api/program", query={"path": "<root>/pgm/adam"}),
        req("program missing", "GET", "/api/program", query={"path": "<root>/pgm/none.sas"}),
        req("program outside", "GET", "/api/program", query={"path": "<tmp>/x.sas"}),
        req("program unscanned file", "GET", "/api/program", query={"path": "<root>/pgm/setup.sas"}),
        req("log missing", "GET", "/api/log", query={"path": "<root>/pgm/sdtm/ts.log"}),
        req("log outside", "GET", "/api/log", query={"path": "/etc/passwd"}),
        req("log bad tail", "GET", "/api/log", query={"path": "<root>/pgm/sdtm/ts.log", "tail": "x"}),
        req("invalid json", "POST", "/api/plan", "{not json", project="drop:error"),
        req("unknown endpoint", "GET", "/api/nothing"),
        req("delete unknown", "DELETE", "/api/studies"),
        req("program-info", "GET", "/api/program-info", query={"root": "<root>"}, project="drop:size"),
    ]
    return {"case": "r-config", "tz": "America/New_York", "steps": steps}


def case_server_roots():
    steps = writes(XYZ, base="<tmp>/allowed/xyz101") + writes({"pgm/a.sas": "data a; run;\n"}, base="<tmp>/outside")
    steps += [
        req("whoami session", "GET", "/api/whoami", user="alice", project="drop:host"),
        req("whoami os", "GET", "/api/whoami", project="drop:host,id,name"),
        req("browse default", "GET", "/api/browse"),
        req("browse inside", "GET", "/api/browse", query={"path": "<tmp>/allowed/xyz101"}),
        req("browse outside", "GET", "/api/browse", query={"path": "<tmp>/outside"}),
        req("scan outside", "POST", "/api/scan", {"root": "<tmp>/outside"}),
        req("scan inside", "POST", "/api/scan", {"root": "<tmp>/allowed/xyz101"}),
        req("settings by non-admin", "POST", "/api/config/settings", {"maxWorkers": 3}, user="bob"),
        req("language by non-admin", "POST", "/api/config/language", {"language": "r"}, user="bob",
            query={"root": "<tmp>/allowed/xyz101"}),
        req("settings by admin", "POST", "/api/config/settings", {"maxWorkers": 3}, user="carol",
            project="drop:rExecutable,rOptions,pythonExecutable,pythonOptions"),
        req("classes by non-admin", "POST", "/api/config/classes",
            {"root": "<tmp>/allowed/xyz101", "program": "ts.sas", "class": "tlf"}, user="bob"),
    ]
    return {"case": "r-server-roots", "tz": "America/New_York",
            "config": {"server_roots": "<tmp>/allowed", "admins": "carol"}, "steps": steps}


def case_schedules():
    steps = writes(XYZ) + [{"do": "fake_sas"}]
    good = {"studyRoot": "<root>", "name": "Nightly SDTM",
            "recurrence": {"type": "weekly", "time": "02:30", "startDate": "2030-01-07", "endDate": "2030-12-31",
                           "daysOfWeek": ["mon", "Friday", "x"]},
            "selection": {"mode": "classes", "classes": ["SDTM"]}, "options": {"maxWorkers": "3"}}
    steps += [
        req("schedule unscanned", "POST", "/api/schedules", good),
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("schedule weekly", "POST", "/api/schedules", good, user="dana"),
        req("schedule bad time", "POST", "/api/schedules", {**good, "recurrence": {**good["recurrence"], "time": "2pm"}}),
        req("schedule bad hour", "POST", "/api/schedules", {**good, "recurrence": {**good["recurrence"], "time": "25:00"}}),
        req("schedule weekly no days", "POST", "/api/schedules",
            {**good, "recurrence": {**good["recurrence"], "daysOfWeek": []}}),
        req("schedule past", "POST", "/api/schedules",
            {**good, "recurrence": {**good["recurrence"], "startDate": "2001-01-01"}}),
        req("schedule end before start", "POST", "/api/schedules",
            {**good, "recurrence": {**good["recurrence"], "endDate": "2030-01-01"}}),
        req("schedule bad date", "POST", "/api/schedules",
            {**good, "recurrence": {**good["recurrence"], "startDate": "2030-13-01"}}),
        req("schedule bad mode", "POST", "/api/schedules", {**good, "selection": {"mode": "all"}}),
        req("schedule no programs", "POST", "/api/schedules", {**good, "selection": {"mode": "programs"}}),
        req("schedule monthly", "POST", "/api/schedules",
            {"studyRoot": "<root>", "recurrence": {"type": "monthly", "time": "7:05", "dayOfMonth": 31,
                                                   "startDate": "2030-02-01", "endDate": "2031-02-01"},
             "programs": ["adsl.sas", "ts.sas"], "missedRunPolicy": "run-once", "enabled": False}),
        req("schedule daily", "POST", "/api/schedules",
            {"studyRoot": "<root>", "recurrence": {"type": "daily", "time": "23:59", "interval": "3",
                                                   "startDate": "2030-03-01", "endDate": "2030-04-01"},
             "selection": {"mode": "stale", "includeUpstream": True, "replanAtRun": False}}),
        req("schedule weekdays", "POST", "/api/schedules",
            {"studyRoot": "<root>", "recurrence": {"type": "daily", "time": "12:00", "weekdaysOnly": True,
                                                   "startDate": "2030-03-01", "endDate": "2030-04-01"},
             "selection": {"mode": "programs", "programs": ["t_ae.sas"], "includeUpstream": True}}),
        req("list", "GET", "/api/schedules", query={"root": "<root>"}),
        req("list all", "GET", "/api/schedules"),
        req("get unknown", "GET", "/api/schedules/s-00000000"),
        req("disable unknown", "POST", "/api/schedules/s-00000000/enable", {"enabled": False}),
        req("connect command", "GET", "/api/schedules/s-00000000/os-command", query={"os": "connect"}),
        req("run-now unknown", "POST", "/api/schedules/s-00000000/run-now"),
        req("schedules unknown route", "PUT", "/api/schedules"),
    ]
    return {"case": "r-schedules", "tz": "America/New_York", "steps": steps}


R_PROGRAMS = {
    "prog/raw.R": 'source_file <- "raw.csv"\nx <- read.csv(file = source_file)\nsaveRDS(x, "dm.rds")\n',
    "prog/raw.csv": "a,b\n1,2\n",
    "prog/adsl.R": '# reads dm\ndm <- readRDS("dm.rds") # comment "x.csv"\nwrite.csv(dm, "adsl.csv", row.names = FALSE)\n'
                   'cat("done\\n")\n',
    "prog/fail.R": 'x <- readRDS("adsl.rds")\nstop("boom")\n',
    "prog/warn.R": 'warning("careful")\nwriteLines("x", "out.txt")\n',
}
PY_PROGRAMS = {
    "py/raw.csv": "a,b\n1,2\n",
    "py/make.py": 'def read_csv(path):\n    return open(path, encoding="utf-8").read()\n\n\ndef to_csv(text, path):\n'
                  '    with open(path, "w", encoding="utf-8") as handle:\n        handle.write(text)\n\n\n'
                  'SOURCE = "raw.csv"\ndata = read_csv(SOURCE)  # read\nto_csv(data, "dm.csv")\n',
    "py/use.py": 'import warnings\n\n\ndef read_csv(path):\n    return open(path, encoding="utf-8").read()\n\n\n'
                 'data = read_csv("dm.csv")\nwarnings.warn("careful")\nopen("adsl.csv", "w", encoding="utf-8").write(data)\n',
    "py/fail.py": 'def read_csv(path):\n    return open(path, encoding="utf-8").read()\n\n\n'
                  'read_csv("adsl.csv")\nraise ValueError("boom")\n',
}


def case_language(lang):
    files = R_PROGRAMS if lang == "r" else PY_PROGRAMS
    steps = writes(files)
    progs = (["raw.R", "adsl.R", "fail.R", "warn.R"] if lang == "r" else ["make.py", "use.py", "fail.py"])
    steps += [
        {"do": "env", "name": "BATCH_STUDIO_R_CMD", "value": "<rscript>"},
        {"do": "env", "name": "BATCH_STUDIO_PYTHON_CMD", "value": "<python>"},
        req("scan as sas", "POST", "/api/scan", {"root": "<root>"}),
        req("language set", "POST", "/api/config/language", {"language": lang}, query={"root": "<root>"}),
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("plan", "POST", "/api/plan", {"root": "<root>"}),
        req("program", "GET", "/api/program",
            query={"path": "<root>/prog/adsl.R" if lang == "r" else "<root>/py/use.py"}),
        req("export", "POST", "/api/export/script", {"root": "<root>", "order": progs, "os": "linux"},
            fullText=True),
        req("export windows", "POST", "/api/export/script", {"root": "<root>", "order": progs, "os": "windows"},
            fullText=True),
        req("export no trace", "POST", "/api/export/script",
            {"root": "<root>", "order": progs[:1], "os": "linux",
             "options": {"rOptions": "--vanilla", "pythonOptions": "-I"}}, fullText=True),
        req("run", "POST", "/api/runs", {"root": "<root>", "programs": progs}),
        {"do": "wait_run"},
        req("record", "GET", "/api/runs/<lastRun>", project="drop:command"),
        req("scan after", "POST", "/api/scan", {"root": "<root>"}),
        req("log ok", "GET", "/api/log",
            query={"path": "<root>/prog/adsl.log" if lang == "r" else "<root>/py/use.log"}, project="drop:lines"),
        req("log fail", "GET", "/api/log",
            query={"path": "<root>/prog/fail.log" if lang == "r" else "<root>/py/fail.log"}, project="drop:lines"),
        req("run list", "GET", "/api/runs", query={"root": "<root>"}),
    ]
    return {"case": f"r-language-{lang}", "tz": "America/New_York", "steps": steps}


def case_logs():
    log = "\n".join([
        "1                                    The SAS System",
        "NOTE: Copyright (c) 2016 by SAS Institute Inc., Cary, NC, USA.",
        "12         data work.a; set sashelp.class; run;",
        "ERROR: Variable X is uninitialized.",
        "       continuation line one",
        "",
        "ERROR 22-322: Syntax error, expecting one of the following: a name.",
        "WARNING: Unable to copy SASUSER registry to WORK registry.",
        "WARNING: The data set WORK.A may be incomplete.",
        '  "WARNING: quoted in text"',
        "NOTE: Variable Y is uninitialized.",
        "NOTE: Division by zero detected at line 3.",
        "NOTE: MERGE statement has more than one data set with repeats of BY values.",
        "%put ERROR: this is an echo;",
        "ERROR: Insufficient authorization to access /x.",
        "ERROR: Errors printed on pages 1,2.",
        "_ERROR_=1 _N_=3",
        "NOTE: Writing RTF Body file: /out/t_ae.rtf",
        "NOTE: Writing ODS PDF output to DISK: /out/t_ae.pdf",
        "NOTE: Writing TAGSETS.RTF Body file:",
        "      /out/long name.rtf",
        "      real time           0.05 seconds",
        "NOTE: The SAS System used:",
        "      real time           1:02.03",
        "x" * 10050,
        "ünïcödé NOTE: not a head",
        "  NOTE: indented head has 0 observations",
        "tail without newline"])
    steps = [{"do": "write", "path": "<root>/pgm/t_ae.sas", "text": "proc print data=sashelp.class; run;\n"},
             {"do": "write", "path": "<root>/pgm/t_ae.log", "text": log},
             {"do": "write", "path": "<root>/pgm/crlf.sas", "text": "data a; run;\n"},
             {"do": "write", "path": "<root>/pgm/crlf.log", "text": "NOTE: a\r\nERROR: b\r\n  more\r\nplain\r\n"},
             {"do": "biglog", "path": "<root>/pgm/big.log", "lines": 60010},
             {"do": "write", "path": "<root>/pgm/big.sas", "text": "data c; run;\n"}]
    steps += [
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("log", "GET", "/api/log", query={"path": "<root>/pgm/t_ae.log"}),
        req("log tail", "GET", "/api/log", query={"path": "<root>/pgm/t_ae.log", "tail": "4"}),
        req("log crlf", "GET", "/api/log", query={"path": "<root>/pgm/crlf.log"}),
        req("log big", "GET", "/api/log", query={"path": "<root>/pgm/big.log"}, project="log-summary"),
        {"do": "append", "path": "<root>/pgm/t_ae.log", "text": "\n  appended continuation\nERROR: appended\n"},
        req("log appended", "GET", "/api/log", query={"path": "<root>/pgm/t_ae.log"}),
        req("scan again", "POST", "/api/scan", {"root": "<root>"}),
    ]
    return {"case": "r-logs", "tz": "America/New_York", "steps": steps}


def case_deps():
    files = {
        "pgm/setup.sas": 'libname src "<tmp>/src";\nlibname out "<tmp>/out";\nlibname cat ("<tmp>/a" "<tmp>/b");\n',
        "pgm/one.sas": "/* block ; comment */\n* statement comment;\n%* macro comment;\n"
                       "data out.one(keep=a b) out.two;\n  set src.raw(where=(x>1)) end=eof;\nrun;\n"
                       "proc sort data=out.one; by a; run;\n"
                       "proc means data=out.two noprint;\n  output out=out.stats mean=m;\nrun;\n"
                       "proc append base=out.all data=out.one; run;\n",
        "pgm/two.sas": "proc sql;\n  create table out.three as select * from out.one a, out.two (keep=x) as b\n"
                       "  inner join out.stats s on 1=1;\n  insert into out.all select * from dictionary.tables;\nquit;\n"
                       "data _null_; set out.three; run;\n%let lib = out;\ndata &lib..four; set &unknown..x; run;\n"
                       "data \"quoted;name\"; x='a;b'; run;\n",
        "pgm/three.sas": "data out.five; merge out.four out.three; run;\n"
                         "data out.one; set out.five; run;\n",
        "pgm/sub/one.sas": "data work.x; run;\n",
        "pgm/uni/naive.sas": "data out.naive; set out.one; run; /* ünïcödé */\n",
        "pgm/debug/two.log": "NOTE: There were 5 observations read from the data set OUT.EXTRA.\n",
        "pgm/one.log": "NOTE: Libref OUT was successfully assigned as follows:\n      Engine:        V9\n"
                       "      Physical Name: <tmp>/out\n"
                       "NOTE: Appending OUT.ONE to OUT.ALL.\nNOTE: Copying SRC.LOOKUP to OUT.LOOKUP\n"
                       "NOTE: Table OUT.SQL created, with 3 rows and 2 columns.\n",
        "pgm/autoexec_extra.sas": "data out.never; run;\n",
        "pgm/.hidden/h.sas": "data out.hidden; run;\n",
        "pgm/_to_delete/d.sas": "data out.deleted; run;\n",
        "pgm/v_one.sas": "data out.v_one; set out.one; run;\n",
        "pgm/adlb.sas": "data out.adlb; run;\n",
        "pgm/suppae.sas": "data out.suppae; run;\n",
        "pgm/g_fig.sas": "data out.fig; run;\n",
    }
    steps = writes(files) + [{"do": "touch", "path": "<root>/pgm/one.log", "ref": "<root>/pgm/one.sas", "seconds": -50}]
    steps += [
        req("scan", "POST", "/api/scan", {"root": "<root>"}),
        req("plan", "POST", "/api/plan", {"root": "<root>"}),
        req("plan class", "POST", "/api/plan", {"root": "<root>", "orderMode": "class"}),
        req("plan selected", "POST", "/api/plan", {"root": "<root>", "selected": ["three.sas", "two.sas", "zzz.sas"]}),
        req("program one", "GET", "/api/program", query={"path": "<root>/pgm/one.sas"}),
        req("program two", "GET", "/api/program", query={"path": "<root>/pgm/two.sas"}),
        req("scan no logs", "POST", "/api/scan", {"root": "<root>", "useLogs": False}),
    ]
    return {"case": "r-deps", "tz": "America/New_York", "steps": steps}


CASES = [case_sas_runs, case_cancel_conflict, case_scripts, case_config, case_server_roots, case_schedules,
         lambda: case_language("r"), lambda: case_language("python"), case_logs, case_deps]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                      "tests", "parity", "cases"))
    args = parser.parse_args()
    if os.path.isdir(args.out):
        shutil.rmtree(args.out)
    os.makedirs(args.out)
    for make in CASES:
        case = make()
        with open(os.path.join(args.out, case["case"] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(case, handle, indent=1, ensure_ascii=False)
        print("wrote", case["case"])


if __name__ == "__main__":
    main()
