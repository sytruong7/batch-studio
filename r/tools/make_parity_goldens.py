#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Golden-output parity cases for the R Shiny edition.

    python3 tools/make_parity_goldens.py --out tests/parity

Runs the Python edition (python/, through api.dispatch) on fixed studies and
writes one tests/parity/<case>.json per case. Each file holds:

  steps    the request script. Every step is either an action the replayer
           performs ({"do": "write" | "touch" | "biglog" | "fake_sas" |
           "wait_run" | "mkdir"}) or a request ({"method", "path", "query",
           "body"}) with its expected, normalised reply ("status" and "json",
           or "text"). Strings may hold the placeholders <root> (the study),
           <tmp> (its parent folder) and <lastRun> (the last runId replied).
  pure     optional pure-function cases (study_hash, schedule maths).

tests/testthat/test-parity.R replays the same steps through bs_handle_request
under engine "r" (and "python" when reticulate is available), normalises the
replies with the same rules (normalise() below = bs_parity_normalise() in
tests/testthat/helper-app.R) and compares.

Never hand-edit the goldens: change the cases here and re-run. Re-running
gives byte-identical files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import posixpath
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "python"))
sys.path.insert(0, str(APP / "tests" / "fixtures"))

TZ = "America/New_York"
os.environ["TZ"] = TZ
time.tzset()
os.environ.pop("BATCH_STUDIO_SAS_CMD", None)

import api          
import batch_studio
import runner      
import sample_study
import saslog      
import sasdeps     
import scheduler   
import store       

# ---------------------------------------------------------------------------
# Normalisation (mirror: bs_parity_normalise in tests/testthat/helper-app.R)
# ---------------------------------------------------------------------------

TS_KEYS = {"scannedAt", "createdAt", "startedAt", "endedAt", "finishedAt", "lastOpened",
           "modifiedAt", "programModifiedAt", "lastRunAt", "at"}
RUN_KEYS = {"runId", "lastRunId", "activeRunId"}
OPAQUE_KEYS = {"user": "<user>", "sasCommand": "<sas>", "timezone": "<tz>", "console": "<console>"}
KEEP_ISO_KEYS = {"nextRunAt"}
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?")
RUN_RE = re.compile(r"r-\d{8}-\d{6}-[0-9a-f]{4}")
SCHED_RE = re.compile(r"\bs-[0-9a-f]{8}\b")
OFFSET_RE = re.compile(r"(?:[+-]\d{2}:\d{2}|Z)$")


def norm_str(text: str, ctx: dict, keep_iso: bool = False) -> str:
    for real, token in ctx["paths"]:
        text = text.replace(real, token)
    text = RUN_RE.sub("<run>", text)
    text = SCHED_RE.sub("<sched>", text)
    if keep_iso:            # nextRunAt: keep the local time, drop the season's UTC offset
        text = OFFSET_RE.sub("<off>", text)
    else:
        text = ISO_RE.sub("<ts>", text)
    return text


