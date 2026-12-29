# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - scheduled runs.

R: R/scheduler.R (recurrence fields, validation and summary wording from
DoLoup). Every schedule carries nextRunAt and fires when
now >= nextRunAt; missed and overlapping firings are recorded in its history.

The loop is a daemon thread woken by poke() after an edit. A firing lock file
(schedules/<hash>.<id>.<due>.firing, exclusive create) makes sure exactly one
process fires each due time, including an R-edition app on the same data folder.

Times are like datetime.now().astimezone(): an instant plus the fixed UTC
offset in force at "now".
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from . import config, runfiles, store, util

WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
FULL_DAY = {"Sun": "Sunday", "Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday",
            "Thu": "Thursday", "Fri": "Friday", "Sat": "Saturday"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
MAX_SLEEP = 30
HISTORY_KEEP = 50


# ---------------------------------------------------------------------------
# Fixed-offset datetimes
# ---------------------------------------------------------------------------

def local_now() -> datetime:
    return datetime.now().astimezone()


def dt_local(text: str) -> datetime:
    fmt = "%Y-%m-%dT%H:%M:%S" if len(text) > 16 else "%Y-%m-%dT%H:%M"
    return datetime.strptime(text, fmt).astimezone()


def dt_at(day: str, time_value: str, tz) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    hh, mm = (int(x) for x in time_value.split(":")[:2])
    return datetime(y, m, d, hh, mm, tzinfo=tz)


def fixed_tz(dt: datetime):
    off = dt.utcoffset() or timedelta(0)
    return timezone(off, dt.tzname()) if dt.tzname() else timezone(off)


def dt_iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def weekday_abbr(day: date) -> str:
    return WEEKDAYS[(day.weekday() + 1) % 7]


_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)(\.\d+)?([+-]\d{2}:?\d{2}|Z)?$")


def dt_parse(text: Any) -> datetime:
    """datetime.fromisoformat for the values both editions write (with or without a colon in the offset)."""
    m = _ISO.match(text if isinstance(text, str) else "")
    if not m:
        raise ValueError(f"Invalid isoformat string: '{text}'")
    day, clock, frac, off = m.groups()
    if len(clock) == 5:
        clock += ":00"
    base = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M:%S")
    if frac:
        base = base + timedelta(microseconds=round(float(frac) * 1e6))
    if not off:
        return base.astimezone()
    if off == "Z":
        return base.replace(tzinfo=timezone.utc)
    digits = off.replace(":", "")
    sign = -1 if digits[0] == "-" else 1
    seconds = sign * (int(digits[1:3]) * 3600 + int(digits[3:5]) * 60)
    return base.replace(tzinfo=timezone(timedelta(seconds=seconds)))


# ---------------------------------------------------------------------------
# Wording (DoLoup, word for word)
# ---------------------------------------------------------------------------

def ordinal(day: Any) -> str:
    day = max(1, util.py_int(day or 1))
    if 10 <= day % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def time_label(value: Any) -> str:
    parts = util.py_str(value).split(":", 1)
    ok = len(parts) == 2 and all(re.match(r"^\s*[+-]?[0-9]+\s*$", p) for p in parts)
    hour, minute = (int(parts[0]), int(parts[1])) if ok else (2, 0)
    h12 = hour % 12 or 12
    return f"{h12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def join_words(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + ", and " + items[-1]


def date_label(value: str, year: bool) -> str:
    parts = str(value).split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return value
    y, m, d = (int(p) for p in parts)
    return f"{MONTHS[m - 1]} {d}, {y}" if year else f"{MONTHS[m - 1]} {d}"


def summary_text(rec: dict) -> str:
    r = rec["recurrence"] if "recurrence" in rec else rec
    kind = r.get("type") or "daily"
    when = time_label(r.get("time") or "02:00")
    if kind == "weekly":
        days = [FULL_DAY[d] for d in (r.get("daysOfWeek") or []) if d in FULL_DAY]
        if not days:
            return ""
        base = f"Runs every {join_words(days)} at {when}"
    elif kind == "monthly":
        base = f"Runs on the {ordinal(r.get('dayOfMonth') or 1)} of every month at {when}"
    else:
        interval = max(1, util.py_int(r.get("interval") or 1))
        if interval > 1:
            base = f"Runs every {interval} days at {when}"
        elif r.get("weekdaysOnly"):
            base = f"Runs every weekday at {when}"
        else:
            base = f"Runs every day at {when}"
    if not r.get("startDate"):
        return base
    base += f", from {date_label(r['startDate'], True)}"
    if r.get("endDate"):
        base += f" to {date_label(r['endDate'], True)}"
    return base + "."


