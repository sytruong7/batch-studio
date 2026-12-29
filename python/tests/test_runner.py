# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Run engine (R: tests/testthat/test-runner.R): detached workers with fake_sas.py,
the lock and cancel files, policies, change states, run scripts, R and Python
studies, tracing and the progress sidecar."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from helpers import ORDER, AppTest, fake_sas_cmd, rows_of, set_fake, ts, wait_run

from batchstudio import config, procs, runfiles, runner, saslog, store, util


def fake_processes_for(root: str) -> int:
    hits = 0
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                cmd = handle.read().replace(b"\0", b" ").decode("utf-8", "replace")
            with open(f"/proc/{entry}/stat", "rb") as handle:
                state = handle.read().rsplit(b")", 1)[1].split()[0]
        except OSError:
            continue
        if "fake_sas" in cmd and root in cmd and state != b"Z":
            hits += 1
    return hits


class RunnerTest(AppTest):
    def test_split_command_preserves_an_existing_executable_path_with_spaces(self):
        directory = os.path.join(self.tmp, "SAS home")
        os.mkdir(directory)
        executable = os.path.join(directory, "sas.exe")
        with open(executable, "w", encoding="utf-8"):
            pass

        self.assertEqual(util.split_command(executable), [executable])
        self.assertEqual(util.split_command(f'  "{executable}"  '), [executable])
        self.assertEqual(util.unquote_args(util.split_command(f'"{executable}" -memsize 4G')),
                         [executable, "-memsize", "4G"])
        self.assertEqual(util.split_command("sas -nosplash"), ["sas", "-nosplash"])

    def test_invalid_stored_timeout_is_ignored(self):
        store.write_json(os.path.join(store.data_dir(), "settings.json"), {"timeoutMinutes": "soon"})
        self.assertEqual(runner.normalize_options({}, store.load_settings())["timeoutMinutes"], 0)

    def test_waves_never_start_a_consumer_before_its_producer(self):
        root = self.run_study()
        status, body = self.start(root)
        self.assertEqual(status, 201)
        record = wait_run(body["runId"], 90)
        rows = rows_of(record)
        self.assertEqual({r["status"] for r in rows.values()}, {"Ran"})
        self.assertGreaterEqual(ts(rows["adae.sas"]["startedAt"]), ts(rows["adsl.sas"]["endedAt"]))
        self.assertGreaterEqual(ts(rows["adtte.sas"]["startedAt"]), ts(rows["adae.sas"]["endedAt"]))
        self.assertEqual(rows["adae.sas"]["dependsOn"], ["ae.sas", "adsl.sas"])
        self.assertEqual(record["status"], "finished")
        self.assertFalse(os.path.exists(runfiles.lock_path(root)))
        self.assertIsNone(runfiles.active_run(root))

    def test_change_states(self):
        root = self.run_study("sleep=0.05 exit=0")

        def changes():
            status, body = self.call("POST", "/api/scan", {"root": root})
            return {p["name"]: p["change"] for p in body["programs"]}

        self.assertEqual(set(changes().values()), {""})
        wait_run(self.start(root, order=["ts.sas", "dm.sas"], mode="sequential")[1]["runId"])
        got = changes()
        self.assertEqual(got["ts.sas"], "")
        self.assertEqual(got["ae.sas"], "new")
        time.sleep(1.1)
        path = os.path.join(root, "pgm", "sdtm", "ts.sas")
        set_fake(path, "sleep=0.05 exit=0 changed=1")
        self.assertEqual(changes()["ts.sas"], "modified")

    def test_skip_dependents_only(self):
        root = self.run_study("sleep=0.05 exit=0")
        set_fake(os.path.join(root, "pgm", "sdtm", "dm.sas"), "error=1")
        rows = rows_of(wait_run(self.start(root)[1]["runId"], 90))
        self.assertEqual(rows["dm.sas"]["status"], "Error")
        self.assertEqual(rows["adsl.sas"]["status"], "Skipped")
        self.assertEqual(rows["adsl.sas"]["skipReason"], "upstream failed: dm.sas")
        self.assertEqual(rows["adtte.sas"]["skipReason"], "upstream failed: dm.sas")
        self.assertEqual(rows["ae.sas"]["status"], "Ran")

    def test_errors_in_the_log_fail_the_program_even_when_it_exits_0(self):
        root = self.run_study("sleep=0.05 exit=0")
        set_fake(os.path.join(root, "pgm", "sdtm", "dm.sas"), "error=1 exit=0")
        record = wait_run(self.start(root)[1]["runId"], 90)
        rows = rows_of(record)
        self.assertEqual((rows["dm.sas"]["status"], rows["dm.sas"]["exitCode"]), ("Error", 0))
        self.assertEqual(rows["dm.sas"]["skipReason"], "errors in the log")
        self.assertEqual(rows["adsl.sas"]["skipReason"], "upstream failed: dm.sas")
        self.assertEqual(record["summary"]["errors"], 1)

    def test_r_log_lines_that_only_begin_with_the_word_error(self):
        path = os.path.join(self.tmp, "words.log")
        for text, errors in (("Error bars drawn", 0), ("Error rate: 5%", 0), ("Errors: 0", 0), ("Error: boom", 1),
                             ("Error : boom", 1), ("Error in f(x) : boom", 1), ("Error in `f()`:", 1)):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            with self.subTest(text=text):
                self.assertEqual(saslog.code_summary(path, "r")["actionable"]["errors"], errors)

    def test_continue_runs_everything(self):
        root = self.run_study("sleep=0.05 exit=0")
        set_fake(os.path.join(root, "pgm", "sdtm", "dm.sas"), "error=1")
        rows = rows_of(wait_run(self.start(root, policy="continue")[1]["runId"], 90))
        self.assertEqual(rows["dm.sas"]["status"], "Error")
        self.assertEqual(rows["adsl.sas"]["status"], "Ran")

    def test_stop_cancels_the_rest(self):
        root = self.run_study("sleep=0.05 exit=0")
        set_fake(os.path.join(root, "pgm", "sdtm", "ts.sas"), "error=1")
        record = wait_run(self.start(root, mode="sequential", policy="stop")[1]["runId"], 60)
        rows = rows_of(record)
        self.assertEqual(rows["ts.sas"]["status"], "Error")
        self.assertEqual(rows["dm.sas"]["status"], "Cancelled")
        self.assertEqual(rows["dm.sas"]["skipReason"], "stopped after a failure")

    @unittest.skipUnless(os.path.isdir("/proc"), "process listing needs /proc")
    def test_cancel_stops_the_run_within_6_s_and_leaves_no_sas_process(self):
        self.ctx.cfg["cancel_backstop"] = False
        root = self.run_study()
        set_fake(os.path.join(root, "pgm", "sdtm", "ts.sas"), "sleep=30 exit=0")
        run_id = self.start(root, mode="sequential")[1]["runId"]
        deadline = time.time() + 20
        while time.time() < deadline and rows_of(runner.run_get(run_id))["ts.sas"]["status"] != "Running":
            time.sleep(0.1)
        time.sleep(0.3)
        t0 = time.time()
        status, body = self.call("POST", f"/api/runs/{run_id}/cancel")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        record = wait_run(run_id, 15)
        self.assertLess(time.time() - t0, 6)
        self.assertEqual(record["status"], "cancelled")
        self.assertTrue(all(r["status"] in ("Cancelled", "Error") for r in record["programs"]))
        self.assertEqual(rows_of(record)["ts.sas"]["skipReason"], "cancelled")
        time.sleep(0.5)
        self.assertEqual(fake_processes_for(root), 0)
        self.assertFalse(os.path.exists(runfiles.lock_path(root)))

    def test_a_second_start_conflicts_with_409_and_names_the_active_run(self):
        root = self.run_study()
        set_fake(os.path.join(root, "pgm", "sdtm", "ts.sas"), "sleep=3 exit=0")
        run_id = self.start(root, mode="sequential")[1]["runId"]
        status, body = self.start(root)
        self.assertEqual(status, 409)
        self.assertEqual(body["activeRunId"], run_id)
        status, body = self.call("GET", "/api/runs", query={"root": root})
        self.assertEqual(body["active"], run_id)
        self.call("POST", f"/api/runs/{run_id}/cancel")
        wait_run(run_id, 30)

    def test_a_stale_lock_with_a_dead_worker_is_reclaimed_and_its_run_marked(self):
        root = self.run_study("sleep=0.05 exit=0")
        from batchstudio import study
        old = runner.build_record({"root": root, "programs": ["ts.sas"]}, programs=study.study(self.ctx, root)["programs"])
        old["status"] = "running"
        store.write_json(runfiles.run_file(root, old["runId"]), old)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        store.write_json(runfiles.lock_path(root), {"runId": old["runId"], "pid": dead.pid, "host": util.host(),
                                                    "startedAt": util.now_iso()})
        status, body = self.start(root, mode="sequential", order=["ts.sas"])
        self.assertEqual(status, 201)
        marked = store.read_json(runfiles.run_file(root, old["runId"]), None)
        self.assertEqual(marked["status"], "finished")
        self.assertEqual(marked["programs"][0]["status"], "Error")
        self.assertEqual(marked["programs"][0]["skipReason"], "worker stopped")
        wait_run(body["runId"], 60)

    def test_a_lock_from_another_host_is_kept_until_it_is_old_and_quiet(self):
        root = self.run_study("sleep=0.05 exit=0")
        store.write_json(runfiles.lock_path(root), {"runId": "r-x", "pid": 1, "host": "elsewhere", "startedAt": ""})
        self.assertFalse(runfiles.lock_is_stale(root, runfiles.lock_read(root)))
        old = time.time() - 25 * 3600
        os.utime(runfiles.lock_path(root), (old, old))
        self.assertTrue(runfiles.lock_is_stale(root, runfiles.lock_read(root)))

    def test_host_names_compare_case_insensitively(self):
        self.assertTrue(util.same_host("SASPC01", "saspc01"))

    def test_a_manual_order_that_breaks_dependencies_needs_confirmation(self):
        root = self.run_study("sleep=0.05 exit=0")
        status, body = self.start(root, mode="sequential", order=["adsl.sas", "dm.sas"])
        self.assertEqual(status, 400)
        self.assertEqual(body["violations"], [{"consumer": "adsl.sas", "producer": "dm.sas"}])
        status, body = self.start(root, mode="sequential", order=["adsl.sas", "dm.sas"], confirmViolations=True)
        self.assertEqual(status, 201)
        record = wait_run(body["runId"])
        self.assertEqual(record["orderOverrides"], [{"consumer": "adsl.sas", "producer": "dm.sas"}])

    def test_production_only_runs_production_programs(self):
        root = self.run_study("sleep=0.05 exit=0")
        store.write_json(store.study_file(root, "status.json"), {"TS.sas": "Production"})
        status, body = self.call("POST", "/api/runs", {"root": root, "programs": ["ts.sas", "dm.sas"],
                                                       "options": {"productionOnly": True}})
        self.assertEqual(status, 201)
        record = wait_run(body["runId"])
        self.assertEqual([r["name"] for r in record["programs"]], ["ts.sas"])
        self.assertEqual(record["excludedPrograms"][0]["status"], "Development")

    def test_script_export(self):
        root = self.study()
        self.call("POST", "/api/scan", {"root": root})
        programs = __import__("batchstudio.study", fromlist=["study"]).study(self.ctx, root)["programs"]
        script = runner.export_script(root, programs, ORDER, "linux", "sas")
        lines = script.split("\n")
        markers = [ln[len("# PROGRAM: "):] for ln in lines if ln.startswith("# PROGRAM:")]
        self.assertEqual(markers, ORDER)
        self.assertEqual(script.count("-sysin"), 9)
        self.assertLess(script.index("dm.sas"), script.index("adsl.sas"))
        bat = runner.export_script(root, programs, ORDER, "windows", "sas")
        self.assertIn("REM PROGRAM: dm.sas", bat)
        self.assertIn("cd /d", bat)
        self.assertIn("^|start^|", bat)
        self.assertIn("|start|", script)
        self.assertEqual(runner.parse_run_script(script), ORDER)

    def test_run_script_markers_parse_with_crlf_and_escaped_windows_percents(self):
        text = "@echo off\r\nREM PROGRAM: a%%b.sas\r\nrem program: c.sas  \r\n# PROGRAM: d.sas\r\n"
        self.assertEqual(runner.parse_run_script(text), ["a%b.sas", "c.sas", "d.sas"])

    def test_export_script_replies_with_text_plain(self):
        root = self.study()
        self.call("POST", "/api/scan", {"root": root})
        status, text, ctype = self.call("POST", "/api/export/script", {"root": root, "order": ORDER, "os": "linux"})
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "text/plain; charset=utf-8")
        self.assertTrue(text.startswith("#!/bin/sh\nset -u\n"))

    def test_sequential_workers_append_ordered_progress_events(self):
        root = self.run_study("sleep=0.05 exit=0")
        record = wait_run(self.start(root, mode="sequential", order=["ts.sas", "dm.sas"])[1]["runId"])
        status, body = self.call("GET", f"/api/runs/{record['runId']}/progress", query={"offset": 0})
        events = [ln.split("|") for ln in body["lines"]]
        self.assertEqual([e[1] for e in events], ["run-start", "start", "end", "start", "end", "run-end"])
        self.assertEqual(events[2][4:9], ["ts.sas", "Ran", "0", "0", "0"])
        self.assertEqual(events[-1][5], "finished")
        status, again = self.call("GET", f"/api/runs/{record['runId']}/progress", query={"offset": body["offset"]})
        self.assertEqual(again["lines"], [])

    def test_progress_files_are_pruned_along_with_old_run_records(self):
        root = self.study()
        folder = store.runs_dir(root)
        os.makedirs(folder)
        for i in range(runner.KEEP_RUNS + 2):
            for suffix in (".json", ".progress.log", ".worker.log"):
                open(os.path.join(folder, f"r-20260101-0000{i:03d}-abcd{suffix}"), "w").close()
        runner.prune_runs(root)
        left = os.listdir(folder)
        self.assertEqual(len([f for f in left if f.endswith(".json")]), runner.KEEP_RUNS)
        self.assertNotIn("r-20260101-0000000-abcd.progress.log", left)
        self.assertNotIn("r-20260101-0000001-abcd.worker.log", left)

    def test_run_records_count_log_notes_per_program(self):
        root = self.run_study("sleep=0.05 exit=0")
        record = wait_run(self.start(root, mode="sequential", order=["ts.sas"])[1]["runId"])
        self.assertGreater(record["programs"][0]["issues"]["notes"], 0)

    def test_python_studies_run_retain_console_output_and_exit_one_is_an_error(self):
        root = os.path.join(self.tmp, "py")
        os.makedirs(root)
        store.save_study_language(root, "python")
        with open(os.path.join(root, "ok.py"), "w") as handle:
            handle.write("print('hello')\n")
        with open(os.path.join(root, "bad.py"), "w") as handle:
            handle.write("import sys\nprint('partial')\nsys.exit(1)\n")
        os.environ["BATCH_STUDIO_PYTHON_CMD"] = sys.executable
        self.call("POST", "/api/scan", {"root": root})
        status, body = self.call("POST", "/api/runs", {"root": root, "programs": ["ok.py", "bad.py"]})
        self.assertEqual(status, 201)
        rows = rows_of(wait_run(body["runId"]))
        self.assertEqual(rows["ok.py"]["status"], "Ran")
        self.assertEqual(rows["bad.py"]["status"], "Error")
        self.assertEqual(rows["bad.py"]["exitCode"], 1)
        with open(os.path.join(root, "bad.log"), encoding="utf-8") as handle:
            log = handle.read()
        self.assertIn("partial", log)
        self.assertIn("Command: ", log)

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript is not available")
    def test_r_studies_run_with_rscript_and_skip_failed_dependents(self):
        root = os.path.join(self.tmp, "rstudy")
        os.makedirs(root)
        store.save_study_language(root, "r")
        files = {"ok.R": 'cat("hi\\n")\n', "bad.R": 'saveRDS(1, "result.rds"); stop("boom")\n',
                 "dependent.R": 'readRDS("result.rds"); cat("should not run\\n")\n'}
        for name, text in files.items():
            with open(os.path.join(root, name), "w") as handle:
                handle.write(text)
        os.environ["BATCH_STUDIO_R_CMD"] = shutil.which("Rscript")
        self.call("POST", "/api/scan", {"root": root})
        status, body = self.call("POST", "/api/runs", {"root": root, "programs": ["ok.R", "bad.R", "dependent.R"]})
        self.assertEqual(status, 201)
        record = wait_run(body["runId"], 90)
        rows = rows_of(record)
        self.assertEqual(record["language"], "r")
        self.assertEqual(rows["ok.R"]["status"], "Ran")
        self.assertEqual(rows["bad.R"]["status"], "Error")
        self.assertEqual(rows["dependent.R"]["status"], "Skipped")
        with open(os.path.join(root, "ok.log"), encoding="utf-8") as handle:
            self.assertIn("hi", handle.read())

    def test_windows_commands_and_scripts_drop_the_quotes_of_a_sas_path_with_spaces(self):
        with mock.patch.object(util, "IS_WINDOWS", True):
            sas = util.split_command('"C:\\Program Files\\SAS\\sas.exe"')
            cmd = runner.build_command(sas, "C:\\s\\a.sas", "C:\\s\\a.log", "C:\\s\\a.lst", '-set "a b"')
            script = runner.export_script("C:\\s", [{"name": "a.sas", "path": "C:\\s\\a.sas"}], ["a.sas"], "windows", sas)
        self.assertEqual(cmd[0], "C:\\Program Files\\SAS\\sas.exe")
        self.assertEqual(cmd[7:], ["-set", "a b", "-nosplash", "-icon"])
        self.assertIn('\n"C:\\Program Files\\SAS\\sas.exe" -sysin C:\\s\\a.sas ', script)

    def test_build_command_adds_sas_flags_only_for_real_sas(self):
        cmd = runner.build_command(["/opt/sas/sas"], "/s/a.sas", "/s/a.log", "/s/a.lst", "-nonews")
        self.assertEqual(cmd[:7], ["/opt/sas/sas", "-sysin", "/s/a.sas", "-log", "/s/a.log", "-print", "/s/a.lst"])
        self.assertIn("-nonews", cmd)
        self.assertIn("-nosplash" if util.IS_WINDOWS else "-noterminal", cmd)
        self.assertNotIn("-noterminal", runner.build_command(["python3", "fake_sas.py"], "a", "b", "c"))
        self.assertEqual(runner.build_command(["Rscript"], "/s/a.R", "", "", "--vanilla", "r"),
                         ["Rscript", "--vanilla", "/s/a.R"])

    def test_child_env_inherits_or_is_cleaned(self):
        self.assertIsNone(util.child_env({}))
        env = util.child_env({"A": "1", "": "x", "B=C": "y"}, current={"PATH": "/bin", "A": "0"}, windows=False)
        self.assertEqual(env, {"PATH": "/bin", "A": "1"})
        env = util.child_env({"path": "/x"}, current={"PATH": "/bin"}, windows=True)
        self.assertEqual(env, {"path": "/x"})


if __name__ == "__main__":
    unittest.main()
