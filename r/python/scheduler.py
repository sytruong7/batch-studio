# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - scheduled runs.

Recurrence fields, validation and summary wording are ported from DoLoup.
Firing is redesigned: every schedule carries nextRunAt and fires when
now >= nextRunAt, instead of DoLoup's 60-second poll for an exact HH:MM, which
can step over the minute. Missed and overlapping firings are recorded.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import threading
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional

import store

WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
FULL_DAY = {"Sun": "Sunday", "Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday",
            "Thu": "Thursday", "Fri": "Friday", "Sat": "Saturday"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
MAX_SLEEP = 30.0
HISTORY_KEEP = 50


def local_now() -> datetime:
    return datetime.now().astimezone()


# ---------------------------------------------------------------------------
# Wording (DoLoup, word for word)
# ---------------------------------------------------------------------------

def _ordinal(day: int) -> str:
    day = max(1, int(day or 1))
    suffix = "th" if 10 <= day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def _time_label(value: str) -> str:
    try:
        hour, minute = [int(p) for p in str(value).split(":", 1)]
    except ValueError:
        hour, minute = 2, 0
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def _join(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _date_label(value: str, year: bool) -> str:
    try:
        y, m, d = [int(p) for p in value.split("-", 2)]
    except ValueError:
        return value
    return f"{MONTHS[m - 1]} {d}, {y}" if year else f"{MONTHS[m - 1]} {d}"


def summary_text(rec: dict) -> str:
    r = rec.get("recurrence", rec)
    kind = r.get("type") or "daily"
    when = _time_label(r.get("time") or "02:00")
    if kind == "weekly":
        days = [FULL_DAY[d] for d in r.get("daysOfWeek") or [] if d in FULL_DAY]
        if not days:
            return ""
        base = f"Runs every {_join(days)} at {when}"
    elif kind == "monthly":
        base = f"Runs on the {_ordinal(r.get('dayOfMonth') or 1)} of every month at {when}"
    else:
        interval = max(1, int(r.get("interval") or 1))
        if interval > 1:
            base = f"Runs every {interval} days at {when}"
        elif r.get("weekdaysOnly"):
            base = f"Runs every weekday at {when}"
        else:
            base = f"Runs every day at {when}"
    if not r.get("startDate"):
        return base
    base += f", from {_date_label(r['startDate'], True)}"
    if r.get("endDate"):
        base += f" to {_date_label(r['endDate'], True)}"
    return base + "."


# ---------------------------------------------------------------------------
# Normalising and validating
# ---------------------------------------------------------------------------

def _parse_date(value, field: str, default: date) -> str:
    raw = str(value or "").strip()
    if not raw:
        return default.isoformat()
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError(f"{field} must be in YYYY-MM-DD format") from None


def _at(day: str, time_value: str, tz) -> datetime:
    return datetime.fromisoformat(f"{day}T{time_value}:00").replace(tzinfo=tz)


def normalize(payload: dict, now: Optional[datetime] = None, existing: Optional[dict] = None) -> dict:
    """Validate a schedule from the UI. Raises ValueError with DoLoup's messages."""
    now = now or local_now()
    payload = payload if isinstance(payload, dict) else {}
    rec_in = payload.get("recurrence") if isinstance(payload.get("recurrence"), dict) else payload
    kind = str(rec_in.get("type") or rec_in.get("scheduleType") or "daily").lower()
    if kind not in {"daily", "weekly", "monthly"}:
        kind = "daily"
    match = re.match(r"^(\d{1,2}):(\d{2})$", str(rec_in.get("time") or "02:00").strip())
    if not match:
        raise ValueError("time must be in HH:MM format")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError("time must be a valid 24-hour time")
    time_value = f"{hour:02d}:{minute:02d}"
    interval = max(1, int(rec_in.get("interval") or 1))
    days = [str(d).strip()[:3].title() for d in rec_in.get("daysOfWeek") or []]
    days = [d for d in WEEKDAYS if d in set(days)]
    if kind == "weekly" and not days:
        raise ValueError("At least one day of week must be selected for a weekly schedule")
    start = _parse_date(rec_in.get("startDate"), "startDate", now.date())
    raw_end = str(rec_in.get("endDate") or "").strip()
    end = _parse_date(raw_end, "endDate", now.date()) if raw_end else ""
    start_dt = _at(start, time_value, now.tzinfo)
    old = (existing or {}).get("recurrence") or {}
    if start != old.get("startDate") or time_value != old.get("time"):
        if start_dt <= now:
            raise ValueError("Start Date and Time must be after the current date and time")
    if end:
        end_dt = _at(end, time_value, now.tzinfo)
        if end_dt <= now:
            raise ValueError("End Date and Time must be after the current date and time")
        if end_dt <= start_dt:
            raise ValueError("End Date must be after Start Date")

    selection = payload.get("selection") if isinstance(payload.get("selection"), dict) else {}
    sel_mode = selection.get("mode") or ("programs" if payload.get("programs") else "classes")
    if sel_mode not in {"programs", "classes", "stale"}:
        raise ValueError("selection.mode must be programs, classes or stale")
    programs = [str(p) for p in (selection.get("programs") or payload.get("programs") or [])]
    classes = [str(c).lower() for c in (selection.get("classes") or [])]
    if sel_mode == "programs" and not programs:
        raise ValueError("Select at least one program for this schedule")
    if sel_mode == "classes" and not classes:
        raise ValueError("Select at least one class for this schedule")
    root = str(payload.get("studyRoot") or (existing or {}).get("studyRoot") or "")
    if not root:
        raise ValueError("studyRoot is required")
    options = dict(payload.get("options") or {})
    recurrence = {
        "type": kind, "interval": interval,
        "weekdaysOnly": bool(rec_in.get("weekdaysOnly")) if kind == "daily" and interval == 1 else False,
        "daysOfWeek": days if kind == "weekly" else [],
        "dayOfMonth": max(1, min(28, int(rec_in.get("dayOfMonth") or 1))) if kind == "monthly" else 1,
        "time": time_value, "startDate": start, "endDate": end,
        "timezone": str(rec_in.get("timezone") or now.tzname() or ""),
    }
    rec = {
        "id": (existing or {}).get("id") or payload.get("id") or f"s-{uuid.uuid4().hex[:8]}",
        "name": str(payload.get("name") or "").strip() or "Scheduled run",
        "enabled": bool(payload.get("enabled", True)),
        "studyRoot": root,
        "recurrence": recurrence,
        "selection": {"mode": sel_mode, "programs": programs, "classes": classes,
                      "includeUpstream": bool(selection.get("includeUpstream")),
                      "replanAtRun": bool(selection.get("replanAtRun", True))},
        "options": {"executionMode": options.get("executionMode") or "sequential",
                    "maxWorkers": int(options.get("maxWorkers") or 2),
                    "failurePolicy": options.get("failurePolicy") or "skip-dependents",
                    "productionOnly": bool(options.get("productionOnly"))},
        "missedRunPolicy": payload.get("missedRunPolicy") if payload.get("missedRunPolicy") in {"skip", "run-once"} else "skip",
        "createdAt": (existing or {}).get("createdAt") or now.isoformat(timespec="seconds"),
        "user": payload.get("user") or (existing or {}).get("user") or {},
        "lastRunAt": (existing or {}).get("lastRunAt", ""),
        "lastRunId": (existing or {}).get("lastRunId", ""),
        "history": (existing or {}).get("history", []),
    }
    rec["summaryText"] = summary_text(rec)
    nxt = next_fire(rec, now)
    rec["nextRunAt"] = nxt.isoformat(timespec="seconds") if nxt else ""
    return rec


# ---------------------------------------------------------------------------
# Next fire time
# ---------------------------------------------------------------------------

def _day_matches(r: dict, day: date, start: date) -> bool:
    if r["type"] == "weekly":
        return WEEKDAYS[(day.weekday() + 1) % 7] in r["daysOfWeek"]
    if r["type"] == "monthly":
        return day.day == r["dayOfMonth"]
    if r.get("weekdaysOnly") and day.weekday() >= 5:
        return False
    return (day - start).days % max(1, r.get("interval") or 1) == 0


def next_fire(rec: dict, after: datetime) -> Optional[datetime]:
    """The first fire time strictly after `after`, or None past the end date."""
    r = rec["recurrence"]
    tz = after.tzinfo
    start = date.fromisoformat(r["startDate"])
    first = max(start, after.date()).toordinal()
    if r.get("endDate"):
        last = date.fromisoformat(r["endDate"]).toordinal()
    else:
        last = min(date.max.toordinal(), first + max(366, int(r.get("interval") or 1) + 1) - 1)
    for day_number in range(first, last + 1):
        day = date.fromordinal(day_number)
        candidate = _at(day.isoformat(), r["time"], tz)
        if candidate > after and _day_matches(r, day, start):
            return candidate
    return None


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def _all_files() -> List[Path]:
    folder = store.data_dir() / "schedules"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def list_schedules(root: Optional[str] = None) -> List[dict]:
    files = [store.schedules_file(root)] if root else _all_files()
    out = []
    for path in files:
        data = store.read_json(path, {"schedules": []})
        out.extend(data.get("schedules", []) if isinstance(data, dict) else [])
    return out


_STORE_LOCK = threading.RLock()


def _save_root(root: str, schedules: List[dict]) -> None:
    store.write_json(store.schedules_file(root), {"schedules": schedules})


def save(payload: dict, now: Optional[datetime] = None) -> dict:
    with _STORE_LOCK:
        existing = get(payload.get("id")) if payload.get("id") else None
        rec = normalize(payload, now, existing)
        rows = [s for s in list_schedules(rec["studyRoot"]) if s["id"] != rec["id"]] + [rec]
        _save_root(rec["studyRoot"], rows)
        return rec


def get(schedule_id: str) -> Optional[dict]:
    return next((s for s in list_schedules() if s["id"] == schedule_id), None)


def delete(schedule_id: str) -> bool:
    with _STORE_LOCK:
        rec = get(schedule_id)
        if not rec:
            return False
        _save_root(rec["studyRoot"], [s for s in list_schedules(rec["studyRoot"]) if s["id"] != schedule_id])
        return True


def set_enabled(schedule_id: str, enabled: bool, now: Optional[datetime] = None) -> Optional[dict]:
    with _STORE_LOCK:
        rec = get(schedule_id)
        if not rec:
            return None
        rec["enabled"] = bool(enabled)
        nxt = next_fire(rec, now or local_now()) if enabled else None
        rec["nextRunAt"] = nxt.isoformat(timespec="seconds") if nxt else ""
        _replace(rec)
        return rec


def _replace(rec: dict) -> None:
    rows = [rec if s["id"] == rec["id"] else s for s in list_schedules(rec["studyRoot"])]
    _save_root(rec["studyRoot"], rows)


def _log(rec: dict, at: datetime, result: str, run_id: str = "", detail: str = "") -> None:
    entry = {"at": at.isoformat(timespec="seconds"), "result": result}
    if run_id:
        entry["runId"] = run_id
    if detail:
        entry["detail"] = detail
    rec["history"] = ([entry] + list(rec.get("history") or []))[:HISTORY_KEEP]


# ---------------------------------------------------------------------------
# Firing
# ---------------------------------------------------------------------------

class Scheduler:
    """start_run(schedule) -> run id; raises an exception with .active_id on overlap."""

    def __init__(self, start_run: Callable[[dict], str], clock: Callable[[], datetime] = local_now):
        self.start_run = start_run
        self.clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def startup(self) -> List[dict]:
        """Record missed firings; run once when the schedule asks for it."""
        now = self.clock()
        changed = []
        with _STORE_LOCK:
            for rec in list_schedules():
                due = rec.get("nextRunAt")
                if not rec.get("enabled") or not due or datetime.fromisoformat(due) > now:
                    continue
                _log(rec, now, "missed", detail=f"was due {due}")
                if rec.get("missedRunPolicy") == "run-once":
                    self._fire(rec, now)
                else:
                    nxt = next_fire(rec, now)
                    rec["nextRunAt"] = nxt.isoformat(timespec="seconds") if nxt else ""
                _replace(rec)
                changed.append(rec)
        return changed

    def tick(self) -> List[dict]:
        now = self.clock()
        fired = []
        with _STORE_LOCK:
            for rec in list_schedules():
                due = rec.get("nextRunAt")
                if rec.get("enabled") and due and datetime.fromisoformat(due) <= now:
                    self._fire(rec, now)
                    _replace(rec)
                    fired.append(rec)
        return fired

    def _fire(self, rec: dict, now: datetime) -> None:
        try:
            run_id = self.start_run(rec)
            _log(rec, now, "started", run_id)
            rec["lastRunId"] = run_id
        except Exception as exc:          # a scheduled firing must never kill the thread
            active = getattr(exc, "active_id", "")
            _log(rec, now, "skipped-overlap" if active else "failed", active, str(exc)[:200])
        rec["lastRunAt"] = now.isoformat(timespec="seconds")
        nxt = next_fire(rec, now)
        rec["nextRunAt"] = nxt.isoformat(timespec="seconds") if nxt else ""

    def seconds_to_next(self) -> float:
        now = self.clock()
        dues = [datetime.fromisoformat(s["nextRunAt"]) for s in list_schedules()
                if s.get("enabled") and s.get("nextRunAt")]
        if not dues:
            return MAX_SLEEP
        return max(0.0, min(MAX_SLEEP, (min(dues) - now).total_seconds()))

    def poke(self) -> None:
        """Wake the thread after an edit."""
        self._wake.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.startup()
        self._thread = threading.Thread(target=self._loop, name="batch-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except OSError as exc:
                sys.stderr.write(f"[scheduler] {exc}\n")
            self._wake.wait(self.seconds_to_next() or 0.5)
            self._wake.clear()


# ---------------------------------------------------------------------------
# OS scheduler export (shown to the user, never installed)
# ---------------------------------------------------------------------------

def os_command(rec: dict, target_os: str, app: Optional[str] = None, python: Optional[str] = None) -> dict:
    app = app or str(Path(__file__).resolve().parents[1] / "batch_studio.py")
    python = python or sys.executable
    r = rec["recurrence"]
    hour, minute = r["time"].split(":")
    if target_os == "windows":
        run = f'"{python}" "{app}" run --schedule {rec["id"]}'
        if r["type"] == "weekly":
            freq = f"/SC WEEKLY /D {','.join(d.upper() for d in r['daysOfWeek'])}"
        elif r["type"] == "monthly":
            freq = f"/SC MONTHLY /D {r['dayOfMonth']}"
        elif r.get("weekdaysOnly"):
            freq = "/SC WEEKLY /D MON,TUE,WED,THU,FRI"
        else:
            freq = f"/SC DAILY /MO {r['interval']}"
        start = date.fromisoformat(r["startDate"]).strftime("%m/%d/%Y")
        end = " /ED " + date.fromisoformat(r["endDate"]).strftime("%m/%d/%Y") if r.get("endDate") else ""
        task_name = re.sub(r'["<>|\\/:*?%\x00-\x1f\x7f-\x9f]', '-', rec["name"])
        if not re.search(r"[^\s-]", task_name):
            task_name = rec["id"]
        tr = run.replace('"', '\\"')
        command = f'schtasks /Create /TN "Batch Studio\\{task_name}" /TR "{tr}" {freq} /ST {r["time"]} /SD {start}{end}'
        notes = "Run in a Command Prompt as the user who should own the job."
    else:
        if r["type"] == "weekly":
            dow = ",".join(str(WEEKDAYS.index(d)) for d in r["daysOfWeek"])
            dom = "*"
        elif r["type"] == "monthly":
            dow, dom = "*", str(r["dayOfMonth"])
        else:
            dow = "1-5" if r.get("weekdaysOnly") else "*"
            dom = "*" if r["interval"] == 1 else f"*/{r['interval']}"
        run = f"{shlex.quote(python)} {shlex.quote(app)} run --schedule {rec['id']}"
        command = f"{int(minute)} {int(hour)} {dom} * {dow} {run}"
        notes = "Add this line with `crontab -e`."
        if r.get("endDate"):
            notes += f" cron has no end date: remove the line after {r['endDate']}."
        notes += f" Every-{r['interval']}-days uses day-of-month steps in cron."
    return {"command": command, "notes": notes, "os": target_os}


def resolve_selection(rec: dict, programs, plan_fn) -> List[str]:
    """Program names to run for a schedule, replanned at run time when asked."""
    plan = plan_fn(programs)
    sel = rec["selection"]
    if sel["mode"] == "programs":
        names = [n for n in plan.order if n in set(sel["programs"])] if sel.get("replanAtRun") \
            else [n for n in sel["programs"] if n in plan.classes]
    elif sel["mode"] == "classes":
        names = [n for n in plan.order if plan.classes[n] in set(sel["classes"])]
    else:
        import sasdeps
        names = sasdeps.stale_programs(plan, programs)
    if sel.get("includeUpstream"):
        import sasdeps
        wanted = set()
        for name in names:
            wanted.update(sasdeps.upstream(plan, name))
        names = [n for n in plan.order if n in wanted]
    return names


def default_os() -> str:
    return "windows" if os.name == "nt" else "linux"