def normalise(value, ctx: dict, key: str = ""):
    if key in OPAQUE_KEYS and value not in (None, "", [], {}):
        return OPAQUE_KEYS[key]
    if isinstance(value, dict):
        return {norm_str(k, ctx): normalise(v, ctx, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalise(v, ctx) for v in value]
    if isinstance(value, str):
        if not value:
            return value
        if key in TS_KEYS:
            return "<ts>"
        if key in RUN_KEYS:
            return "<run>"
        return norm_str(value, ctx, keep_iso=key in KEEP_ISO_KEYS)
    return value


def project(payload, spec: str):
    """Shrink large replies; mirrored by bs_parity_project() in helper-app.R."""
    if spec == "log-summary" and isinstance(payload, dict):
        out = dict(payload)
        lines = payload.get("lines", [])
        out["lines"] = lines[:5] + lines[-5:] if len(lines) > 10 else lines
        out["issues"] = payload.get("issues", [])[:50]
        out["lineNumbers"] = {k: v[:50] for k, v in payload.get("lineNumbers", {}).items()}
        return out
    return payload


# ---------------------------------------------------------------------------
# Replay engine (the Python side of the request script)
# ---------------------------------------------------------------------------

def subst(value, env: dict):
    if isinstance(value, str):
        for token in ("<lastRun>", "<root>", "<tmp>"):
            if token in value:
                value = value.replace(token, env.get(token, token))
        return value
    if isinstance(value, dict):
        return {subst(k, env): subst(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [subst(v, env) for v in value]
    return value


def reset_state(data_dir: str) -> None:
    batch_studio.ALLOWED_ROOTS.clear()
    batch_studio.STUDIES.clear()
    store.configure(data_dir)
    sasdeps.clear_cache()
    saslog.clear_cache()
    os.environ.pop("BATCH_STUDIO_SAS_CMD", None)


def do_action(step: dict, env: dict) -> None:
    kind = step["do"]
    if kind == "write":
        path = Path(subst(step["path"], env))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(step["text"].encode("utf-8"))
    elif kind == "mkdir":
        Path(subst(step["path"], env)).mkdir(parents=True, exist_ok=True)
    elif kind == "touch":            # mtime(path) = mtime(ref) + seconds
        path, ref = Path(subst(step["path"], env)), Path(subst(step["ref"], env))
        stamp = ref.stat().st_mtime + step["seconds"]
        os.utime(path, (stamp, stamp))
    elif kind == "biglog":
        path = Path(subst(step["path"], env))
        path.write_bytes(big_log_text(step["lines"]).encode("utf-8"))
    elif kind == "fake_sas":
        fake = APP / "tests" / "fixtures" / "fake_sas.py"
        os.environ["BATCH_STUDIO_SAS_CMD"] = f"'{sys.executable}' '{fake}'"
    elif kind == "wait_run":
        runner.wait_for(env["<lastRun>"], timeout=120)
    else:
        raise ValueError(kind)


def big_log_text(count: int) -> str:
    """Deterministic synthetic log; mirrored by bs_parity_big_log() in helper-app.R."""
    out = []
    for i in range(1, count + 1):
        if i % 1000 == 0:
            out.append(f"ERROR: Synthetic failure {i}.")
        elif i % 1000 == 1 and i > 1:
            out.append(f"       continuation of error {i - 1}")
        elif i % 700 == 0:
            out.append(f"WARNING: Synthetic warning {i}.")
        elif i % 900 == 0:
            out.append(f"NOTE: Variable V{i} is uninitialized.")
        elif i % 50 == 0:
            out.append(f"NOTE: The data set WORK.T{i} has {i} observations and 3 variables.")
        elif i % 7 == 0:
            out.append(f"{i:<10} data work.t{i}; set work.s{i}; run;")
        else:
            out.append(f"line {i} plain text")
    return "\n".join(out) + "\n"


def run_case(name: str, steps: list, tmp_base: Path) -> dict:
    case_tmp = tmp_base / name
    case_tmp.mkdir()
    root = case_tmp / "study"
    data = case_tmp / "data"
    data.mkdir()
    reset_state(str(data))
    env = {"<root>": str(root), "<tmp>": str(case_tmp)}
    ctx = {"paths": [(str(root), "<root>"), (str(data), "<data>"), (str(case_tmp), "<tmp>"),
                     (str(APP), "<app>")]}
    out = []
    for step in steps:
        if "do" in step:
            do_action(step, env)
            out.append(step)
            continue
        status, payload, ctype = api.dispatch(step["method"], subst(step["path"], env),
                                              subst(step.get("query") or {}, env),
                                              subst(step.get("body"), env))
        if isinstance(payload, dict) and payload.get("runId"):
            env["<lastRun>"] = payload["runId"]
        entry = dict(step)
        entry["status"] = status
        if ctype.startswith("text/plain"):
            entry["text"] = norm_str(str(payload), ctx)
        else:
            entry["json"] = normalise(project(payload, step.get("project", "")), ctx)
        out.append(entry)
    os.environ.pop("BATCH_STUDIO_SAS_CMD", None)
    return {"case": name, "tz": TZ, "steps": out}


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

def study_steps(fake: str = "") -> list:
    """Write xyz101 (tests/fixtures/sample_study.py); fake adds the fake-SAS header."""
    steps = []
    for rel, text in sample_study.FILES.items():
        body = text.lstrip("\n")
        if fake and rel.endswith(".sas") and not rel.endswith("setup.sas"):
            body = f"/* fake: {fake} */\n{body}"
        steps.append({"do": "write", "path": f"<root>/{rel}", "text": body})
    for rel in sample_study.FILES:
        if rel.endswith(".log"):
            steps.append({"do": "touch", "path": f"<root>/{rel}", "ref": f"<root>/{rel[:-4]}.sas", "seconds": 5})
    return steps


def req(method: str, path: str, body=None, query=None, project_spec: str = "", name: str = "") -> dict:
    step = {"name": name or f"{method} {path}", "method": method, "path": path}
    if query:
        step["query"] = query
    if body is not None:
        step["body"] = body
    if project_spec:
        step["project"] = project_spec
    return step


ORDER = ["ts.sas", "dm.sas", "ex.sas", "ae.sas", "adsl.sas", "adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas"]


def case_xyz101() -> list:
    manual = ["adae.sas"] + [n for n in ORDER if n != "adae.sas"]
    adsl = "<root>/pgm/adam/adsl.sas"
    return study_steps() + [
        req("POST", "/api/scan", {}, name="scan without root"),
        req("POST", "/api/plan", {"root": "<root>"}, name="plan before scan"),
        req("POST", "/api/scan", {"root": "<root>"}),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "dependency"}, name="plan dependency"),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "class"}, name="plan class"),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "manual", "manualOrder": manual}, name="plan manual"),
        req("POST", "/api/plan", {"root": "<root>", "selected": ["adae.sas", "dm.sas", "adsl.sas"]},
            name="plan selected"),
        req("GET", "/api/program", query={"path": adsl, "root": "<root>"}, name="program adsl"),
        req("GET", "/api/program", query={"path": "<root>/pgm/tlf/t_ae.sas"}, name="program t_ae without root"),
        req("GET", "/api/program", query={"path": "/etc/passwd"}, name="program outside root"),
        req("GET", "/api/log", query={"path": "<root>/pgm/adam/adsl.log"}, name="log adsl"),
        req("GET", "/api/log", query={"path": "<root>/pgm/adam/adsl.log", "tail": "3"}, name="log adsl tail"),
        req("GET", "/api/log", query={"path": "<root>/pgm/sdtm/dm.log"}, name="log missing"),
        req("POST", "/api/export/script", {"root": "<root>", "order": ORDER, "os": "linux"}, name="export sh"),
        req("POST", "/api/export/script", {"root": "<root>", "order": ORDER, "os": "windows"}, name="export bat"),
        req("POST", "/api/runs", {"root": "<root>", "programs": manual, "orderMode": "manual"},
            name="run with violations"),
        req("POST", "/api/runs", {"root": "<root>", "programs": []}, name="run with no programs"),
        req("POST", "/api/runs", {"root": "<root>", "programs": ["nope.sas"]}, name="run unknown program"),
        req("POST", "/api/runs", {"root": "<root>", "programs": ["ts.sas"],
                                  "options": {"executionMode": "fast"}}, name="run bad mode"),
        req("GET", "/api/runs", query={"root": "<root>"}, name="runs empty"),
        req("GET", "/api/runs/r-20990101-000000-abcd", name="run not found"),
        req("POST", "/api/runs/r-20990101-000000-abcd/cancel", name="cancel not found"),
        req("GET", "/api/config/domain-order", name="domain order default"),
        req("GET", "/api/config/domain-order", query={"root": "<root>"}, name="domain order study"),
        req("POST", "/api/config/domain-order", {"sdtm_domains": []}, query={"root": "<root>"},
            name="domain order empty"),
        req("POST", "/api/config/domain-order", {"adam_datasets": [{"dataset": "ADAE"}, {"dataset": "ADSL"}],
                                                 "sdtmSequence": ["DM", "AE", "TS"]},
            query={"root": "<root>"}, name="domain order save"),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "class"}, name="plan class after order"),
        req("POST", "/api/config/classes", {"root": "<root>", "program": "l_ae.sas", "class": "bogus"},
            name="classes bad"),
        req("POST", "/api/config/classes", {"root": "<root>", "program": "l_ae.sas", "class": "other"},
            name="classes set"),
        req("POST", "/api/plan", {"root": "<root>"}, name="plan after class override"),
        req("POST", "/api/config/classes", {"root": "<root>", "program": "l_ae.sas", "class": ""},
            name="classes clear"),
        req("GET", "/api/config/settings", name="settings"),
        req("POST", "/api/config/settings", {"maxWorkers": 40, "sasOptions": "-memsize 4G", "unknown": 1},
            name="settings save"),
        req("GET", "/api/studies", name="recent studies"),
        req("GET", "/api/browse", query={"path": "<root>"}, name="browse root"),
        req("GET", "/api/browse", query={"path": "<root>/pgm/adam"}, name="browse adam"),
        req("GET", "/api/browse", query={"path": "<root>/missing"}, name="browse missing"),
        req("GET", "/api/nothing", name="unknown endpoint"),
        req("DELETE", "/api/runs", name="unknown runs endpoint"),
    ]


