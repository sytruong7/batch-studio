#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio screen walkthrough: opens the repo's sample/ study in a real
browser and walks every screen, tab, menu, dialog and control, in either edition.

    python3 tests/e2e/walk_screens.py                      Python edition
    python3 tests/e2e/walk_screens.py --edition r          R Shiny edition (../r)
    python3 tests/e2e/walk_screens.py --edition both       one after the other
    python3 tests/e2e/walk_screens.py --headed --quiet     show the browser, no completion sound

Every step also runs the same audit: page errors, console errors, failed API
calls, controls with no accessible name, duplicate ids, sideways scrolling,
clipped button labels and any leftover "BatchIQ". Writes
tests/e2e/results/WALKTHROUGH-<edition>.md, a .json file and one screenshot per
step under results/walk-<edition>/. Exit code 1 when a step has an issue.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import APP, E2E, Server, cleanup, new_temp_base  # noqa: E402

SAMPLE = APP / "sample"
PROGRAMS = ["adae", "adsl", "ae", "dm", "lb", "t_ae"]

AUDIT_JS = r"""() => {
  const out = {unnamed: [], aria: [], dupIds: [], overflowX: 0, clipped: [], oldName: [], brokenImg: []};
  const vis = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !el.closest('[hidden]');
  };
  const byIds = ids => (ids || '').split(/\s+/).map(id => { const t = document.getElementById(id); return t ? t.textContent : ''; }).join(' ').trim();
  const name = el => ((el.getAttribute('aria-label') || '').trim()
    || byIds(el.getAttribute('aria-labelledby'))
    || (el.labels ? Array.from(el.labels).map(l => l.textContent).join(' ').trim() : '')
    || (el.getAttribute('title') || '').trim()
    || (/^(BUTTON|A|SUMMARY)$/.test(el.tagName) || /^(button|menuitem|menuitemradio|tab|option)$/.test(el.getAttribute('role') || '') ? el.textContent.trim() : '')
    || (el.getAttribute('placeholder') || '').trim());
  const sel = 'button, a[href], input:not([type=hidden]), select, textarea, [role=button], [role=menuitem], [role=menuitemradio], [role=tab]';
  document.querySelectorAll(sel).forEach(el => {
    if (!vis(el)) return;
    if (!name(el)) out.unnamed.push(el.outerHTML.slice(0, 140));
    if (el.tagName === 'BUTTON' && el.scrollWidth > el.clientWidth + 2 && getComputedStyle(el).overflow !== 'visible')
      out.clipped.push((el.id ? '#' + el.id + ' ' : '') + el.textContent.trim().slice(0, 40));
  });
  document.querySelectorAll('dialog').forEach(d => { if (!name(d)) out.unnamed.push('dialog#' + d.id + ' has no accessible name'); });
  const kids = {tablist: 'tab', radiogroup: 'radio', menu: 'menuitem'};
  document.querySelectorAll('[role=tablist], [role=radiogroup], [role=menu]').forEach(g => {
    const want = kids[g.getAttribute('role')];
    g.querySelectorAll(':scope > button').forEach(b => {
      if (!(b.getAttribute('role') || '').startsWith(want)) out.aria.push(`#${g.id || g.className} > button "${b.textContent.trim().slice(0, 25)}" needs role=${want}`);
    });
  });
  const ids = {};
  document.querySelectorAll('[id]').forEach(el => { ids[el.id] = (ids[el.id] || 0) + 1; });
  out.dupIds = Object.keys(ids).filter(k => ids[k] > 1);
  out.overflowX = document.documentElement.scrollWidth - window.innerWidth;
  document.querySelectorAll('.logo-app, .logo-sub, #workTitle, .about-title').forEach(el => {
    if (vis(el) && el.scrollWidth > el.clientWidth + 2) out.clipped.push(el.className || el.id);
  });
  if (/BatchIQ/.test(document.body.innerText)) out.oldName.push('visible text');
  if (/BatchIQ/.test(document.title)) out.oldName.push('page title');
  document.querySelectorAll('img').forEach(i => { if (vis(i) && i.complete && i.naturalWidth === 0) out.brokenImg.push(i.src); });
  return out;
}"""


