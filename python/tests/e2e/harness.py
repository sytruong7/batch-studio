# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
End-to-end harness for Batch Studio: builds the test studies,
starts and stops app servers, and gives each test a small toolkit around a
Playwright page (API calls, toasts, menus, run waiting, downloads).

Used by run_e2e.py. Standard library plus Playwright for Python.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent.parent                      # python/
FIXTURES = APP / "tests" / "fixtures"
sys.path.insert(0, str(FIXTURES))
import sample_study  # noqa: E402

FAKE_SAS = f'"{sys.executable}" "{FIXTURES / "fake_sas.py"}"'

SHINY_API_RECORDER = """
(() => {
    const replies = window.__bsApi = [];
    const pending = new Map();
    document.addEventListener('DOMContentLoaded', () => {
        const events = window.jQuery(document);
        events.on('shiny:inputchanged', event => {
            if (event.name === 'bs_api') pending.set(event.value.id, event.value);
        });
        events.on('shiny:message', event => {
            const custom = event.message.custom;
            if (!custom) return;
            const reply = custom['bs-api-reply'];
            if (reply && pending.has(reply.id)) {
                const {method, path} = pending.get(reply.id);
                pending.delete(reply.id);
                replies.push({...reply, method, path});
            }
            if (custom['bs-exited']) window.__bsExited = custom['bs-exited'];
        });
    }, {once: true});
})();
"""


class Failure(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
# Test data
# ---------------------------------------------------------------------------

def build_workspace(base: Path) -> dict:
    """Studies used by the tests. Returns their paths."""
    studies = base / "studies"
    xyz = sample_study.build(studies / "xyz101")
    adtte = xyz / "pgm" / "adam" / "adtte.sas"
    adtte.write_text("/* fake: error=1 */\n" + adtte.read_text(), encoding="utf-8")

    abc = studies / "abc202"
    (abc / "pgm").mkdir(parents=True)
    (abc / "pgm" / "dm.sas").write_text("data sdtm.dm; set raw.demog; run;\n", encoding="utf-8")
    (abc / "pgm" / "adsl.sas").write_text("data adam.adsl; set sdtm.dm; run;\n", encoding="utf-8")

    py = studies / "pystudy"
    py.mkdir(parents=True)
    (py / "make_data.py").write_text(
        "import csv\n"
        "with open('subjects.csv', 'w', newline='') as f:\n"
        "    w = csv.writer(f)\n"
        "    w.writerow(['usubjid', 'age'])\n"
        "    w.writerow(['01-001', 54])\n"
        "print('wrote subjects.csv')\n", encoding="utf-8")
    (py / "summarise.py").write_text(
        "import csv\n"
        "rows = list(csv.DictReader(open('subjects.csv')))\n"
        "print('subjects:', len(rows))\n"
        "raise ValueError('summary failed on purpose')\n", encoding="utf-8")

    r = studies / "rstudy"
    r.mkdir(parents=True)
    (r / "make_data.R").write_text(
        "d <- data.frame(usubjid = c('01-001', '01-002'), age = c(54, 61))\n"
        "write.csv(d, 'subjects.csv', row.names = FALSE)\n"
        "cat('wrote subjects.csv\\n')\n", encoding="utf-8")
    (r / "summarise.R").write_text(
        "d <- read.csv('subjects.csv')\n"
        "cat('subjects:', nrow(d), '\\n')\n"
        "stop('summary failed on purpose')\n", encoding="utf-8")
    return {"studies": studies, "xyz": xyz, "abc": abc, "py": py, "r": r}


def set_fake_header(path: Path, header: str) -> None:
    """Replace (or add) the /* fake: ... */ first line of a SAS program."""
    lines = path.read_text(encoding="utf-8").splitlines(True)
    if lines and lines[0].startswith("/* fake:"):
        lines = lines[1:]
    if header:
        lines.insert(0, f"/* fake: {header} */\n")
    path.write_text("".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# Servers
# ---------------------------------------------------------------------------

def find_rscript(env=None, *, windows=None, which=shutil.which):
    env = os.environ if env is None else env
    windows = os.name == "nt" if windows is None else windows
    configured = env.get("BATCH_STUDIO_RSCRIPT", "").strip().strip('"')
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return str(path.resolve())
        resolved = which(configured, path=env.get("PATH"))
        if resolved:
            return resolved
    on_path = which("Rscript", path=env.get("PATH"))
    if on_path or not windows:
        return on_path

    folders = [Path(env.get("ProgramFiles") or r"C:\Program Files") / "R"]
    if env.get("LOCALAPPDATA"):
        folders.insert(0, Path(env["LOCALAPPDATA"]) / "Programs" / "R")
    installs = []
    for folder in folders:
        for path in folder.glob("R-*/bin/Rscript.exe"):
            version = path.parents[1].name[2:].split(".")
            if path.is_file() and all(part.isdecimal() for part in version):
                installs.append((tuple(int(part) for part in version), path))
    newest = max(installs, key=lambda entry: entry[0], default=None)
    return str(newest[1]) if newest else None


def start_server_process(command, **kwargs):
    if os.name == "nt":
        return subprocess.Popen(command, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **kwargs)
    return subprocess.Popen(command, start_new_session=True, **kwargs)


def stop_server_process(process, *, windows=None):
    if process.poll() is not None:
        return
    windows = os.name == "nt" if windows is None else windows
    if windows:
        try:
            result = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10)
            if result.returncode and process.poll() is None:
                process.kill()
        except (OSError, subprocess.TimeoutExpired):
            if process.poll() is None:
                process.kill()
        process.wait(timeout=10)
        return
    try:
        os.killpg(process.pid, signal.SIGINT)
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=10)