def case_after_run() -> list:
    steps = study_steps(fake="sleep=0.05 exit=0")
    adtte = "<root>/pgm/adam/adtte.sas"
    text = sample_study.FILES["pgm/adam/adtte.sas"].lstrip("\n")
    steps.append({"do": "write", "path": adtte, "text": f"/* fake: sleep=0.05 exit=2 error=1 */\n{text}"})
    steps.append({"do": "fake_sas"})
    steps += [
        req("POST", "/api/scan", {"root": "<root>"}, name="scan before run"),
        req("POST", "/api/runs", {"root": "<root>", "programs": ORDER,
                                  "options": {"executionMode": "waves", "maxWorkers": 4}}, name="start run"),
        {"do": "wait_run"},
        req("GET", "/api/runs/<lastRun>", name="run record"),
        req("GET", "/api/runs", query={"root": "<root>"}, name="run list"),
        req("GET", "/api/runs", query={"root": "<root>", "program": "adtte.sas", "limit": "5"},
            name="run list for program"),
        req("POST", "/api/scan", {"root": "<root>"}, name="scan after run"),
        req("POST", "/api/plan", {"root": "<root>"}, name="plan after run"),
        req("GET", "/api/log", query={"path": "<root>/pgm/adam/adtte.log"}, name="log adtte"),
        req("GET", "/api/program", query={"path": adtte, "root": "<root>"}, name="program adtte"),
    ]
    return steps