# ---------------------------------------------------------------------------
# Normalising and validating
# ---------------------------------------------------------------------------

_DATE = re.compile(r"^([0-9]{4})-(1[0-2]|0[1-9]|[1-9])-(3[01]|[12][0-9]|0[1-9]|[1-9]| [1-9])$")


def parse_date(value: Any, field: str, default: date) -> str:
    raw = util.py_str(value or "").strip()
    if not raw:
        return default.isoformat()
    m = _DATE.match(raw)
    try:
        if not m:
            raise ValueError
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3).strip()))
    except ValueError:
        raise ValueError(f"{field} must be in YYYY-MM-DD format") from None
    return d.isoformat()


def _title3(x: str) -> str:
    x = x.strip()[:3]
    return x[:1].upper() + x[1:3].lower()


def normalize(payload: Any, now: Optional[datetime] = None, existing: Optional[dict] = None) -> dict:
    """Validate a schedule from the UI. Errors carry DoLoup's messages."""
    now = now or local_now()
    tz = fixed_tz(now)
    payload = payload if isinstance(payload, dict) else {}
    rec_in = payload["recurrence"] if isinstance(payload.get("recurrence"), dict) else payload
    kind = util.py_str(rec_in.get("type") or rec_in.get("scheduleType") or "daily").lower()
    if kind not in ("daily", "weekly", "monthly"):
        kind = "daily"
    tm = re.match(r"^([0-9]{1,2}):([0-9]{2})$", util.py_str(rec_in.get("time") or "02:00").strip())
    if not tm:
        raise ValueError("time must be in HH:MM format")
    hour, minute = int(tm.group(1)), int(tm.group(2))
    if hour > 23 or minute > 59:
        raise ValueError("time must be a valid 24-hour time")
    time_value = f"{hour:02d}:{minute:02d}"
    interval = max(1, util.py_int(rec_in.get("interval") or 1))
    days_in = [_title3(util.py_str(d)) for d in (rec_in.get("daysOfWeek") or [])]
    days = [d for d in WEEKDAYS if d in days_in]
    if kind == "weekly" and not days:
        raise ValueError("At least one day of week must be selected for a weekly schedule")
    today = now.date()
    start = parse_date(rec_in.get("startDate"), "startDate", today)
    raw_end = util.py_str(rec_in.get("endDate") or "").strip()
    end = parse_date(raw_end, "endDate", today) if raw_end else ""
    start_dt = dt_at(start, time_value, tz)
    old = (existing.get("recurrence") or {}) if isinstance(existing, dict) else {}
    if start != old.get("startDate") or time_value != old.get("time"):
        if start_dt <= now:
            raise ValueError("Start Date and Time must be after the current date and time")
    if end:
        end_dt = dt_at(end, time_value, tz)
        if end_dt <= now:
            raise ValueError("End Date and Time must be after the current date and time")
        if end_dt <= start_dt:
            raise ValueError("End Date must be after Start Date")

    selection = payload["selection"] if isinstance(payload.get("selection"), dict) else {}
    sel_mode = selection.get("mode") or ("programs" if payload.get("programs") else "classes")
    if not isinstance(sel_mode, str) or sel_mode not in ("programs", "classes", "stale"):
        raise ValueError("selection.mode must be programs, classes or stale")
    programs = [util.py_str(x) for x in (selection.get("programs") or payload.get("programs") or [])]
    classes = [util.py_str(x).lower() for x in (selection.get("classes") or [])]
    if sel_mode == "programs" and not programs:
        raise ValueError("Select at least one program for this schedule")
    if sel_mode == "classes" and not classes:
        raise ValueError("Select at least one class for this schedule")
    existing = existing if isinstance(existing, dict) else {}
    root = util.py_str(payload.get("studyRoot") or existing.get("studyRoot") or "")
    if not root:
        raise ValueError("studyRoot is required")
    options = payload["options"] if isinstance(payload.get("options"), dict) else {}
    recurrence = {
        "type": kind, "interval": interval,
        "weekdaysOnly": bool(rec_in.get("weekdaysOnly")) if kind == "daily" and interval == 1 else False,
        "daysOfWeek": days if kind == "weekly" else [],
        "dayOfMonth": max(1, min(28, util.py_int(rec_in.get("dayOfMonth") or 1))) if kind == "monthly" else 1,
        "time": time_value, "startDate": start, "endDate": end,
        "timezone": util.py_str(rec_in.get("timezone") or now.tzname() or ""),
    }
    missed = payload.get("missedRunPolicy")
    name = util.py_str(payload.get("name") or "").strip()
    rec = {
        "id": existing.get("id") or payload.get("id") or "s-" + util.hex_token(8),
        "name": name if name else "Scheduled run",
        "enabled": bool(payload["enabled"] if "enabled" in payload else True),
        "studyRoot": root,
        "recurrence": recurrence,
        "selection": {"mode": sel_mode, "programs": programs, "classes": classes,
                      "includeUpstream": bool(selection.get("includeUpstream")),
                      "replanAtRun": bool(selection["replanAtRun"] if "replanAtRun" in selection else True)},
        "options": {"executionMode": options.get("executionMode") or "sequential",
                    "maxWorkers": util.py_int(options.get("maxWorkers") or 2),
                    "failurePolicy": options.get("failurePolicy") or "skip-dependents",
                    "productionOnly": bool(options.get("productionOnly"))},
        "missedRunPolicy": missed if isinstance(missed, str) and missed in ("skip", "run-once") else "skip",
        "createdAt": existing.get("createdAt") or dt_iso(now),
        "user": payload.get("user") or existing.get("user") or {},
        "lastRunAt": existing["lastRunAt"] if "lastRunAt" in existing else "",
        "lastRunId": existing["lastRunId"] if "lastRunId" in existing else "",
        "history": existing["history"] if "history" in existing else [],
    }
    rec["summaryText"] = summary_text(rec)
    nxt = next_fire(rec, now)
    rec["nextRunAt"] = "" if nxt is None else dt_iso(nxt)
    return rec