def launch_browser(chromium, *, headless):
    try:
        return chromium.launch(headless=headless)
    except Exception:
        for channel in ("msedge", "chrome"):
            try:
                return chromium.launch(headless=headless, channel=channel)
            except Exception:
                continue
        raise


class Server:
    def __init__(self, name: str, data_dir: Path, log_dir: Path, env=None, args=None, coverage_rc=None,
                 edition="python", r_app=APP.parent / "r", sample=False):
        self.name = name
        self.sample = sample
        self.edition = edition
        self.r_app = r_app
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}/"
        self.data_dir = data_dir
        self.log_path = log_dir / f"server-{name}.log"
        self.extra_env = dict(env or {})
        self.args = list(args or [])
        self.coverage_rc = coverage_rc
        self.proc = None
        # Run a copy, so tests never write to the repository. Without sample/ the app starts with no study open.
        self.app = data_dir.parent / f"app-{name}"
        self.app_source = r_app if edition == "r" else APP

    def start(self, timeout=None):
        if not self.app.exists():
            skip = ("tests", "docs", "__pycache__", ".DS_Store") + (() if self.sample else ("sample",))
            shutil.copytree(self.app_source, self.app, ignore=shutil.ignore_patterns(*skip))
        env = os.environ.copy()
        for key in ("BATCH_STUDIO_SAS_CMD", "BATCH_STUDIO_SERVER_ROOTS", "BATCH_STUDIO_USERS",
                    "BATCH_STUDIO_ADMINS", "BATCH_STUDIO_USER_HEADER", "RSTUDIO_PRODUCT"):
            env.pop(key, None)
        env.update({"BATCH_STUDIO_DATA_DIR": str(self.data_dir),
                    "BATCH_STUDIO_LOG_FILE": str(self.data_dir / "app.log")})
        env.update(self.extra_env)
        if self.edition == "r":
            app, default_timeout = self.app, 60
            env["BATCH_STUDIO_ENGINE"] = "r"
            rscript = find_rscript(env)
            if not rscript:
                raise RuntimeError("Rscript was not found. Set BATCH_STUDIO_RSCRIPT to its path.")
            cmd = [rscript, str(app / "run_batch_studio.R")]
        else:
            app, default_timeout = self.app, 30
            if self.coverage_rc:
                # The .pth hook starts coverage in this process and its workers.
                env["COVERAGE_PROCESS_START"] = str(self.coverage_rc)
            cmd = [sys.executable, str(app / "run_batch_studio.py")]
        cmd += ["--no-open", "--host", "127.0.0.1",
                "--port", str(self.port), "--data-dir", str(self.data_dir)] + self.args
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "w", encoding="utf-8")
        self.proc = start_server_process(cmd, cwd=str(app), env=env, stdout=self._log, stderr=subprocess.STDOUT)
        timeout = default_timeout if timeout is None else timeout
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"server {self.name} exited early; see {self.log_path}")
            try:
                with urllib.request.urlopen(self.url, timeout=2) as r:
                    if r.status == 200:
                        return self
            except Exception:  # noqa: BLE001
                time.sleep(0.2)
        raise RuntimeError(f"server {self.name} did not answer within {timeout}s")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        try:
            if self.proc is not None:
                stop_server_process(self.proc)
        finally:
            if getattr(self, "_log", None):
                self._log.close()

    def log_tail(self, n=15) -> str:
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        return "\n".join(lines[-n:])