def case_cycle() -> list:
    steps = study_steps()
    steps += [
        {"do": "write", "path": "<root>/pgm/sdtm/supp_a.sas",
         "text": "data sdtm.suppa;\n  set sdtm.suppb;\nrun;\n"},
        {"do": "write", "path": "<root>/pgm/sdtm/supp_b.sas",
         "text": "data sdtm.suppb;\n  set sdtm.suppa sdtm.dm;\nrun;\n"},
        req("POST", "/api/scan", {"root": "<root>"}),
        req("POST", "/api/plan", {"root": "<root>"}, name="plan with cycle"),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "manual",
                                  "manualOrder": ["supp_b.sas", "supp_a.sas", "dm.sas"]},
            name="manual inside cycle"),
        req("POST", "/api/plan", {"root": "<root>", "orderMode": "class"}, name="class with cycle"),
        req("GET", "/api/program", query={"path": "<root>/pgm/sdtm/supp_a.sas", "root": "<root>"},
            name="program in cycle"),
    ]
    return steps


MACRO_FILES = {
    "pgm/setup.sas": """libname raw "/m/raw";
libname sdtm '/m/SDTM/';
libname adam "/m/adam" access=readonly;
libname both (sdtm adam);
%let study = m01;
""",
    "pgm/sdtm/qs.sas": """%let lib = sdtm;
%let dom = qs;
data &lib..&dom;
  set raw.qs_raw(keep=usubjid qsorres rename=(qsorres=orres)) raw.qs_extra;
run;
data work.tmp;
  set &unknown..thing;
run;
proc sort data=sdtm.qs out=sdtm.qs_sorted nodupkey; by usubjid; run;
proc append base=sdtm.qs_log data=work.tmp; run;
""",
    "pgm/adam/adqs.sas": """proc sql noprint;
  create table adam.adqs as
  select a.*, b.trt01a, c.visit
  from sdtm.qs(where=(qsstat ne 'NOT DONE')) as a, adam.adsl b
  inner join sdtm.sv as c on a.usubjid = c.usubjid
  left join (select usubjid from sdtm.ds) as d on a.usubjid = d.usubjid;
  insert into adam.adqs_log select * from adam.adqs;
quit;
data _null_;
  set adam.adqs end=eof;
  put "data adam.fake; set sdtm.fake;";
run;
""",
    "pgm/adam/adsl.sas": """/* comment with ; inside
   data adam.commented; set sdtm.commented; */
* statement comment data adam.alsocommented;
data adam.adsl(label="Subject; level");
  merge sdtm.dm(in=a) sdtm.ex end=last nobs=n;
  by usubjid;
run;
proc means data=adam.adsl noprint;
  output out=adam.adsl_stats mean=;
run;
proc freq data=adam.adsl;
  tables sex / out=adam.adsl_freq;
run;
data x; set both.anything; run;
""",
    "pgm/tlf/t_qs.sas": """%include "/m/macros/setup_tlf.sas";
proc report data=adam.adqs; run;
proc sql;
  select count(*) from adam.adqs, adam.adsl as s;
quit;
""",
    "pgm/tlf/qc/v_t_qs.sas": """proc compare base=adam.adqs compare=work.qc; run;
""",
    "pgm/tlf/qc/autoexec.sas": """libname qc "/m/qc";
""",
    "pgm/tlf/debug/ignored.sas": """data adam.never; set sdtm.never; run;
""",
    "pgm/adam/sub/adsl.sas": """data adam.adsl2;
  set adam.adsl;
run;
""",
}