# ---------------------------------------------------------------------------
# Next fire time
# ---------------------------------------------------------------------------

def _day_matches(r: dict, day: date, start: date) -> bool:
    if r.get("type") == "weekly":
        return weekday_abbr(day) in (r.get("daysOfWeek") or [])
    if r.get("type") == "monthly":
        return day.day == int(r.get("dayOfMonth"))
    if r.get("weekdaysOnly") and day.weekday() >= 5:
        return False
    interval = max(1, int(r.get("interval") or 1))
    return (day - start).days % interval == 0


def next_fire(rec: dict, after: datetime) -> Optional[datetime]:
    """The first fire time strictly after `after`, or None past the end date."""
    r = rec["recurrence"]
    start = date.fromisoformat(r["startDate"])
    tz = fixed_tz(after)
    first = max(start, after.date()).toordinal()
    if r.get("endDate"):
        last = date.fromisoformat(r["endDate"]).toordinal()
    else:
        last = min(date.max.toordinal(), first + max(366, int(r.get("interval") or 1) + 1) - 1)
    for day_number in range(first, last + 1):
        day = date.fromordinal(day_number)
        candidate = dt_at(day.isoformat(), r["time"], tz)
        if candidate > after and _day_matches(r, day, start):
            return candidate
    return None


# ---------------------------------------------------------------------------
# Storage (same files as the R edition)
# ---------------------------------------------------------------------------

def _all_files() -> List[str]:
    folder = os.path.join(store.data_dir(), "schedules")
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".json")]


def list_schedules(root: Optional[str] = None) -> List[dict]:
    files = [store.schedules_file(root)] if root else _all_files()
    out: List[dict] = []
    for path in files:
        data = store.read_json(path, {"schedules": []})
        if isinstance(data, dict):
            out.extend(data.get("schedules") or [])
    return out


def _save_root(root: str, schedules: List[dict]) -> None:
    store.write_json(store.schedules_file(root), {"schedules": schedules})


def get(schedule_id: str) -> Optional[dict]:
    for s in list_schedules():
        if s.get("id") == schedule_id:
            return s
    return None


def save(payload: dict, now: Optional[datetime] = None) -> dict:
    existing = get(payload["id"]) if isinstance(payload, dict) and payload.get("id") else None
    rec = normalize(payload, now, existing)
    rows = [s for s in list_schedules(rec["studyRoot"]) if s.get("id") != rec["id"]]
    _save_root(rec["studyRoot"], rows + [rec])
    return rec


def delete(schedule_id: str) -> bool:
    rec = get(schedule_id)
    if rec is None:
        return False
    _save_root(rec["studyRoot"], [s for s in list_schedules(rec["studyRoot"]) if s.get("id") != schedule_id])
    return True