class Walk:
    total = 0          # number of steps in walk(); set in run_edition()

    def __init__(self, e: E2E, edition: str, out: Path, sample: Path, studies: Path):
        self.e, self.page, self.edition, self.out = e, e.page, edition, out
        self.sample, self.studies = sample, studies
        self.steps, self.console, self.failed_api, self.seen = [], [], [], set()
        self.page.on("console", lambda m: self.console.append(f"{m.text} {(m.location or {}).get('url', '')}".strip())
                     if m.type == "error" else None)
        self.page.on("response", self._response)
        self.shots = out / f"walk-{edition}"
        shutil.rmtree(self.shots, ignore_errors=True)
        self.shots.mkdir(parents=True)

    def _response(self, r):
        if "/api/" in r.url and r.status >= 500:
            self.failed_api.append(f"{r.request.method} {r.url.split('/api/', 1)[1]} -> {r.status}")

    only = None        # --only S20,S21: run just these steps (S01 and S06 always run, to open the study)

    # -- one step -------------------------------------------------------------
    def step(self, sid, title, fn):
        if self.only and sid not in self.only and sid not in ("S01", "S06"):
            return
        issues, notes = [], []
        n_err, n_con, n_api = len(self.e.page_errors), len(self.console), len(self.failed_api)
        r_api = self._r_api_count()
        t0 = time.time()
        try:
            fn(issues, notes)
        except Exception as exc:  # noqa: BLE001 - a step must not stop the walk
            issues.append(f"step error: {type(exc).__name__}: {str(exc).splitlines()[0][:220]}")
            notes.append(traceback.format_exc().splitlines()[-1][:200])
        self.page.wait_for_timeout(150)
        # Whole-page audit findings are reported once, at the first step that shows them.
        for found in self.audit():
            if found not in self.seen:
                self.seen.add(found)
                issues.append(found)
        issues += [f"page error: {x[:200]}" for x in self.e.page_errors[n_err:]]
        issues += [f"console error: {x[:200]}" for x in self.console[n_con:] if not _ignorable(x)]
        issues += [f"API failed: {x}" for x in self.failed_api[n_api:]]
        issues += [f"API failed: {x}" for x in self._r_api_failures(r_api)]
        shot = self.shots / f"{sid}.png"
        try:
            self.page.screenshot(path=str(shot))
        except Exception:  # noqa: BLE001
            shot = None
        self.close()
        status = "PASS" if not issues else "ISSUE"
        self.steps.append({"id": sid, "title": title, "status": status, "issues": issues, "notes": notes,
                           "seconds": round(time.time() - t0, 1), "shot": shot.name if shot else ""})
        done, total = len(self.steps), max(self.total, len(self.steps))
        clean = sum(x["status"] == "PASS" for x in self.steps)
        print(f"[{done:2}/{total} {100 * done // total:3}% done, {clean} clean] {status:5}  {sid}  {title}"
              + (f"  -> {issues[0][:150]}" if issues else ""), flush=True)

    def audit(self):
        found = []
        try:
            a = self.page.evaluate(AUDIT_JS)
        except Exception as exc:  # noqa: BLE001
            return [f"audit failed: {exc}"]
        if a["unnamed"]:
            found.append(f"{len(a['unnamed'])} control(s) without an accessible name: {a['unnamed'][0]}")
        if a["aria"]:
            found.append(f"{len(a['aria'])} ARIA role problem(s): {a['aria'][0]}")
        if a["dupIds"]:
            found.append(f"duplicate ids: {', '.join(a['dupIds'][:6])}")
        if a["overflowX"] > 1:
            found.append(f"page scrolls sideways by {a['overflowX']} px")
        if a["clipped"]:
            found.append(f"clipped text: {', '.join(a['clipped'][:5])}")
        if a["oldName"]:
            found.append(f"old name BatchIQ in {', '.join(a['oldName'])}")
        if a["brokenImg"]:
            found.append(f"broken image: {a['brokenImg'][0]}")
        return found

    def _r_api_count(self):
        if self.edition != "r":
            return 0
        try:
            return self.page.evaluate("(window.__bsApi || []).length")
        except Exception:  # noqa: BLE001
            return 0

    def _r_api_failures(self, start):
        if self.edition != "r":
            return []
        try:
            return self.page.evaluate("n => (window.__bsApi || []).slice(n).filter(r => r.status >= 500)"
                                      ".map(r => r.method + ' ' + r.path + ' -> ' + r.status)", start)
        except Exception:  # noqa: BLE001
            return []

    def close(self):
        try:
            self.page.keyboard.press("Escape")
            self.page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close());"
                               "document.querySelectorAll('.menu:not([hidden])').forEach(m => m.hidden = true)")
        except Exception:  # noqa: BLE001
            pass

    # -- helpers -------------------------------------------------------------
    def visible(self, selector):
        return self.page.locator(selector).first.is_visible()

    def expect(self, issues, ok, message):
        if not ok:
            issues.append(message)

    def rows(self):
        return self.page.eval_on_selector_all("#runTable tr.bs-row", "rs => rs.map(r => r.dataset.name)")

    def open_menu(self):
        self.page.click("#btnMainMenu")
        self.page.wait_for_selector("#mainMenu:not([hidden])")

    def save_settings(self):
        self.e.clear_toast()
        self.page.click('#settingsForm button[type="submit"]')
        self.e.wait_settings_saved()

    def set_language(self, button, ext):
        self.e.menu("settings")
        self.page.wait_for_selector("#settingsDialog[open]")
        self.page.click(button)
        self.save_settings()
        if ext:
            self.page.wait_for_function(
                "ext => { const r = document.querySelectorAll('#runTable tr.bs-row');"
                " return r.length > 0 && Array.from(r).every(x => x.dataset.name.endsWith('.' + ext)); }",
                arg=ext, timeout=60000)

    def run_all(self, issues, notes, label):
        self.e.select_all()
        rec = self.e.start_run_ui()
        st = {p["name"]: p["status"] for p in rec.get("programs", [])}
        notes.append(f"{label} run: {st}")
        bad = {k: v for k, v in st.items() if v != "Ran"}
        self.expect(issues, rec.get("status") == "finished", f"{label} run status {rec.get('status')}")
        self.expect(issues, not bad, f"{label} programs not Ran: {bad}")
        for p in rec.get("programs", []):
            if p["status"] == "Error":      # say why in the job log
                tail = " / ".join((p.get("console") or "").strip().splitlines()[-4:])
                print(f"      {p['name']} log ends: {tail[-600:]}", flush=True)
        return rec