def case_macro_and_sql() -> list:
    steps = [{"do": "write", "path": f"<root>/{rel}", "text": text} for rel, text in MACRO_FILES.items()]
    steps += [
        req("POST", "/api/scan", {"root": "<root>"}),
        req("POST", "/api/plan", {"root": "<root>"}),
        req("GET", "/api/program", query={"path": "<root>/pgm/adam/adqs.sas", "root": "<root>"},
            name="program adqs"),
        req("GET", "/api/program", query={"path": "<root>/pgm/sdtm/qs.sas", "root": "<root>"},
            name="program qs"),
        req("POST", "/api/scan", {"root": "<root>", "useLogs": False}, name="scan without logs"),
    ]
    return steps


def case_big_log() -> list:
    return [
        {"do": "mkdir", "path": "<root>"},
        {"do": "biglog", "path": "<root>/big.log", "lines": 60000},
        {"do": "write", "path": "<root>/run.sas", "text": "data work.x; run;\n"},
        req("POST", "/api/scan", {"root": "<root>"}),
        req("GET", "/api/log", query={"path": "<root>/big.log"}, project_spec="log-summary", name="big log"),
        req("GET", "/api/log", query={"path": "<root>/big.log", "tail": "20"}, project_spec="log-summary",
            name="big log tail"),
    ]


