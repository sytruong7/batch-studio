# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Golden-output parity replay (mirror of bs_parity_replay in the R edition's
tests/testthat/helper-app.R and tools/make_parity_goldens.py).

Every golden in tests/parity/<case>.json is a request script with expected,
normalised replies. replay(case) runs the same steps through
batchstudio.api.handle_request on a fresh data folder and returns the mismatches.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)

from batchstudio import api, config, runner, saslog, sasdeps, store, util  # noqa: E402

PARITY = os.path.join(HERE, "parity")
FIXTURES = os.path.join(HERE, "fixtures")

TS_KEYS = {"scannedAt", "createdAt", "startedAt", "endedAt", "finishedAt", "lastOpened",
           "modifiedAt", "programModifiedAt", "lastRunAt", "at"}
RUN_KEYS = {"runId", "lastRunId", "activeRunId"}
OPAQUE_KEYS = {"user": "<user>", "sasCommand": "<sas>", "timezone": "<tz>", "console": "<console>"}
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?")
ENV_KEYS = ("BATCH_STUDIO_SAS_CMD", "BATCH_STUDIO_R_CMD", "BATCH_STUDIO_PYTHON_CMD")
SETTINGS_EXTRA = ("rExecutable", "rOptions", "rTrace", "pythonExecutable", "pythonOptions", "pythonTrace",
                  "rInfo", "pyInfo")


def fake_sas_cmd() -> str:
    return f"{util.shlex_quote(sys.executable)} {util.shlex_quote(os.path.join(FIXTURES, 'fake_sas.py'))}"


def test_ctx(data_dir: str, **overrides):
    base = {"data_dir": data_dir, "scheduler": False, "server_roots": ""}
    base.update(overrides)
    cfg = config.load_config(base, app_dir=APP)
    ctx = config.Context(cfg)
    sasdeps.clear_cache()
    saslog.clear_cache()
    return ctx


def norm_str(text: str, nctx: dict, keep_iso: bool = False, dataset_key: bool = False) -> str:
    for real, token in nctx["paths"]:
        text = text.replace(real, token)
        if dataset_key:
            # Dependency keys lowercase paths, including macOS's temporary-directory prefix.
            text = text.replace(real.lower(), token)
    text = re.sub(r"r-\d{8}-\d{6}-[0-9a-f]{4}", "<run>", text)
    text = re.sub(r"\bs-[0-9a-f]{8}\b", "<sched>", text)
    if keep_iso:
        return re.sub(r"(?:[+-]\d{2}:\d{2}|Z)$", "<off>", text, count=1)
    return ISO_RE.sub("<ts>", text)


def _empty(v) -> bool:
    return v is None or v == "" or (isinstance(v, (list, dict)) and not v)