def _ignorable(text):
    # Chrome reports the blocked request that the Python bridge already shows as a banner.
    # The web fonts are optional: without a connection the page uses system fonts.
    return "favicon" in text or "fonts.googleapis.com" in text or "fonts.gstatic.com" in text


def copy_sample(dest: Path) -> Path:
    shutil.copytree(SAMPLE, dest, ignore=shutil.ignore_patterns("*.sas"))  # S28 needs a study with no SAS programs.
    for p in [dest, *dest.rglob("*")]:
        p.chmod(p.stat().st_mode | stat.S_IWUSR | (stat.S_IXUSR if p.is_dir() else 0))
    return dest


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------

def walk(w: Walk):
    e, page, sample = w.e, w.page, w.sample
    r_names = [f"{p}.r" for p in PROGRAMS]
    py_names = [f"{p}.py" for p in PROGRAMS]

    def s01(issues, notes):
        e.goto()
        page.wait_for_selector("#emptyState", state="visible")
        w.expect(issues, page.title() == "Batch Studio", f"page title {page.title()!r}")
        w.expect(issues, page.inner_text(".logo-app").strip() == "Batch Studio", "top-bar name")
        sub = page.locator(".logo-sub")
        if sub.count():
            w.expect(issues, sub.first.inner_text().strip() == "Batch Execution for SAS, R and Python",
                     f"subtitle {sub.first.inner_text()!r}")
        w.expect(issues, w.visible("#btnOpenStudyEmpty"), "no Open study button on the empty screen")
    w.step("S01", "Start screen with no study", s01)

    def s02(issues, notes):
        page.click("#btnAbout")
        page.wait_for_selector("#aboutDialog[open]")
        w.expect(issues, page.inner_text(".about-title").strip() == "Batch Studio", "About title")
        w.expect(issues, page.inner_text(".about-subtitle").strip() == "Batch Execution for SAS, R and Python",
                 f"About subtitle {page.inner_text('.about-subtitle')!r}")
        notes.append(page.inner_text("#aboutDialog").replace("\n", " | ")[:200])
    w.step("S02", "About dialog", s02)

    def s03(issues, notes):
        page.click("#btnAbout")
        page.wait_for_selector("#aboutDialog[open]")
        page.click("#btnReleaseNotes")
        page.wait_for_selector("#releaseNotesDialog[open]")
        text = page.inner_text("#releaseNotesDialog")
        w.expect(issues, "Batch Studio release notes" in text or "Beta 0.3" in text, "release notes empty")
    w.step("S03", "Release notes dialog", s03)

    def s04(issues, notes):
        w.open_menu()
        items = page.eval_on_selector_all("#mainMenu [data-action]", "xs => xs.map(x => x.dataset.action + (x.disabled ? '(off)' : ''))")
        notes.append(f"menu: {items}")
        w.close()
        w.expect(issues, any(i.startswith("exit") for i in items), "no Exit item in the main menu")
        for needs_study in ("save-script", "open-script", "export-deps-pdf", "copy-plan", "domain-order"):
            w.open_menu()
            shown = page.locator(f'#mainMenu [data-action="{needs_study}"]').is_visible()
            w.close()
            if not shown:
                notes.append(f"{needs_study} hidden")
                continue
            e.clear_toast()
            e.menu(needs_study)
            page.wait_for_timeout(600)
            toast = page.inner_text("#toast").strip()
            w.expect(issues, "Open a study first" in toast, f"{needs_study} with no study open: toast {toast!r}")
            w.close()
    w.step("S04", "Main menu with no study: every study action asks for a study", s04)

    def s05(issues, notes):
        e.menu("settings")
        page.wait_for_selector("#settingsDialog[open]")
        for btn, panel in (("#settingsLangSas", "#settingsPanelSas"), ("#settingsLangR", "#settingsPanelR"),
                           ("#settingsLangPython", "#settingsPanelPython")):
            page.click(btn)
            w.expect(issues, w.visible(panel), f"{panel} not shown after {btn}")
        notes.append("R: " + page.inner_text("#setRInfo")[:120] if page.locator("#setRInfo").count() else "no R info")
        page.click("#settingsLangSas")
    w.step("S05", "Settings dialog: SAS, R and Python tabs (no study)", s05)

    def s06(issues, notes):
        page.click("#btnOpenStudyEmpty")
        e.wait_study_dialog()
        page.fill("#studyPath", str(w.studies) + "/")
        page.dispatch_event("#studyPath", "change")
        row = f'#studyBrowse [data-browse="{sample}"]'
        page.wait_for_selector(row, timeout=15000)
        page.click(row, delay=120)
        page.wait_for_function("p => document.getElementById('studyPath').value === p", arg=str(sample), timeout=5000)
        page.fill("#studyBatchName", "Sample walk")
        page.click('#studyForm button[type="submit"]', delay=120)
        page.wait_for_function("r => window.BatchStudio.state.root === r && document.querySelectorAll('#runTable tr.bs-row').length > 0",
                               arg=str(sample), timeout=60000)
        names = sorted(w.rows())
        w.expect(issues, names == sorted(r_names), f"R programs listed {names}")
        w.expect(issues, "Sample walk" in page.inner_text("#navLabel"), f"study name {page.inner_text('#navLabel')!r}")
    w.step("S06", "Open study dialog: browse to sample/ and open it", s06)

    def s07(issues, notes):
        order = w.rows()
        notes.append(f"order: {order}")
        pos = {n: i for i, n in enumerate(order)}
        for a, b in (("dm.r", "adsl.r"), ("adsl.r", "adae.r"), ("adae.r", "t_ae.r")):
            w.expect(issues, pos.get(a, -1) < pos.get(b, -1), f"{a} should run before {b}")
        edges = e.state("S.plan.edges.map(x => x.producer + '>' + x.consumer)")
        notes.append(f"edges: {edges}")
        w.expect(issues, len(edges) >= 4, f"only {len(edges)} dependency edges")
    w.step("S07", "Run Order table in dependency order", s07)

    def s08(issues, notes):
        page.fill("#programFilter", "ad")
        shown = page.eval_on_selector_all("#railTree .rail-item", "xs => xs.map(x => x.dataset.name)")
        w.expect(issues, shown and all("ad" in n for n in shown), f"filter shows {shown}")
        page.fill("#programFilter", "")
        chips = page.eval_on_selector_all("#classChips [data-chip]", "xs => xs.map(x => x.dataset.chip)")
        for chip in chips:
            page.click(f'#classChips [data-chip="{chip}"]')
            page.click(f'#classChips [data-chip="{chip}"]')
        w.expect(issues, len(w.rows()) == 6, "rows missing after the chips")
        groups = page.eval_on_selector_all("#railTree [data-group]", "xs => xs.map(x => x.dataset.group)")
        notes.append(f"chips {chips}, groups {groups}")
        for g in groups:
            page.click(f'#railTree [data-group="{g}"]')
            page.click(f'#railTree [data-group="{g}"]')
        if w.visible("#btnSubfolders"):
            page.click("#btnSubfolders")
            page.click("#btnSubfolders")
        w.expect(issues, page.locator("#railTree .rail-item").count() == 6, "rail does not list 6 programs")
    w.step("S08", "Rail: filter, class chips, groups, subfolders", s08)

    def s09(issues, notes):
        before = e.refresh()
        notes.append(before[:80])
        w.expect(issues, len(w.rows()) == 6, "rows changed after refresh")
    w.step("S09", "Refresh the study", s09)

    def s10(issues, notes):
        for mode in ("alphabetical", "changed", "dependency"):
            page.click("#btnOrderMode")
            page.click(f'#orderMenu [data-order="{mode}"]')
            page.wait_for_function("m => window.BatchStudio.state.mode === m || m === 'changed'", arg=mode)
        alpha = w.rows()
        notes.append(f"after dependency: {alpha}")
        for sel in ("none", "all", "changed", "all"):
            page.click(f'.bs-select-links [data-select="{sel}"]')
        notes.append(page.inner_text("#selectionCount"))
        w.expect(issues, page.inner_text("#selectionCount").startswith("6 of"), page.inner_text("#selectionCount"))
    w.step("S10", "Order modes and selection links", s10)

    def s11(issues, notes):
        e.focus_row("adsl.r")
        page.click("#btnDown")
        w.expect(issues, e.state("S.mode") == "manual", "Down did not switch to a manual order")
        page.click("#btnUp")
        if w.visible("#btnFixOrder"):
            page.click("#btnFixOrder")
        e.dependency_order()
        page.click('#runBar [data-mode="waves"]')
        for sel, value in (("#optWorkers", None), ("#optPolicy", None)):
            opts = page.eval_on_selector_all(f"{sel} option", "os => os.map(o => o.value)")
            for v in opts:
                page.select_option(sel, v)
            page.select_option(sel, opts[0])
            notes.append(f"{sel}: {opts}")
        page.click('#runBar [data-mode="sequential"]')
        for box in ("#optProduction", "#optDeleteLogs"):
            if w.visible(box):
                page.click(box)
                page.click(box)
        w.expect(issues, page.is_enabled("#btnRunThis") and page.is_enabled("#btnRunFromHere"), "Run this / Run from here disabled")
    w.step("S11", "Manual order, Fix order and run options", s11)

    def s12(issues, notes):
        e.tab("deps")
        page.click('#depsViewSeg [data-view="list"]')
        page.wait_for_selector("#graphWrap .dep-card")
        cards = page.locator("#graphWrap .dep-card").count()
        page.fill("#depsSearch", "adae")
        hits = page.locator("#graphWrap .dep-card:visible").count()
        page.fill("#depsSearch", "")
        notes.append(f"{cards} cards, {hits} for 'adae'")
        w.expect(issues, cards == 6 and 0 < hits < cards, f"dependency cards {cards}, search hits {hits}")
    w.step("S12", "Dependencies tab: list and search", s12)

    def s13(issues, notes):
        e.tab("deps")
        page.click('#depsViewSeg [data-view="graph"]')
        page.wait_for_selector("#graphWrap svg .bs-node")
        nodes = page.locator("#graphWrap svg .bs-node").count()
        page.check("#graphDatasets")
        ds = page.locator("#graphWrap svg .bs-ds-pill").count()
        page.uncheck("#graphDatasets")
        page.click('#graphWrap svg .bs-node[data-name="adsl.r"]')
        if w.visible("#graphSelectedOnly"):
            page.click("#graphSelectedOnly")
            page.click("#graphSelectedOnly")
        page.keyboard.press("Escape")
        page.click("#btnGraphFit")
        notes.append(f"{nodes} nodes, {ds} datasets")
        w.expect(issues, nodes == 6, f"graph nodes {nodes}")
        w.expect(issues, ds > 0, "no dataset nodes with Datasets ticked")
        path = e.download(lambda: page.click("#btnGraphExport"))
        w.expect(issues, path.read_bytes()[:5] == b"%PDF-", "graph export is not a PDF")
    w.step("S13", "Dependencies tab: graph, datasets, focus, fit, PDF", s13)

    def s14(issues, notes):
        e.tab("order")
        page.click('#runTable [data-open="adae.r"]')
        page.wait_for_function("() => window.BatchStudio.state.tab === 'program'")
        page.wait_for_selector("#programView .code-line, #programView pre, #programView [data-goto]")
        links = page.locator("#programView [data-goto]").count()
        page.click("#btnProgramSearch")
        page.fill("#programSearchInput", "read")
        notes.append(f"I/O links {links}; search 'read': {page.inner_text('#programSearchCounter')}")
        page.fill("#programSearchInput", "")
        page.keyboard.press("Escape")
        page.click("#btnExpand")
        w.expect(issues, page.evaluate("document.body.classList.contains('bs-expanded')"), "Expand did not apply")
        page.click("#btnExpand")
        w.expect(issues, links >= 1, "no dataset links in the program view")
    w.step("S14", "Program tab: code, search, links, expand", s14)

    def s15(issues, notes):
        rec = w.run_all(issues, notes, "R")
        w.expect(issues, (sample / "t_ae.rtf").is_file(), "t_ae.rtf not written")
        notes.append(f"run {rec.get('id')}")
    w.step("S15", "Run all R programs", s15)

    def s16(issues, notes):
        e.tab("order")
        page.click('#runTable [data-log="t_ae.r"]')
        page.wait_for_selector("#logView .log-line")
        body = page.inner_text("#logView")
        w.expect(issues, "t_ae.rtf" in body, "t_ae log does not mention t_ae.rtf")
        page.click("#btnLogSearch")
        page.fill("#logSearchInput", "rtf")
        page.click("#logCaseBtn")
        page.click("#logCaseBtn")
        page.click("#logRegexBtn")
        page.fill("#logSearchInput", "r.f")
        page.click("#logRegexBtn")
        page.click('#logSearch [data-lsearch="close"]')
        page.check("#logOnlyIssues")
        page.uncheck("#logOnlyIssues")
        page.click("#btnLogExpand")
        page.click("#btnLogExpand")
        page.keyboard.press("F8")
    w.step("S16", "Log tab: viewer, search, case, regex, issues only", s16)

    def s17(issues, notes):
        e.tab("order")
        page.click('#runTable [data-log="t_ae.r"]')
        page.wait_for_selector('#logPanel [data-export-xlsx="log"]:not([disabled])', timeout=30000)
        path = e.download(lambda: page.click('#logPanel [data-export-xlsx="log"]:not([disabled])'))
        w.expect(issues, path.read_bytes()[:2] == b"PK", "log Excel is not a zip")
        notes.append(path.name)
    w.step("S17", "Log Excel download", s17)

    def s18(issues, notes):
        e.tab("program")
        page.click("#btnSplit")
        page.wait_for_selector("#splitLogView .log-line", timeout=15000)
        page.click("#btnSplit")
    w.step("S18", "Program and log split view", s18)

    def s19(issues, notes):
        e.tab("history")
        page.wait_for_selector("#historyList [data-run]")
        n = page.locator("#historyList [data-run]").count()
        page.click("#btnHistoryExpandAll")
        page.click("#btnHistoryExpandAll")
        page.click("#btnHistorySearch")
        page.fill("#historySearchInput", "t_ae")
        page.fill("#historySearchInput", "")
        page.keyboard.press("Escape")
        page.click("#btnHistoryScope")
        page.click('#historyScopeMenu [data-scope="all"]')
        page.click("#btnHistoryScope")
        page.click('#historyScopeMenu [data-scope="mine"]')
        page.click("#btnHistorySplit")
        page.click("#btnHistorySplit")
        page.click("#btnHistoryExpand")
        page.click("#btnHistoryExpand")
        path = e.download(lambda: page.click('[data-export-xlsx="history"]'))
        notes.append(f"{n} run card(s); {path.name}")
        w.expect(issues, n >= 1, "no run in History")
    w.step("S19", "History tab: cards, search, scope, layout, Excel", s19)

    def s20(issues, notes):
        e.tab("order")
        e.select_all()
        page.click("#btnSchedule")
        page.wait_for_selector("#scheduleDialog[open]")
        page.fill("#schName", "Sample nightly")
        for t in page.eval_on_selector_all(".bs-sch-type [data-type]", "xs => xs.map(x => x.dataset.type)"):
            page.click(f'.bs-sch-type [data-type="{t}"]')
        page.click('.bs-sch-type [data-type="weekly"]')
        page.click('#schDays [data-day="Wed"]')   # Mon is on by default
        page.fill("#schStart", "2099-01-01")
        page.fill("#schEnd", "2099-12-31")
        w.expect(issues, not w.visible("#schOsCommand"), "OS command offered before the schedule is saved")
        page.click('#scheduleForm button[type="submit"]')
        page.wait_for_selector("#scheduleList [data-schedule]")
        sid = page.get_attribute("#scheduleList [data-schedule]", "data-schedule")
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="edit"]')
        page.wait_for_selector("#scheduleDialog[open]")
        page.click("#schOsCommand")
        page.wait_for_selector("#osDialog[open]")
        for os_name in page.eval_on_selector_all("#osSeg [data-os]", "xs => xs.map(x => x.dataset.os)"):
            page.click(f'#osSeg [data-os="{os_name}"]')
            page.wait_for_function("() => document.getElementById('osCommand').textContent.trim().length > 0")
            cmd = page.inner_text("#osCommand")
            notes.append(f"{os_name}: {cmd[:90]!r}")
            w.expect(issues, "--schedule" in cmd or "schedule" in cmd, f"{os_name} command has no schedule id")
        page.click("#osCopy")
        page.click('#osDialog button[type="submit"]')
    w.step("S20", "Schedule dialog, save, OS command dialog", s20)

    def s21(issues, notes):
        page.wait_for_selector("#scheduleList [data-schedule]")
        sid = page.get_attribute("#scheduleList [data-schedule]", "data-schedule")
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="toggle"]')
        page.wait_for_selector(f'#scheduleList [data-schedule="{sid}"].is-paused')
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="toggle"]')
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="edit"]')
        page.wait_for_selector("#scheduleDialog[open]")
        page.click("#schRemove")
        if page.locator("#confirmDialog[open]").count():
            page.click("#confirmOk")
        page.wait_for_function("id => !document.querySelector(`#scheduleList [data-schedule='${id}']`)", arg=sid, timeout=15000)
    w.step("S21", "Schedule list: pause, resume, edit, remove", s21)

    def s22(issues, notes):
        e.clear_toast()
        e.menu("save-script")
        if page.locator("#confirmDialog[open]").count():
            page.click("#confirmOk")
        notes.append(e.wait_toast("Saved")[:80])
        e.menu("open-script")
        page.wait_for_timeout(800)
        notes.append(page.inner_text("#toast")[:80])
    w.step("S22", "Main menu: save and open the run script", s22)

    def s23(issues, notes):
        path = e.download(lambda: e.menu("export-deps-pdf"))
        w.expect(issues, path.read_bytes()[:5] == b"%PDF-", "dependencies PDF is not a PDF")
        e.clear_toast()
        e.menu("copy-plan")
        notes.append(e.wait_toast("")[:80])
    w.step("S23", "Main menu: export dependencies PDF, copy plan", s23)

    def s24(issues, notes):
        e.menu("domain-order")
        page.wait_for_selector("#domainDialog[open]")
        text = page.input_value("#domainText")
        w.expect(issues, text.strip().startswith("{"), "domain order is not JSON")
    w.step("S24", "Domain order dialog", s24)

    def s25(issues, notes):
        page.click("#btnStudyMenu")
        page.wait_for_selector("#studyMenu:not([hidden])")
        items = page.inner_text("#studyMenu")
        w.expect(issues, "Sample walk" in items or str(sample) in items, f"recent studies {items[:120]!r}")
    w.step("S25", "Recent studies menu", s25)

    def s26(issues, notes):
        w.set_language("#settingsLangPython", "py")
        names = sorted(w.rows())
        w.expect(issues, names == sorted(py_names), f"Python programs listed {names}")
        order = w.rows()
        pos = {n: i for i, n in enumerate(order)}
        notes.append(f"order: {order}")
        for a, b in (("dm.py", "adsl.py"), ("adsl.py", "adae.py"), ("adae.py", "t_ae.py")):
            w.expect(issues, pos.get(a, -1) < pos.get(b, -1), f"{a} should run before {b}")
    w.step("S26", "Settings: switch the study to Python", s26)

    def s27(issues, notes):
        w.run_all(issues, notes, "Python")
        e.tab("order")
        page.click('#runTable [data-log="t_ae.py"]')
        page.wait_for_selector("#logView .log-line")
        w.expect(issues, "t_ae.rtf" in page.inner_text("#logView"), "t_ae.py log does not mention t_ae.rtf")
    w.step("S27", "Run all Python programs and read a log", s27)

    def s28(issues, notes):
        w.set_language("#settingsLangSas", "")
        page.wait_for_timeout(1500)
        for tab in ("order", "deps", "program", "log", "history"):
            e.tab(tab)
            page.wait_for_timeout(200)
            page.screenshot(path=str(w.shots / f"S28-sas-empty-{tab}.png"))
        e.tab("order")
        n = len(w.rows())
        notes.append(f"{n} SAS rows; message: {page.inner_text('#workArea, main')[:160]!r}" if page.locator("#workArea, main").count() else f"{n} rows")
        w.expect(issues, n == 0, f"{n} rows for a study with no SAS programs")
        for where in ("#railTree", "#runTable"):
            text = page.inner_text(where)
            w.expect(issues, "No SAS programs in this folder" in text, f"{where} empty message {text[:80]!r}")
        w.set_language("#settingsLangR", "r")
    w.step("S28", "Settings: SAS study with no SAS programs, back to R", s28)

    def s29(issues, notes):
        e.menu("settings")
        page.wait_for_selector("#settingsDialog[open]")
        page.select_option("#setTheme", "dark")
        w.save_settings()
        w.expect(issues, page.get_attribute("html", "data-theme") == "dark", "dark theme not applied")
        for tab in ("order", "deps", "program", "log", "history"):
            e.tab(tab)
            page.wait_for_timeout(200)
            page.screenshot(path=str(w.shots / f"S29-dark-{tab}.png"))
        e.menu("settings")
        page.wait_for_selector("#settingsDialog[open]")
        page.select_option("#setTheme", "light")
        w.save_settings()
    w.step("S29", "Dark theme on every tab", s29)

    def s30(issues, notes):
        page.set_viewport_size({"width": 375, "height": 800})
        page.wait_for_timeout(400)
        for tab in ("order", "deps", "program", "log", "history"):
            e.tab(tab)
            page.wait_for_timeout(250)
            width = page.evaluate("document.documentElement.scrollWidth")
            w.expect(issues, width <= 375, f"{tab} tab scrolls sideways at 375 px ({width}px)")
            page.screenshot(path=str(w.shots / f"S30-375-{tab}.png"))
        if w.visible("#btnBurger"):
            page.click("#btnBurger")
            page.wait_for_timeout(300)
            w.expect(issues, w.visible("#railTree"), "the burger did not show the program list")
            page.screenshot(path=str(w.shots / "S30-375-rail.png"))
            page.click("#btnBurger")
        else:
            issues.append("no burger button at 375 px")
    w.step("S30", "Phone width (375 px): every tab and the rail", s30)

    def s31(issues, notes):
        page.set_viewport_size({"width": 1440, "height": 900})
        e.tab("order")
        e.focus_row("dm.r")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowUp")
        w.expect(issues, e.state("S.focus") == "dm.r", "arrow keys did not move the focus")
        page.keyboard.press("Space")
        page.keyboard.press("Space")
        w.expect(issues, e.state("S.selected['dm.r']") is True, "Space did not toggle the selection back")
    w.step("S31", "Keyboard: arrows and Space in the run table", s31)

    def s32(issues, notes):
        w.open_menu()
        page.click('#mainMenu [data-action="exit"]')
        page.wait_for_selector("#confirmDialog[open]")
        w.expect(issues, page.inner_text("#confirmTitle") == "Exit Batch Studio?", page.inner_text("#confirmTitle"))
        page.click("#confirmAlt") if w.visible("#confirmAlt") else page.keyboard.press("Escape")
    w.step("S32", "Exit dialog (cancelled)", s32)