def case_rewritten_log() -> list:
    mixed = (APP / "tests" / "fixtures" / "logs" / "mixed.log").read_text(encoding="utf-8")
    long_line = "NOTE: " + "x" * 10050
    return [
        {"do": "mkdir", "path": "<root>"},
        {"do": "write", "path": "<root>/run.sas", "text": "data work.x; run;\n"},
        {"do": "write", "path": "<root>/run.log", "text": "NOTE: old run line 1\nNOTE: old run line 2\n"},
        req("POST", "/api/scan", {"root": "<root>"}),
        req("GET", "/api/log", query={"path": "<root>/run.log"}, name="first"),
        {"do": "write", "path": "<root>/run.log",
         "text": "".join(f"NOTE: new run line {i}\n" for i in range(1, 6))},
        req("GET", "/api/log", query={"path": "<root>/run.log"}, name="rewritten larger"),
        {"do": "write", "path": "<root>/run.log",
         "text": "".join(f"NOTE: new run line {i}\n" for i in range(1, 6)) + "ERROR: broken step\n"},
        req("GET", "/api/log", query={"path": "<root>/run.log"}, name="appended error"),
        {"do": "write", "path": "<root>/run.log",
         "text": "".join(f"NOTE: new run line {i}\n" for i in range(1, 6)) + "ERROR: broken step\n"
                 + "       continued detail\nNOTE: after\npartial"},
        req("GET", "/api/log", query={"path": "<root>/run.log"}, name="appended continuation"),
        {"do": "write", "path": "<root>/run.log", "text": "WARNING: short\r\nNOTE: crlf\r\n"},
        req("GET", "/api/log", query={"path": "<root>/run.log"}, name="rewritten smaller crlf"),
        {"do": "write", "path": "<root>/mixed.log", "text": mixed},
        req("GET", "/api/log", query={"path": "<root>/mixed.log"}, name="mixed"),
        req("GET", "/api/log", query={"path": "<root>/mixed.log", "tail": "5"}, name="mixed tail"),
        {"do": "write", "path": "<root>/long.log", "text": f"{long_line}\nERROR 180-322: Statement is not valid.\n"
                                                           "NOTE: Writing RTF Body file: /out/t.rtf\n"
                                                           "NOTE: Writing ODS PDF output to DISK: /out/t.pdf.\n"
                                                           "      real time           1.25 seconds\n"
                                                           "ERROR: Insufficient authorization to access x\n"
                                                           "%put ERROR: echo only;\n"},
        req("GET", "/api/log", query={"path": "<root>/long.log"}, name="long line and codes"),
    ]


def sched_body(**recurrence) -> dict:
    base = {"type": "daily", "time": "02:00", "startDate": "2099-01-01", "endDate": "2099-12-31"}
    base.update(recurrence)
    return {"name": "Nightly", "studyRoot": "<root>", "recurrence": base,
            "selection": {"mode": "classes", "classes": ["sdtm"]}}


def case_schedules() -> list:
    steps = study_steps() + [req("POST", "/api/scan", {"root": "<root>"})]
    bodies = [
        ("daily", sched_body()),
        ("daily interval", sched_body(interval=3, time="7:05")),
        ("daily weekdays", sched_body(weekdaysOnly=True, time="23:59")),
        ("weekly", sched_body(type="weekly", daysOfWeek=["thursday", "Mon", "sun"], time="12:30")),
        ("monthly", sched_body(type="monthly", dayOfMonth=31, time="00:00")),
        ("programs", {**sched_body(), "name": "  ", "selection": {"mode": "programs", "programs": ["adsl.sas"],
                                                                  "includeUpstream": True},
                      "options": {"executionMode": "waves", "maxWorkers": "3", "productionOnly": 1},
                      "missedRunPolicy": "run-once"}),
        ("stale", {**sched_body(type="Weekly", daysOfWeek=["Fri"]), "selection": {"mode": "stale"},
                   "enabled": False}),
    ]
    for name, body in bodies:
        steps.append(req("POST", "/api/schedules", body, name=f"save {name}"))
    bad = [
        ("end before start", sched_body(startDate="2099-02-01", endDate="2099-01-01")),
        ("weekly no days", sched_body(type="weekly", daysOfWeek=[])),
        ("bad time", sched_body(time="25:00")),
        ("bad time format", sched_body(time="2pm")),
        ("bad date", sched_body(startDate="01/02/2099")),
        ("past start", sched_body(startDate="2000-01-01")),
        ("no classes", {**sched_body(), "selection": {"mode": "classes", "classes": []}}),
        ("no programs", {**sched_body(), "selection": {"mode": "programs"}}),
        ("bad mode", {**sched_body(), "selection": {"mode": "random"}}),
        ("outside root", {**sched_body(), "studyRoot": "/elsewhere"}),
    ]
    for name, body in bad:
        steps.append(req("POST", "/api/schedules", body, name=f"invalid {name}"))
    steps += [
        req("GET", "/api/schedules", query={"root": "<root>"}, name="list for root"),
        req("GET", "/api/schedules", name="list all"),
        req("GET", "/api/schedules/s-00000000", name="get missing"),
    ]
    return steps


