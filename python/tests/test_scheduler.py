# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Scheduler (R: tests/testthat/test-scheduler.R) with an injected clock."""

from __future__ import annotations

import os
import time
import unittest

from helpers import AppTest, wait_run

from batchstudio import config, errors, runfiles, scheduler, store


def at(text: str):
    return scheduler.dt_parse(text + "-04:00")


def payload(**rec):
    base = {"type": "daily", "time": "02:00", "startDate": "2026-10-20", "endDate": "2026-12-31"}
    base.update(rec)
    return {"name": "Nightly", "studyRoot": "/studies/xyz101", "recurrence": base,
            "selection": {"mode": "classes", "classes": ["sdtm"]}}


class Recorder:
    def __init__(self):
        self.started = []

    def __call__(self, rec):
        self.started.append(rec["id"])
        return f"r-{len(self.started)}"


class SchedulerTest(AppTest):
    def test_fires_once_across_the_minute_gap(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        self.assertEqual(rec["nextRunAt"], "2026-10-20T02:00:00-04:00")
        runs = Recorder()
        self.ctx.clock = lambda: at("2026-10-20T01:59:59.900000")
        self.assertEqual(scheduler.tick(self.ctx, runs), [])
        self.ctx.clock = lambda: at("2026-10-20T02:01:00.200000")
        self.assertEqual(len(scheduler.tick(self.ctx, runs)), 1)
        self.assertEqual(scheduler.tick(self.ctx, runs), [])
        self.assertEqual(runs.started, [rec["id"]])
        saved = scheduler.get(rec["id"])
        self.assertEqual(saved["nextRunAt"], "2026-10-21T02:00:00-04:00")
        self.assertEqual(saved["history"][0]["result"], "started")
        self.assertEqual(saved["lastRunId"], "r-1")

    def test_weekly_monday_and_thursday(self):
        rec = scheduler.normalize(payload(type="weekly", daysOfWeek=["Thu", "Mon"]), at("2026-10-19T12:00:00"))
        cursor, fires = at("2026-10-19T12:00:00"), []
        for _ in range(6):
            cursor = scheduler.next_fire(rec, cursor)
            fires.append(cursor.date().isoformat())
        self.assertEqual(fires, ["2026-10-22", "2026-10-26", "2026-10-29", "2026-11-02", "2026-11-05", "2026-11-09"])
        self.assertEqual(rec["summaryText"],
                         "Runs every Monday and Thursday at 2:00 AM, from October 20, 2026 to December 31, 2026.")

    def test_monthly_day_31_is_clamped_to_28(self):
        rec = scheduler.normalize(payload(type="monthly", dayOfMonth=31, endDate="2027-03-31"), at("2026-10-19T12:00:00"))
        self.assertEqual(rec["recurrence"]["dayOfMonth"], 28)
        self.assertEqual(scheduler.next_fire(rec, at("2027-02-01T00:00:00")).date().isoformat(), "2027-02-28")

    def test_interval_and_weekdays(self):
        rec = scheduler.normalize(payload(interval=3), at("2026-10-19T12:00:00"))
        self.assertEqual(scheduler.next_fire(rec, at("2026-10-20T03:00:00")).date().isoformat(), "2026-10-23")
        rec = scheduler.normalize(payload(weekdaysOnly=True), at("2026-10-19T12:00:00"))
        self.assertEqual(scheduler.next_fire(rec, at("2026-10-23T03:00:00")).date().isoformat(), "2026-10-26")

    def test_an_overlap_is_recorded_as_skipped_overlap(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        self.ctx.clock = lambda: at("2026-10-20T02:00:05")

        def busy(r):
            raise errors.RunConflict("r-active")
        scheduler.tick(self.ctx, busy)
        h = scheduler.get(rec["id"])["history"][0]
        self.assertEqual(h["result"], "skipped-overlap")
        self.assertEqual(h["runId"], "r-active")
        self.assertEqual(h["detail"], "a run is already active for this study: r-active")

    def test_a_failure_is_recorded(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        self.ctx.clock = lambda: at("2026-10-20T02:00:05")

        def broken(r):
            raise errors.RunRequestError("schedule selected no programs")
        scheduler.tick(self.ctx, broken)
        h = scheduler.get(rec["id"])["history"][0]
        self.assertEqual((h["result"], h["detail"]), ("failed", "schedule selected no programs"))

    def test_a_missed_run_fires_once_at_startup_when_asked(self):
        body = payload()
        body["missedRunPolicy"] = "run-once"
        rec = scheduler.save(body, at("2026-10-19T12:00:00"))
        skip = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        self.ctx.clock = lambda: at("2026-10-22T09:00:00")
        runs = Recorder()
        changed = scheduler.startup(self.ctx, runs)
        self.assertEqual(len(changed), 2)
        self.assertEqual(runs.started, [rec["id"]])
        fired = scheduler.get(rec["id"])
        self.assertEqual([h["result"] for h in fired["history"]], ["started", "missed"])
        self.assertEqual(fired["history"][1]["detail"], "was due 2026-10-20T02:00:00-04:00")
        self.assertEqual(fired["nextRunAt"], "2026-10-23T02:00:00-04:00")
        self.assertEqual([h["result"] for h in scheduler.get(skip["id"])["history"]], ["missed"])

    def test_the_firing_lock_lets_one_process_fire_a_due_time(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        runfiles.exclusive_create(scheduler.firing_path(rec, rec["nextRunAt"]), "other process")
        self.ctx.clock = lambda: at("2026-10-20T02:00:05")
        runs = Recorder()
        self.assertEqual(scheduler.tick(self.ctx, runs), [])
        self.assertEqual(runs.started, [])

    def test_old_firing_locks_are_cleaned(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        path = scheduler.firing_path(rec, "x")
        runfiles.exclusive_create(path, "x")
        old = time.time() - 2 * 86400
        os.utime(path, (old, old))
        scheduler.clean_firing()
        self.assertFalse(os.path.exists(path))

    def test_disable_clears_next_run_and_enable_restores_it(self):
        rec = scheduler.save(payload(), at("2026-10-19T12:00:00"))
        off = scheduler.set_enabled(rec["id"], False, at("2026-10-19T12:00:00"))
        self.assertEqual(off["nextRunAt"], "")
        on = scheduler.set_enabled(rec["id"], True, at("2026-10-19T12:00:00"))
        self.assertEqual(on["nextRunAt"], "2026-10-20T02:00:00-04:00")

    def test_seconds_to_next_is_capped(self):
        scheduler.save(payload(), at("2026-10-19T12:00:00"))
        self.ctx.clock = lambda: at("2026-10-20T01:59:50")
        self.assertAlmostEqual(scheduler.seconds_to_next(self.ctx), 10, delta=0.01)
        self.ctx.clock = lambda: at("2026-10-19T12:00:00")
        self.assertEqual(scheduler.seconds_to_next(self.ctx), scheduler.MAX_SLEEP)

    def test_schedule_with_no_end_runs_past_ninety_days(self):
        rec = scheduler.normalize(payload(endDate=""), at("2026-10-19T12:00:00"))
        self.assertEqual(rec["recurrence"]["endDate"], "")
        self.assertEqual(rec["summaryText"], "Runs every day at 2:00 AM, from October 20, 2026.")
        next_run = scheduler.next_fire(rec, at("2027-02-01T03:00:00"))
        self.assertEqual(next_run.date().isoformat(), "2027-02-02")

    def test_open_ended_windows_command_quotes_the_sanitized_name(self):
        raw = payload(endDate="")
        raw["name"] = 'a"b & sample'
        rec = scheduler.normalize(raw, at("2026-10-19T12:00:00"))
        cmd = {"exe": "C:/Python/python.exe", "script": "C:/bs/bs_cli.py"}
        command = scheduler.os_command(rec, "windows", cmd)["command"]
        self.assertIn('/TN "Batch Studio\\a-b & sample" /TR ', command)
        self.assertNotIn(" /ED ", command)
        self.assertEqual(rec["name"], raw["name"])

    def test_weekdays_only_stays_off_weekends_in_both_os_commands(self):
        rec = scheduler.normalize(payload(weekdaysOnly=True), at("2026-10-19T12:00:00"))
        cmd = {"exe": "python3", "script": "bs_cli.py"}
        self.assertIn(" /SC WEEKLY /D MON,TUE,WED,THU,FRI ", scheduler.os_command(rec, "windows", cmd)["command"])
        self.assertIn(" * * 1-5 ", scheduler.os_command(rec, "linux", cmd)["command"])

    def test_os_commands_for_cron_task_scheduler_and_connect(self):
        rec = scheduler.normalize(payload(type="weekly", daysOfWeek=["Mon", "Thu"], time="02:30"),
                                  at("2026-10-19T12:00:00"))
        cmd = {"exe": "/usr/bin/python3", "script": "/opt/bs/bs_cli.py", "extra": ["--data-dir", "/srv/my data"]}
        cron = scheduler.os_command(rec, "linux", cmd)
        self.assertEqual(cron["command"],
                         f"30 2 * * 1,4 /usr/bin/python3 /opt/bs/bs_cli.py --data-dir '/srv/my data' run --schedule {rec['id']}")
        win = scheduler.os_command(rec, "windows", cmd)
        self.assertIn('schtasks /Create /TN "Batch Studio\\Nightly"', win["command"])
        self.assertIn("/SC WEEKLY /D MON,THU /ST 02:30 /SD 10/20/2026 /ED 12/31/2026", win["command"])
        connect = scheduler.os_command(rec, "connect", None, self.ctx.cfg)
        self.assertIn("import bs_cli", connect["command"])
        self.assertIn(f'bs_cli.main(["run", "--schedule", "{rec["id"]}"])', connect["command"])
        self.assertIn("Runs every Monday and Thursday at 2:30 AM", connect["notes"])

    def test_the_loop_thread_fires_a_due_schedule_after_a_poke(self):
        root = self.run_study("sleep=0.05 exit=0")
        now = scheduler.local_now()
        rec = scheduler.save({"studyRoot": root, "recurrence": {"type": "daily", "time": "23:59",
                                                                 "startDate": (now.date().replace(year=now.year + 1)).isoformat(),
                                                                 "endDate": (now.date().replace(year=now.year + 2)).isoformat()},
                              "selection": {"mode": "programs", "programs": ["ts.sas"]}}, now)
        loop = scheduler.Scheduler(self.ctx)
        self.ctx.scheduler = loop
        loop.start()
        self.addCleanup(loop.stop)
        time.sleep(0.5)                      # past the start-up (missed-run) pass
        rec["nextRunAt"] = scheduler.dt_iso(scheduler.local_now())
        scheduler.replace(rec)
        scheduler.poke(self.ctx)
        deadline = time.time() + 20
        while time.time() < deadline and not scheduler.get(rec["id"]).get("lastRunId"):
            time.sleep(0.1)
        run_id = scheduler.get(rec["id"])["lastRunId"]
        self.assertTrue(run_id)
        record = wait_run(run_id)
        self.assertEqual(record["source"], f"schedule:{rec['id']}")


if __name__ == "__main__":
    unittest.main()