# ---------------------------------------------------------------------------

def report(out: Path, edition: str, steps, meta):
    label = "R Shiny" if edition == "r" else "Python"
    (out / f"WALKTHROUGH-{edition}.json").write_text(json.dumps({"meta": meta, "steps": steps}, indent=1), encoding="utf-8")
    ok = sum(s["status"] == "PASS" for s in steps)
    lines = [f"# Batch Studio {label} edition: screen walkthrough", "",
             f"- **When:** {meta['started']} (took {meta['seconds']:.0f} s)",
             f"- **Study:** the repo's `sample/` folder (R, then Python, then SAS with no programs)",
             f"- **Result: {ok} of {len(steps)} steps clean ({100 * ok // max(len(steps), 1)}%)**", "",
             "| Step | Screen | Result | Issues | Notes |", "|---|---|---|---|---|"]
    for s in steps:
        mark = "✅" if s["status"] == "PASS" else "⚠️"
        cell = lambda xs: "<br>".join(x.replace("|", "\\|") for x in xs)[:600]  # noqa: E731
        lines.append(f"| {s['id']} | {s['title']} | {mark} | {cell(s['issues'])} | {cell(s['notes'])} |")
    (out / f"WALKTHROUGH-{edition}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ok == len(steps)


def chime(failed: bool):
    """Tell the person the walk is over: the system sound on a Mac, a beep on Windows, else the bell."""
    try:
        if sys.platform == "darwin":
            sound = "/System/Library/Sounds/" + ("Basso" if failed else "Glass") + ".aiff"
            subprocess.run(["afplay", sound], timeout=10, check=False)
            return
        if os.name == "nt":
            import winsound
            winsound.MessageBeep(winsound.MB_ICONHAND if failed else winsound.MB_OK)
            return
    except Exception:  # noqa: BLE001 - a missing player must not fail the run
        pass
    print("\a", end="", flush=True)


def run_edition(edition: str, r_app: Path, headed: bool, keep: bool) -> bool:
    from playwright.sync_api import sync_playwright
    out = HERE / "results"
    (out / "downloads").mkdir(parents=True, exist_ok=True)
    base = new_temp_base().resolve()
    studies = base / "studies"
    studies.mkdir()
    sample = copy_sample(studies / "sample")
    (studies / "other").mkdir()
    server = Server(f"walk-{edition}", base / "data", out, edition=edition, r_app=r_app)
    started = datetime.now()
    t0 = time.time()
    print(f"\n== {edition} edition: walking every screen with {sample}", flush=True)
    try:
        server.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not headed)
            context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=server.url.rstrip("/"))
            page = context.new_page()
            page.set_default_timeout(20000)
            e = E2E(page, server, {"studies": studies, "sample": sample}, out)
            page.on("pageerror", lambda err: e.page_errors.append(str(err)))
            w = Walk(e, edition, out, sample, studies)
            import inspect
            Walk.total = len(re.findall(r"\bw\.step\(", inspect.getsource(walk)))
            if Walk.only:
                Walk.total = len(Walk.only | {"S01", "S06"})
            walk(w)
            browser.close()
    finally:
        server.stop()
        if not keep:
            cleanup(base)
    meta = {"started": started.strftime("%Y-%m-%d %H:%M"), "seconds": time.time() - t0, "edition": edition,
            "platform": platform.platform()}
    clean = report(out, edition, w.steps, meta)
    ok = sum(s['status'] == 'PASS' for s in w.steps)
    print(f"{ok} of {len(w.steps)} steps clean ({100 * ok // max(len(w.steps), 1)}%). "
          f"Report: {out / f'WALKTHROUGH-{edition}.md'}", flush=True)
    return clean


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Walk every Batch Studio screen with the sample study.")
    p.add_argument("--edition", choices=("python", "r", "both"), default="python")
    p.add_argument("--r-app", type=Path, default=APP.parent / "r")
    p.add_argument("--headed", action="store_true")
    p.add_argument("--keep", action="store_true", help="keep the temporary study and data folder")
    p.add_argument("--quiet", action="store_true", help="no sound when the walk finishes")
    p.add_argument("--only", default="", help="comma-separated step ids to run, e.g. S20,S21")
    a = p.parse_args(argv)
    r_app = a.r_app.expanduser().resolve()
    Walk.only = {x.strip().upper() for x in a.only.split(",") if x.strip()} or None
    editions = ["python", "r"] if a.edition == "both" else [a.edition]
    if "r" in editions and not (r_app / "run_batch_studio.R").is_file():
        p.error(f"run_batch_studio.R was not found in {r_app}")
    clean = True
    try:
        for ed in editions:
            clean = run_edition(ed, r_app, a.headed, a.keep) and clean
    finally:
        if not a.quiet:
            chime(not clean)
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