def normalise(value, nctx: dict, key: str = ""):
    if key in OPAQUE_KEYS and not _empty(value):
        return OPAQUE_KEYS[key]
    if isinstance(value, dict):
        if not value:
            return value
        return {norm_str(k, nctx): normalise(v, nctx, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalise(v, nctx) for v in value]
    if isinstance(value, str):
        if not value:
            return value
        if key in TS_KEYS:
            return "<ts>"
        if key in RUN_KEYS:
            return "<run>"
        return norm_str(value, nctx, keep_iso=key == "nextRunAt", dataset_key=key == "key")
    return value


def drop_keys(value, keys):
    if isinstance(value, dict):
        return {k: drop_keys(v, keys) for k, v in value.items() if k not in keys}
    if isinstance(value, list):
        return [drop_keys(v, keys) for v in value]
    return value


def project(payload, spec):
    if spec and spec.startswith("drop:"):
        return drop_keys(payload, set(spec[5:].split(",")))
    if spec == "log-summary" and isinstance(payload, dict):
        lines = payload.get("lines") or []
        if len(lines) > 10:
            payload["lines"] = lines[:5] + lines[-5:]
        payload["issues"] = (payload.get("issues") or [])[:50]
        payload["lineNumbers"] = {k: v[:50] for k, v in (payload.get("lineNumbers") or {}).items()}
    return payload


def big_log(count: int) -> str:
    out = []
    for i in range(1, count + 1):
        line = f"line {i} plain text"
        if i % 7 == 0:
            line = f"{str(i).ljust(10)} data work.t{i}; set work.s{i}; run;"
        if i % 50 == 0:
            line = f"NOTE: The data set WORK.T{i} has {i} observations and 3 variables."
        if i % 900 == 0:
            line = f"NOTE: Variable V{i} is uninitialized."
        if i % 700 == 0:
            line = f"WARNING: Synthetic warning {i}."
        if i % 1000 == 1 and i > 1:
            line = f"       continuation of error {i - 1}"
        if i % 1000 == 0:
            line = f"ERROR: Synthetic failure {i}."
        out.append(line)
    return "\n".join(out) + "\n"


def subst(value, env: dict):
    if isinstance(value, str):
        for tok in ("<lastRun>", "<root>", "<tmp>", "<rscript>", "<python>"):
            if env.get(tok) is not None:
                value = value.replace(tok, env[tok])
        return value
    if isinstance(value, dict):
        return {subst(k, env): subst(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [subst(v, env) for v in value]
    return value


def json_diff(a, b, path: str = "$"):
    """First differing path, with JSON types compared strictly (3 vs 3.0 differ)."""
    if isinstance(a, dict) != isinstance(b, dict) or isinstance(a, list) != isinstance(b, list):
        return f"{path}: type {type(a).__name__} vs {type(b).__name__}"
    if isinstance(a, dict):
        if list(a.keys()) != list(b.keys()):
            return f"{path}: keys [{','.join(a)}] vs [{','.join(b)}]"
        for k in a:
            d = json_diff(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} vs {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = json_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    if type(a) is not type(b) or a != b:
        return f"{path}: {a!r} vs {b!r}"
    return None


def export_contract(text: str) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    keep = [ln for ln in lines if re.match(r"^(?:#!|set -u$|@echo off$|# Batch Studio|rem Batch Studio|# Generated|"
                                            r"rem Generated|cd )", ln) or " -sysin " in ln]
    return "\n".join(re.sub(r" \|\| echo .*$", "", ln) for ln in keep)


def wait_run(run_id: str, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    while True:
        rec = runner.run_get(run_id)
        if rec is not None and rec.get("status") not in ("queued", "running"):
            return rec
        if time.time() > deadline:
            raise TimeoutError(f"run {run_id} did not finish in {timeout} s")
        time.sleep(0.1)


def do_step(step: dict, env: dict) -> None:
    kind = step["do"]
    if kind in ("write", "append"):
        path = subst(step["path"], env)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "ab" if kind == "append" else "wb") as handle:
            handle.write(subst(step["text"], env).encode("utf-8"))
    elif kind == "env":
        os.environ[step["name"]] = subst(step["value"], env)
    elif kind == "sleep":
        time.sleep(step["seconds"])
    elif kind == "mkdir":
        os.makedirs(subst(step["path"], env), exist_ok=True)
    elif kind == "touch":
        path = subst(step["path"], env)
        ref = os.stat(subst(step["ref"], env)).st_mtime
        os.utime(path, (ref + step["seconds"], ref + step["seconds"]))
    elif kind == "biglog":
        path = subst(step["path"], env)
        with open(path, "wb") as handle:
            handle.write(big_log(step["lines"]).encode("utf-8"))
        # Keep the log older than its program even on filesystems with coarse timestamps.
        stale_time = time.time() - 60
        os.utime(path, (stale_time, stale_time))
    elif kind == "fake_sas":
        os.environ["BATCH_STUDIO_SAS_CMD"] = fake_sas_cmd()
    elif kind == "wait_run":
        wait_run(env["<lastRun>"])
    else:
        raise ValueError(f"unknown step {kind}")


def replay(case: str, tmp: str):
    with open(os.path.join(PARITY, f"{case}.json"), encoding="utf-8") as handle:
        golden = json.load(handle)
    old_tz = os.environ.get("TZ")
    saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}
    os.environ["TZ"] = golden["tz"]
    if hasattr(time, "tzset"):
        time.tzset()
    problems = []
    try:
        case_tmp = os.path.realpath(os.path.join(tmp, case))
        os.makedirs(case_tmp)
        root = os.path.join(case_tmp, "study")
        data = os.path.join(case_tmp, "data")
        env = {"<root>": root, "<tmp>": case_tmp, "<rscript>": shutil.which("Rscript") or "Rscript",
               "<python>": shutil.which("python3") or "python3"}
        overrides = {k: subst(v, env) for k, v in (golden.get("config") or {}).items()}
        if overrides.get("server_roots"):
            os.makedirs(overrides["server_roots"], exist_ok=True)
        ctx = test_ctx(data, **overrides)
        nctx = {"paths": [(root, "<root>"), (os.path.realpath(data), "<data>"), (case_tmp, "<tmp>"), (APP, "<app>")]}
        for token in ("<python>", "<rscript>"):
            if os.path.isabs(env[token]):
                nctx["paths"].append((env[token], token))
        for step in golden["steps"]:
            if "do" in step:
                do_step(step, env)
                continue
            path = subst(step["path"], env)
            query = step.get("query")
            if query:
                q = subst(query, env)
                path += "?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())
            body = step.get("body")
            if body is not None and not isinstance(body, str):
                body = json.dumps(subst(body, env))
            reply = api.handle_request(ctx, step["method"], path, body, user=step.get("user"))
            if reply["status"] != step["status"]:
                problems.append(f"[{step['name']}] status {reply['status']} vs golden {step['status']}: "
                                f"{json.dumps(reply.get('json', reply.get('text')))[:300]}")
                continue
            if "text" in step:
                got = norm_str(reply.get("text") or "", nctx)
                expected = step["text"]
                if step["path"] == "/api/export/script" and not step.get("fullText"):
                    got, expected = export_contract(got), export_contract(expected)
                if got != expected:
                    problems.append(f"[{step['name']}] text differs:\n{got}\n--- golden ---\n{expected}")
                continue
            parsed = json.loads(json.dumps(reply["json"]))
            if step["path"] == "/api/config/settings" and isinstance(parsed, dict) and not golden["case"].startswith("r-"):
                for k in SETTINGS_EXTRA:
                    parsed.pop(k, None)
            if isinstance(parsed, dict) and parsed.get("runId"):
                env["<lastRun>"] = parsed["runId"]
            got = normalise(project(parsed, step.get("project") or ""), nctx)
            d = json_diff(got, step["json"])
            if d:
                problems.append(f"[{step['name']}] {d}")
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        if hasattr(time, "tzset"):
            time.tzset()
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        config.clear_version_cache()
    return problems


CASES = sorted(os.path.basename(p)[:-5] for p in __import__("glob").glob(os.path.join(PARITY, "r-*.json"))) + ["xyz101", "xyz101-after-run", "cycle", "macro-and-sql", "big-log", "rewritten-log", "schedules"]

if __name__ == "__main__":
    cases = sys.argv[1:] or CASES
    tmp = tempfile.mkdtemp(prefix="bs-parity-")
    total = 0
    for case in cases:
        problems = replay(case, tmp)
        total += len(problems)
        print(f"{case}: {'OK' if not problems else str(len(problems)) + ' problem(s)'}")
        for p in problems[:15]:
            print("   ", p[:600])
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if total else 0)