def schedule_pure() -> list:
    """next_fire sequences and normalize() with a fixed clock (process TZ)."""
    now = datetime.fromisoformat("2026-10-19T12:00:00").astimezone()
    cases = [
        ("weekly mon thu", {"type": "weekly", "daysOfWeek": ["Thu", "Mon"]}),
        ("monthly 31", {"type": "monthly", "dayOfMonth": 31, "endDate": "2027-03-31"}),
        ("interval 3", {"interval": 3}),
        ("weekdays", {"weekdaysOnly": True}),
        ("daily dst", {"time": "02:30", "startDate": "2026-10-30", "endDate": "2026-11-05"}),
        ("short window", {"startDate": "2026-10-20", "endDate": "2026-10-22"}),
    ]
    out = []
    for name, rec_fields in cases:
        recurrence = {"type": "daily", "time": "02:00", "startDate": "2026-10-20", "endDate": "2026-12-31"}
        recurrence.update(rec_fields)
        payload = {"name": "Nightly", "studyRoot": "/studies/xyz101", "recurrence": recurrence,
                   "selection": {"mode": "classes", "classes": ["sdtm"]}}
        rec = scheduler.normalize(payload, now)
        fires, cursor = [], now
        for _ in range(6):
            cursor = scheduler.next_fire(rec, cursor)
            if cursor is None:
                break
            fires.append(cursor.isoformat(timespec="seconds"))
        out.append({"fn": "schedule", "name": name, "now": "2026-10-19T12:00:00", "payload": payload,
                    "summaryText": rec["summaryText"], "recurrence": normalise(rec["recurrence"], {"paths": []}),
                    "nextRunAt": rec["nextRunAt"], "fires": fires})
    return out


HASH_PATHS_POSIX = ["/studies/xyz101", "/studies/xyz101/", "/studies/My Study", "/studies/ünïcode/日本",
                    "/studies/./a/../xyz101", "//server/share/study", "/Studies/XYZ101"]
HASH_PATHS_WINDOWS = ["C:\\Studies\\XYZ101", "C:/Studies/xyz101", "c:\\studies\\xyz101\\",
                      "\\\\Server\\Share\\Study 1", "D:\\Data\\Ünï\\..\\Study"]


def hash_pure() -> list:
    out = []
    for p in HASH_PATHS_POSIX:
        norm = posixpath.normcase(posixpath.abspath(p))
        out.append({"fn": "study_hash", "path": p, "windows": False,
                    "hash": hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10],
                    "same_as_store": store.study_hash(p) == hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]})
    for p in HASH_PATHS_WINDOWS:
        norm = ntpath.normcase(ntpath.normpath(p))       # abspath of an absolute path = normpath
        out.append({"fn": "study_hash", "path": p, "windows": True,
                    "hash": hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]})
    return out


CASES = {
    "xyz101": case_xyz101,
    "xyz101-after-run": case_after_run,
    "cycle": case_cycle,
    "macro-and-sql": case_macro_and_sql,
    "big-log": case_big_log,
    "rewritten-log": case_rewritten_log,
    "schedules": case_schedules,
    "study-hash": lambda: [],
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", default=str(APP / "tests" / "parity"))
    parser.add_argument("--case", action="append", default=[])
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_base = Path(tempfile.mkdtemp(prefix="bs-parity-"))
    try:
        for name, build in CASES.items():
            if args.case and name not in args.case:
                continue
            result = run_case(name, build(), tmp_base)
            if name == "schedules":
                result["pure"] = schedule_pure()
            if name == "study-hash":
                result["pure"] = hash_pure()
            text = json.dumps(result, indent=1, ensure_ascii=False, sort_keys=False) + "\n"
            (out_dir / f"{name}.json").write_text(text, encoding="utf-8")
            print(f"{name}.json  {len(text.encode('utf-8')):>9,} bytes  {len(result['steps'])} steps")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