# ---------------------------------------------------------------------------
# What every test gets
# ---------------------------------------------------------------------------

class BrowserResponse:
    """The parts of a Playwright APIResponse used by the tests."""

    def __init__(self, status, text, headers):
        self.status = status
        self._text = text
        self.headers = headers

    def text(self):
        return self._text

    def json(self):
        return json.loads(self._text)


class E2E:
    def __init__(self, page, server: Server, paths: dict, out: Path):
        self.page = page
        self.server = server
        self.edition = server.edition
        self.paths = paths
        self.out = out
        self.page_errors = []
        self.notes = []          # extra facts a test wants in the report
        if self.edition == "r":
            page.add_init_script(SHINY_API_RECORDER)

    # -- navigation ---------------------------------------------------------
    @property
    def url(self):
        return self.server.url

    def goto(self, query=""):
        return self.page.goto(self.url + query)

    def state(self, expr: str):
        return self.page.evaluate(f"() => {{ const S = window.BatchStudio.state; return ({expr}); }}")

    # -- API ----------------------------------------------------------------
    def request(self, method: str, path: str, body=None):
        path = path.lstrip("/")
        url = self.url + path
        kwargs = {"method": method}
        if body is not None:
            kwargs["data"] = json.dumps(body)
            kwargs["headers"] = {"Content-Type": "application/json"}
        if self.edition == "r" and path.startswith("api/"):
            result = self.page.evaluate("""async ({url, method, data, headers}) => {
                const response = await fetch(url, {method, body: data, headers});
                return {status: response.status, text: await response.text(),
                        headers: Object.fromEntries(response.headers)};
            }""", {"url": url, **kwargs})
            return BrowserResponse(**result)
        return self.page.request.fetch(url, **kwargs)

    def api(self, method: str, path: str, body=None, expect=None):
        resp = self.request(method, path, body)
        text = resp.text()
        try:
            data = json.loads(text)
        except ValueError:
            data = text
        if expect is not None:
            check(resp.status == expect, f"{method} {path}: expected HTTP {expect}, got {resp.status}: {text[:200]}")
        return resp.status, data

    def expect_api(self, method: str, fragment: str, status=None, timeout=60000):
        """Context manager: waits for the API response the next UI action triggers."""
        page = self.page

        def match(r):
            return r.request.method == method and fragment in r.url

        class _Wait:
            def __enter__(inner):
                if self.edition == "r":
                    inner.offset = page.evaluate("window.__bsApi.length")
                else:
                    inner.cm = page.expect_response(match, timeout=timeout)
                    inner.info = inner.cm.__enter__()
                return inner

            def __exit__(inner, *exc):
                if self.edition == "python":
                    inner.cm.__exit__(*exc)
                if exc[0] is not None:
                    return False
                if self.edition == "r":
                    entry = page.wait_for_function("""({offset, method, fragment}) =>
                        window.__bsApi.slice(offset).find(reply =>
                            reply.method === method && reply.path.includes(fragment))
                    """, arg={"offset": inner.offset, "method": method, "fragment": fragment}, timeout=timeout)
                    inner.reply = entry.json_value()
                    entry.dispose()
                    inner.status = inner.reply["status"]
                else:
                    inner.response = inner.info.value
                    inner.status = inner.response.status
                if status is not None:
                    check(inner.status == status,
                          f"{method} {fragment}: expected HTTP {status}, got {inner.status}")
                return False

            def json(inner):
                if self.edition == "r":
                    return page.evaluate("async reply => (await window.BSBridge.toResponse(reply)).json()", inner.reply)
                return inner.response.json()
        return _Wait()

    # -- UI helpers ---------------------------------------------------------
    def menu(self, action: str):
        self.page.click("#btnMainMenu")
        self.page.click(f'#mainMenu [data-action="{action}"]')

    def wait_toast(self, text: str, timeout=30000):
        self.page.wait_for_function(
            "t => (document.getElementById('toast').textContent || '').indexOf(t) >= 0", arg=text, timeout=timeout)
        return self.page.inner_text("#toast")

    def clear_toast(self):
        self.page.evaluate("document.getElementById('toast').textContent = ''")

    def refresh(self):
        """Refresh the open study and wait for this refresh's toast (not an older one)."""
        self.clear_toast()
        self.page.click("#btnRefreshStudy")
        return self.wait_toast("Refreshed")

    def wait_settings_saved(self, timeout=30000):
        """'Settings saved' is replaced within milliseconds by 'Refreshed: …' when a study is open."""
        self.page.wait_for_function(
            "() => /Settings saved|Refreshed:/.test(document.getElementById('toast').textContent || '')", timeout=timeout)
        return self.page.inner_text("#toast")

    def close_dialogs(self):
        try:
            self.page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        except Exception:  # noqa: BLE001
            pass

    def tab(self, name: str):
        self.page.click(f'#tabs [data-tab="{name}"]')
        self.page.wait_for_function("n => window.BatchStudio.state.tab === n", arg=name)

    def focus_row(self, name: str):
        self.tab("order")
        self.page.click(f'#runTable tr.bs-row[data-name="{name}"] td.c-order')
        self.page.wait_for_function("n => window.BatchStudio.state.focus === n", arg=name)

    def table_order(self):
        return self.page.eval_on_selector_all("#runTable tr.bs-row", "rs => rs.map(r => r.dataset.name)")

    def selection_count(self):
        return self.page.inner_text("#selectionCount")

    def select_all(self):
        self.tab("order")
        self.page.click('.bs-select-links [data-select="all"]')

    def dependency_order(self):
        self.page.click("#btnOrderMode")
        self.page.click('#orderMenu [data-order="dependency"]')
        self.page.wait_for_function("() => window.BatchStudio.state.mode === 'dependency'")

    def wait_study_dialog(self):
        """Wait until the dialog is open and has loaded its first folder: that reply also fills in the path."""
        self.page.wait_for_selector("#studyDialog[open]")
        self.page.wait_for_function("() => !Object.keys(window.BatchStudio.state.dirPending).length")

    def open_study(self, path: Path, name: str = ""):
        """Open a study the way a person does: the Open study dialog."""
        self.close_dialogs()
        if self.page.is_visible("#btnOpenStudyEmpty"):
            self.page.click("#btnOpenStudyEmpty")
        else:
            self.page.click("#navLabel")
        self.wait_study_dialog()
        self.page.fill("#studyPath", str(path))
        if name:
            self.page.fill("#studyBatchName", name)
        # Enter submits the form. (Clicking "Open study" right after typing can
        # miss: see FIX-T04b. T04 and T04c test the click itself.)
        with self.expect_api("POST", "/api/scan", status=200) as w:
            self.page.press("#studyPath", "Enter")
        self.page.wait_for_function(
            "r => window.BatchStudio.state.root === r && !!window.BatchStudio.state.plan && "
            "document.querySelectorAll('#runTable tr.bs-row').length > 0", arg=str(path), timeout=60000)
        self.page.wait_for_timeout(300)
        return w.json()

    def ensure_study(self, path: Path):
        if self.state("S.root") != str(path):
            self.open_study(path)

    # -- runs -----------------------------------------------------------------
    def runs(self, root: Path, limit=50):
        _, data = self.api("GET", f"api/runs?root={_q(str(root))}&limit={limit}&user=", expect=200)
        return data

    def latest_run(self, root: Path):
        runs = self.runs(root, 5)["runs"]
        return runs[0] if runs else None

    def wait_run(self, run_id: str, timeout=180):
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, rec = self.api("GET", f"api/runs/{run_id}")
            if isinstance(rec, dict) and rec.get("status") not in ("queued", "running"):
                return rec
            time.sleep(0.5)
        raise Failure(f"run {run_id} did not finish within {timeout}s")

    def start_run_ui(self, button="#btnRun"):
        """Click a Run button; returns the finished run record."""
        self.clear_toast()
        with self.expect_api("POST", "/api/runs", status=201) as w:
            self.page.click(button)
        run_id = w.json()["runId"]
        rec = self.wait_run(run_id)
        self.wait_toast("Run finished", timeout=60000)
        self.page.wait_for_timeout(2300)      # the "done" pulse on the Run button lasts 2 s
        return rec

    def download(self, action):
        with self.page.expect_download(timeout=30000) as d:
            action()
        dl = d.value
        target = self.out / "downloads" / dl.suggested_filename
        target.parent.mkdir(parents=True, exist_ok=True)
        dl.save_as(str(target))
        return target

    def shot(self, name):
        path = self.out / "shots" / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.page.screenshot(path=str(path))
        except Exception:  # noqa: BLE001
            return None
        return path


def _q(value: str) -> str:
    import urllib.parse
    return urllib.parse.quote(value, safe="")


def program_statuses(record) -> dict:
    return {p["name"]: p["status"] for p in record.get("programs", [])}


def new_temp_base() -> Path:
    base = Path(tempfile.mkdtemp(prefix="bs-e2e-"))
    return base


def cleanup(base: Path):
    shutil.rmtree(base, ignore_errors=True)