def replace(rec: dict) -> None:
    rows = [rec if s.get("id") == rec["id"] else s for s in list_schedules(rec["studyRoot"])]
    _save_root(rec["studyRoot"], rows)


def set_enabled(schedule_id: str, enabled: bool, now: Optional[datetime] = None) -> Optional[dict]:
    rec = get(schedule_id)
    if rec is None:
        return None
    rec["enabled"] = bool(enabled)
    nxt = next_fire(rec, now or local_now()) if enabled else None
    rec["nextRunAt"] = "" if nxt is None else dt_iso(nxt)
    replace(rec)
    return rec


def log_history(rec: dict, at: datetime, result: str, run_id: str = "", detail: str = "") -> dict:
    entry: Dict[str, Any] = {"at": dt_iso(at), "result": result}
    if run_id:
        entry["runId"] = run_id
    if detail:
        entry["detail"] = detail
    rec["history"] = ([entry] + list(rec.get("history") or []))[:HISTORY_KEEP]
    return rec


# ---------------------------------------------------------------------------
# Firing
# ---------------------------------------------------------------------------

def firing_path(rec: dict, due: str) -> str:
    stamp = re.sub(r"[^0-9A-Za-z]", "", due)
    return os.path.join(store.data_dir(), "schedules",
                        f"{store.study_hash(rec['studyRoot'])}.{rec['id']}.{stamp}.firing")


def clean_firing() -> None:
    folder = os.path.join(store.data_dir(), "schedules")
    if not os.path.isdir(folder):
        return
    now = time.time()
    for name in os.listdir(folder):
        if name.endswith(".firing"):
            path = os.path.join(folder, name)
            try:
                if now - os.stat(path).st_mtime > 86400:
                    os.remove(path)
            except OSError:
                pass


def fire(ctx, rec: dict, now: datetime, start_fn: Optional[Callable] = None) -> Optional[dict]:
    """Fire one schedule. None when another process holds the firing lock."""
    due = rec.get("nextRunAt") or ""
    if due and not runfiles.exclusive_create(firing_path(rec, due), dt_iso(now)):
        return None
    if start_fn is None:
        from . import study
        start_fn = lambda r: study.scheduled_start(ctx, r)  # noqa: E731
    try:
        run_id = start_fn(rec)
        rec = log_history(rec, now, "started", run_id)
        rec["lastRunId"] = run_id
    except Exception as exc:  # noqa: BLE001 - every failure is recorded in the history
        active = getattr(exc, "active_id", "") or ""
        message = exc.message if hasattr(exc, "message") else str(exc)
        rec = log_history(rec, now, "skipped-overlap" if active else "failed", active, str(message)[:200])
    rec["lastRunAt"] = dt_iso(now)
    nxt = next_fire(rec, now)
    rec["nextRunAt"] = "" if nxt is None else dt_iso(nxt)
    return rec


def is_due(rec: dict, now: datetime) -> bool:
    due = rec.get("nextRunAt") or ""
    return bool(rec.get("enabled")) and bool(due) and dt_parse(due) <= now


def startup(ctx, start_fn: Optional[Callable] = None) -> List[dict]:
    """Record missed firings; run once when the schedule asks for it."""
    now = ctx.clock()
    changed = []
    for rec in list_schedules():
        if not is_due(rec, now):
            continue
        rec = log_history(rec, now, "missed", detail=f"was due {rec['nextRunAt']}")
        if rec.get("missedRunPolicy") == "run-once":
            fired = fire(ctx, rec, now, start_fn)
            if fired is None:
                continue
            rec = fired
        else:
            nxt = next_fire(rec, now)
            rec["nextRunAt"] = "" if nxt is None else dt_iso(nxt)
        replace(rec)
        changed.append(rec)
    return changed


def tick(ctx, start_fn: Optional[Callable] = None) -> List[dict]:
    now = ctx.clock()
    fired = []
    for rec in list_schedules():
        if not is_due(rec, now):
            continue
        updated = fire(ctx, rec, now, start_fn)
        if updated is None:
            continue
        replace(updated)
        fired.append(updated)
    clean_firing()
    return fired


def seconds_to_next(ctx) -> float:
    now = ctx.clock()
    dues = [dt_parse(s["nextRunAt"]).timestamp() for s in list_schedules() if s.get("enabled") and s.get("nextRunAt")]
    if not dues:
        return MAX_SLEEP
    return max(0.0, min(MAX_SLEEP, min(dues) - now.timestamp()))


