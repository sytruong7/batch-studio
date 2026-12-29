# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Brief R01: api.dispatch, build_run_record and the run-worker CLI.

Run from the R edition's root:  python3 -m unittest -q tests.python.test_api_dispatch
"""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

try:
    from . import helpers
except ImportError:
    import helpers

import api
import batch_studio
import sasdeps
import store

APP = helpers.ROOT / "python" / "batch_studio.py"


def sas_cmd_env() -> str:
    return " ".join(f'"{p}"' for p in helpers.FAKE_SAS)  # Windows does not treat single quotes as quotes


class DispatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = tempfile.TemporaryDirectory()
        store.configure(cls.data.name)
        os.environ["BATCH_STUDIO_SAS_CMD"] = sas_cmd_env()
        cls.server = batch_studio.Server(("127.0.0.1", 0), batch_studio.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.environ.pop("BATCH_STUDIO_SAS_CMD", None)
        cls.data.cleanup()

    def setUp(self):
        sasdeps.clear_cache()
        self.study = helpers.TempStudy(fake="sleep=0.05 exit=0")
        self.root = str(self.study.__enter__())

    def tearDown(self):
        self.study.__exit__(None, None, None)

    def http(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={"Content-Type": "application/json", **(headers or {})})
        resp = conn.getresponse()
        data = resp.read().decode("utf-8")
        ctype = resp.getheader("Content-Type")
        conn.close()
        return resp.status, data, ctype

    def test_plan_equals_http_reply(self):
        api.dispatch("POST", "/api/scan", body={"root": self.root})
        status, payload, ctype = api.dispatch("POST", "/api/plan", body={"root": self.root})
        h_status, h_data, _ = self.http("POST", "/api/plan", {"root": self.root})
        self.assertEqual((status, ctype), (200, api.JSON_TYPE))
        plan_http = json.loads(h_data)
        payload.pop("scannedAt")
        plan_http.pop("scannedAt")
        self.assertEqual(h_status, 200)
        self.assertEqual(payload, plan_http)

    def test_bundled_server_refuses_foreign_origin(self):
        headers = {"Origin": "https://other.example"}
        for method, route in (("GET", "/api/version"), ("POST", "/api/plan")):
            with self.subTest(method=method):
                self.assertEqual(self.http(method, route, headers=headers)[0], 403)
        self.assertEqual(self.http("GET", "/api/version")[0], 200)
        framed = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.http("GET", "/", headers=framed)[0], 403)
        self.assertEqual(self.http("GET", "/")[0], 200)

    def test_unknown_route_is_404(self):
        status, payload, _ = api.dispatch("GET", "/api/nothing-here")
        self.assertEqual(status, 404)
        self.assertEqual(payload, {"ok": False, "error": "unknown endpoint GET /api/nothing-here"})

    def test_invalid_json_body_is_400(self):
        out = json.loads(api.dispatch_json("POST", "/api/scan", "{}", "{not json"))
        self.assertEqual(out["status"], 400)
        self.assertTrue(out["json"]["error"].startswith("Invalid JSON"))

    def test_export_script_is_text(self):
        api.dispatch("POST", "/api/scan", body={"root": self.root})
        status, text, ctype = api.dispatch("POST", "/api/export/script",
                                           body={"root": self.root, "order": ["ts.sas", "dm.sas"], "os": "linux"})
        self.assertEqual(status, 200)
        self.assertEqual(ctype, api.TEXT_TYPE)
        self.assertEqual(text.filename, "batchsubmit.sh")
        self.assertEqual(text.count("-sysin"), 2)
        out = json.loads(api.dispatch_json("POST", "/api/export/script", "{}",
                                           json.dumps({"root": self.root, "order": ["ts.sas"], "os": "windows"})))
        self.assertEqual(out["contentType"], api.TEXT_TYPE)
        self.assertEqual(out["filename"], "batchsubmit.bat")

    def test_build_run_record_violations(self):
        api.dispatch("POST", "/api/scan", body={"root": self.root})
        order = ["adae.sas", "ts.sas", "dm.sas", "ex.sas", "ae.sas", "adsl.sas"]
        out = json.loads(api.build_run_record_json(json.dumps({"root": self.root, "programs": order})))
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["json"]["error"], "order violations")
        self.assertIn({"consumer": "adae.sas", "producer": "adsl.sas"}, out["json"]["violations"])
        ok = json.loads(api.build_run_record_json(json.dumps({"root": self.root, "programs": ["ts.sas"]})))
        self.assertEqual(ok["status"], 200)
        self.assertEqual(ok["json"]["status"], "queued")


class ScanTimestampTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        store.configure(self.data.name)
        sasdeps.clear_cache()
        self.study = helpers.TempStudy()
        self.root = str(self.study.__enter__())

    def tearDown(self):
        self.study.__exit__(None, None, None)
        self.data.cleanup()

    def test_scan_program_modified_time(self):
        fixed = 1735787045
        os.utime(Path(self.root) / "pgm" / "adam" / "adsl.sas", (fixed, fixed))
        status, payload, _ = api.dispatch("POST", "/api/scan", body={"root": self.root})
        self.assertEqual(status, 200)
        for program in payload["programs"]:
            self.assertRegex(program.get("modifiedAt", ""),
                             r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{4}$")
            if program["name"] == "adsl.sas":
                self.assertEqual(program["modifiedAt"], time.strftime(
                    "%Y-%m-%dT%H:%M:%S%z", time.localtime(fixed)))



class RunWorkerTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        store.configure(self.data.name)
        sasdeps.clear_cache()
        self.study = helpers.TempStudy(fake="sleep=0.05 exit=0")
        self.root = str(self.study.__enter__())
        batch_studio.allow_root(self.root)
        self.env = dict(os.environ, BATCH_STUDIO_SAS_CMD=sas_cmd_env(), BATCH_STUDIO_DATA_DIR=self.data.name)

    def tearDown(self):
        self.study.__exit__(None, None, None)
        self.data.cleanup()

    def prepare(self, programs, mode="waves"):
        os.environ["BATCH_STUDIO_SAS_CMD"] = sas_cmd_env()
        try:
            out = json.loads(api.build_run_record_json(json.dumps({
                "root": self.root, "programs": programs,
                "options": {"executionMode": mode, "maxWorkers": 4}})))
        finally:
            os.environ.pop("BATCH_STUDIO_SAS_CMD", None)
        self.assertEqual(out["status"], 200, out)
        record = out["json"]
        runfile = store.runs_dir(self.root) / f"{record['runId']}.json"
        store.write_json(runfile, record)
        lock = store.runs_dir(self.root) / "active.lock"
        store.write_json(lock, {"runId": record["runId"], "pid": 0, "host": "", "startedAt": ""})
        return record, runfile, lock

    def test_run_route_overwrites_body_user(self):
        api.dispatch("POST", "/api/scan", body={"root": self.root})
        with mock.patch.dict(os.environ, {"BATCH_STUDIO_SAS_CMD": sas_cmd_env()}):
            status, reply, _ = api.dispatch("POST", "/api/runs", body={
                "root": self.root, "programs": ["ts.sas"], "user": {"id": "mallory"}})
        self.assertEqual(status, 201, reply)
        record = batch_studio.runner.wait_for(reply["runId"], timeout=90)
        self.assertEqual(record["user"]["id"], batch_studio.whoami()["id"])
        self.assertEqual(batch_studio.runner.list_runs(self.root, user="nobody"), [])
        status, filtered, _ = api.dispatch("GET", "/api/runs", query={"root": self.root, "user": "nobody"})
        self.assertEqual(status, 200)
        self.assertEqual(filtered["runs"], [])

    def test_list_runs_user_filter_applies_before_limit(self):
        for stamp, user in [("000001", {"id": "CaseUser"}), ("000002", {"id": "caseuser"}), ("000003", None)]:
            run_id = f"r-20990101-{stamp}-abcd"
            record = {"runId": run_id, "programs": [{"name": "ts.sas"}]}
            if user is not None:
                record["user"] = user
            store.write_json(store.runs_dir(self.root) / f"{run_id}.json", record)
        rows = batch_studio.runner.list_runs(self.root, limit=1, program="ts.sas", user="CaseUser")
        self.assertEqual([row["runId"] for row in rows], ["r-20990101-000001-abcd"])
        rows = batch_studio.runner.list_runs(self.root, user="caseuser")
        self.assertEqual([row["runId"] for row in rows], ["r-20990101-000002-abcd"])
        self.assertEqual(len(batch_studio.runner.list_runs(self.root)), 3)

    def test_schedule_route_and_saved_owner(self):
        api.dispatch("POST", "/api/scan", body={"root": self.root})
        status, schedule, _ = api.dispatch("POST", "/api/schedules", body={
            "studyRoot": self.root, "name": "Nightly", "type": "daily", "time": "23:59", "enabled": False,
            "startDate": time.strftime("%Y-%m-%d", time.localtime(time.time() + 172800)),
            "endDate": time.strftime("%Y-%m-%d", time.localtime(time.time() + 259200)),
            "selection": {"mode": "programs", "programs": ["ts.sas"]}, "user": {"id": "mallory"}})
        self.assertEqual(status, 200, schedule)
        self.assertEqual(schedule["user"]["id"], batch_studio.whoami()["id"])
        schedule["user"] = {"id": "saved-owner"}
        with mock.patch.dict(os.environ, {"BATCH_STUDIO_SAS_CMD": sas_cmd_env()}):
            run_id = batch_studio.scheduled_start(schedule)
        record = batch_studio.runner.wait_for(run_id, timeout=90)
        self.assertEqual(record["user"]["id"], "saved-owner")

    def test_run_worker_executes_record(self):
        sasdeps.clear_cache()
        programs = sasdeps.scan_study(self.root)
        order = sasdeps.plan_run(programs).order
        _, runfile, lock = self.prepare(order)
        proc = subprocess.run([sys.executable, str(APP), "--data-dir", self.data.name, "run-worker", str(runfile)],
                              capture_output=True, text=True, env=self.env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = json.loads(runfile.read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "finished")
        self.assertEqual([r["status"] for r in record["programs"]], ["Ran"] * 9)
        for row in record["programs"]:
            self.assertIs(type(row["issues"]["notes"]), int)
        self.assertTrue(any(row["issues"]["notes"] > 0 for row in record["programs"]))

    def test_errors_in_the_log_fail_the_program(self):
        program = Path(self.root) / "pgm" / "sdtm" / "dm.sas"
        program.write_text("/* fake: sleep=0.05 exit=0 error=1 */\n" + re.sub(r"/\*\s*fake:.*?\*/", "", program.read_text()))
        sasdeps.clear_cache()
        _, runfile, lock = self.prepare(sasdeps.plan_run(sasdeps.scan_study(self.root)).order)
        subprocess.run([sys.executable, str(APP), "--data-dir", self.data.name, "run-worker", str(runfile)],
                       capture_output=True, text=True, env=self.env, timeout=120)
        rows = {r["name"]: r for r in json.loads(runfile.read_text(encoding="utf-8"))["programs"]}
        self.assertEqual((rows["dm.sas"]["status"], rows["dm.sas"]["exitCode"]), ("Error", 0))
        self.assertEqual(rows["dm.sas"]["skipReason"], "errors in the log")
        self.assertFalse(lock.exists())

    def test_change_states(self):
        def scan_changes():
            status, payload, _ = api.dispatch("POST", "/api/scan", body={"root": self.root})
            self.assertEqual(status, 200)
            return {p["name"]: p.get("change") for p in payload["programs"]}

        self.assertEqual(set(scan_changes().values()), {""})
        programs = sasdeps.scan_study(self.root)
        _, runfile, _ = self.prepare(sasdeps.plan_run(programs).order)
        proc = subprocess.run([sys.executable, str(APP), "--data-dir", self.data.name,
                               "run-worker", str(runfile)], capture_output=True, text=True,
                              env=self.env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = json.loads(runfile.read_text(encoding="utf-8"))
        self.assertTrue(all(row.get("programModifiedAt") for row in record["programs"]))
        self.assertEqual(set(scan_changes().values()), {""})
        path = Path(self.root) / "pgm" / "adam" / "adsl.sas"
        future = time.time() + 120
        os.utime(path, (future, future))
        (Path(self.root) / "pgm" / "zz.sas").write_text("data work.x; run;\n", encoding="utf-8")
        changed = scan_changes()
        self.assertEqual(changed["adsl.sas"], "modified")
        self.assertEqual(changed["zz.sas"], "new")
        self.assertEqual(changed["dm.sas"], "")

    def test_change_states_legacy_and_last_executed_row(self):
        programs = sasdeps.scan_study(self.root)
        program = next(p for p in programs if p.name == "adsl.sas")
        fixed = 1767225600  # 2026-01-01 00:00:00 UTC
        os.utime(program.path, (fixed + 0.9, fixed + 0.9))
        folder = store.runs_dir(self.root)

        def save_row(stamp, row):
            store.write_json(folder / f"r-20260101-{stamp}-abcd.json", {"programs": [row]})

        save_row("000001", {"name": program.name, "status": "Error",
                            "programModifiedAt": "2026-01-01T02:00:00+0200"})
        save_row("000002", {"name": program.name, "status": "Skipped",
                            "programModifiedAt": "2025-01-01T00:00:00+0000"})
        self.assertEqual(batch_studio.runner.change_states(self.root, [program])[program.name], "")
        os.utime(program.path, (fixed - 1, fixed - 1))
        self.assertEqual(batch_studio.runner.change_states(self.root, [program])[program.name], "modified")
        save_row("000003", {"name": program.name, "status": "Ran", "startedAt": "2026-01-01T00:00:00+0000"})
        self.assertEqual(batch_studio.runner.change_states(self.root, [program])[program.name], "")
        os.utime(program.path, (fixed + 1, fixed + 1))
        self.assertEqual(batch_studio.runner.change_states(self.root, [program])[program.name], "modified")

    def test_run_worker_honours_cancel_file(self):
        helpers.set_fake(Path(self.root), "ts.sas", "sleep=30 exit=0")
        record, runfile, lock = self.prepare(["ts.sas", "dm.sas"], mode="sequential")
        proc = subprocess.Popen([sys.executable, str(APP), "--data-dir", self.data.name, "run-worker", str(runfile)],
                                env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        (store.runs_dir(self.root) / f"{record['runId']}.cancel").write_text("cancel", encoding="utf-8")
        proc.wait(timeout=15)
        final = json.loads(runfile.read_text(encoding="utf-8"))
        self.assertEqual(final["status"], "cancelled")
        self.assertTrue(all(r["status"] in {"Cancelled", "Error"} for r in final["programs"]))
        self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