class Scheduler:
    """The in-app loop (R: later::later): a thread that sleeps until the next due time."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self.thread is not None:
            return
        from . import study
        for rec in list_schedules():
            study.allow_root(self.ctx, rec["studyRoot"])
        self.thread = threading.Thread(target=self._run, name="batchstudio-scheduler", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            with self.ctx.lock:
                startup(self.ctx)
        except Exception as exc:  # noqa: BLE001
            config.log(f"[scheduler] {exc}")
        while not self.stopped.is_set():
            try:
                wait = seconds_to_next(self.ctx)
            except Exception:  # noqa: BLE001
                wait = MAX_SLEEP
            self.wake.wait(wait if wait > 0 else 0.5)
            self.wake.clear()
            if self.stopped.is_set():
                break
            try:
                with self.ctx.lock:
                    tick(self.ctx)
            except Exception as exc:  # noqa: BLE001
                config.log(f"[scheduler] {exc}")

    def poke(self) -> None:
        self.wake.set()

    def stop(self) -> None:
        self.stopped.set()
        self.wake.set()


def poke(ctx) -> None:
    if ctx.scheduler is not None:
        ctx.scheduler.poke()


# ---------------------------------------------------------------------------
# Selection and OS commands
# ---------------------------------------------------------------------------

def resolve_selection(rec: dict, programs: List[dict], plan_fn: Callable) -> List[str]:
    """Program names to run for a schedule, replanned at run time when asked."""
    from . import sasdeps
    plan = plan_fn(programs)
    sel = rec["selection"]
    if sel.get("mode") == "programs":
        wanted = list(sel.get("programs") or [])
        if sel.get("replanAtRun"):
            names = [n for n in plan["order"] if n in wanted]
        else:
            names = [n for n in wanted if n in plan["classes"]]
    elif sel.get("mode") == "classes":
        classes = sel.get("classes") or []
        names = [n for n in plan["order"] if plan["classes"][n] in classes]
    else:
        names = sasdeps.stale_programs(plan, programs)
    if sel.get("includeUpstream"):
        wanted_set = set()
        for n in names:
            wanted_set.update(sasdeps.upstream(plan, n))
        names = [n for n in plan["order"] if n in wanted_set]
    return names


def os_command(rec: dict, target_os: str, run_cmd: Optional[dict], cfg: Optional[dict] = None) -> dict:
    """OS scheduler export (shown to the user, never installed)."""
    r = rec["recurrence"]
    hm = r["time"].split(":")
    if target_os == "connect":
        app = cfg["app_dir"] if cfg else os.getcwd()
        command = (f"import os, sys\n"
                   f"os.environ[\"BATCH_STUDIO_DATA_DIR\"] = {json.dumps(store.data_dir())}\n"
                   f"sys.path.insert(0, {json.dumps(app)})\n"
                   f"import bs_cli\n"
                   f"status = bs_cli.main([\"run\", \"--schedule\", {json.dumps(rec['id'])}])")
        notes = ("Publish a Jupyter notebook or Quarto document whose single Python cell is this snippet, "
                 f"then schedule it in Posit Connect for {summary_text(rec)}"
                 " The rendered page is the run summary. Set BATCH_STUDIO_SCHEDULER=FALSE on the app "
                 "so the schedule does not also fire in-app.")
        return {"command": command, "notes": notes, "os": target_os}
    extra = run_cmd.get("extra") or []
    if target_os == "windows":
        run = (f'"{run_cmd["exe"]}" "{run_cmd["script"]}"' + (" " + " ".join(extra) if extra else "") +
               f" run --schedule {rec['id']}")
        if r["type"] == "weekly":
            freq = "/SC WEEKLY /D " + ",".join(d.upper() for d in r["daysOfWeek"])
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
            dow = "*"
            dom = str(r["dayOfMonth"])
        else:
            dow = "1-5" if r.get("weekdaysOnly") else "*"
            dom = "*" if int(r["interval"]) == 1 else f"*/{r['interval']}"
        q = util.shlex_quote
        run = (f"{q(run_cmd['exe'])} {q(run_cmd['script'])}" + (" " + " ".join(q(x) for x in extra) if extra else "") +
               f" run --schedule {rec['id']}")
        command = f"{int(hm[1])} {int(hm[0])} {dom} * {dow} {run}"
        notes = "Add this line with `crontab -e`."
        if r.get("endDate"):
            notes += f" cron has no end date: remove the line after {r['endDate']}."
        notes += f" Every-{r['interval']}-days uses day-of-month steps in cron."
    return {"command": command, "notes": notes, "os": target_os}
