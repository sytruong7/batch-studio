#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio end-to-end tests in a real browser.

    python3 tests/e2e/run_e2e.py               all tests (TEST_PLAN.md order)
    python3 tests/e2e/run_e2e.py T17 T18       some tests (T03 and T04 run first as set-up)
    python3 tests/e2e/run_e2e.py --coverage    also record which Python functions ran
    python3 tests/e2e/run_e2e.py --headed      show the browser
    python3 tests/e2e/run_e2e.py --edition r   run against the R Shiny edition

Writes tests/e2e/results/: TEST_RESULTS.md, results.json, shots/, downloads/,
server logs and (with --coverage) FUNCTION_COVERAGE.md.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
import time
import traceback
import zipfile
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import (APP, E2E, FAKE_SAS, Failure, Server, build_workspace, check, cleanup,  # noqa: E402
                     find_rscript, launch_browser, new_temp_base, program_statuses, set_fake_header, _q)

TESTS = []


def test(tid, title, phase):
    def deco(fn):
        TESTS.append({"id": tid, "title": title, "phase": phase, "fn": fn})
        return fn
    return deco


XYZ_PROGRAMS = 9    # programs in XYZ-101 (setup.sas is a setup file, not a program)


# ===========================================================================
# A. Start-up
# ===========================================================================

@test("T01", "Server starts and serves the UI", "A. Start-up")
def t01(e: E2E):
    resp = e.goto()
    check(resp.status == 200, f"GET / returned {resp.status}")
    e.page.wait_for_selector("#emptyState", state="visible")
    check("Batch Studio" in e.page.title(), f"page title is {e.page.title()!r}")
    _, v = e.api("GET", "api/version", expect=200)
    edition = "r-shiny" if e.edition == "r" else "python"
    check(v.get("edition") == edition, f"version edition is {v.get('edition')!r}")
    check(re.match(r"^\d+\.\d+", str(v.get("version", ""))), f"version is {v.get('version')!r}")
    _, me = e.api("GET", "api/whoami", expect=200)
    check(me.get("id"), "whoami has no id")
    _, studies = e.api("GET", "api/studies", expect=200)
    check(studies == [], f"a fresh data folder lists studies: {studies}")
    e.page.click("#btnMainMenu")
    check(e.page.locator('#mainMenu [data-action="exit"]').count() == 1, "the bridge did not add Exit Batch Studio")
    check(e.page.locator("#mainMenu .menu-icon").count() >= 5, "menu icons missing")
    e.page.keyboard.press("Escape")
    e.page.click("body", position={"x": 5, "y": 300})
    _, css = e.api("GET", "css/batch-studio.css", expect=200)
    status, _ = e.api("GET", "../../etc/passwd")
    check(status == 404, f"path traversal returned {status}")
    e.notes.append(f"version {v.get('version')}, python {v.get('python')}, os {v.get('os')}")


@test("T02", "Empty state, About and Release notes", "A. Start-up")
def t02(e: E2E):
    e.goto()
    e.page.wait_for_selector("#emptyState", state="visible")
    check(e.page.is_hidden("#appFrame"), "app frame visible without a study")
    check(e.page.inner_text("#navLabel").strip() != "", "nav label empty")
    e.page.click("#btnAbout")
    e.page.wait_for_selector("#aboutDialog[open]")
    e.page.wait_for_function("() => /\\d/.test(document.getElementById('aboutVersion').textContent)")
    check(e.page.locator("#aboutBuild").count() == 1, "About has no build line")
    with e.expect_api("GET", "/api/release-notes", status=200):
        e.page.click("#btnReleaseNotes")
    e.page.wait_for_selector("#releaseNotesDialog[open]")
    e.page.wait_for_function("() => !/Loading/.test(document.getElementById('releaseNotesBody').textContent) && "
                             "document.getElementById('releaseNotesBody').textContent.length > 50")
    check(not e.page.is_visible("#aboutDialog"), "About stayed open under Release notes")
    e.page.click('#releaseNotesDialog button[type="submit"]')
    check(not e.page.is_visible("#releaseNotesDialog"), "Release notes did not close")


# ===========================================================================
# B. Configuration
# ===========================================================================

@test("T03", "Settings: SAS command, options, setup names, timeout", "B. Configuration")
def t03(e: E2E):
    e.goto()
    e.page.wait_for_selector("#btnMainMenu")
    with e.expect_api("GET", "/api/config/settings", status=200):
        e.menu("settings")
    e.page.wait_for_selector("#settingsDialog[open]")
    py_info = e.page.inner_text("#setPyInfo")
    check("Python 3" in py_info, f"Python not detected: {py_info!r}")
    e.page.click("#settingsLangR")
    r_info = e.page.inner_text("#setRInfo")
    e.notes.append(f"R info: {r_info}")
    e.page.click("#settingsLangSas")
    e.page.fill("#setSas", FAKE_SAS)
    e.page.fill("#setOptions", "-nosplash -noterminal")
    e.page.fill("#setSetup", "setup.sas, autoexec.sas")
    e.page.fill("#setTimeout", "30")
    e.clear_toast()
    with e.expect_api("POST", "/api/config/settings", status=200):
        e.page.click('#settingsForm button[type="submit"]')
    e.wait_toast("Settings saved")
    _, cfg = e.api("GET", "api/config/settings", expect=200)
    check(cfg["sasExecutable"] == FAKE_SAS, f"sasExecutable saved as {cfg['sasExecutable']!r}")
    check(cfg["sasOptions"] == "-nosplash -noterminal", f"sasOptions saved as {cfg['sasOptions']!r}")
    check(cfg["setupNames"] == ["setup.sas", "autoexec.sas"], f"setupNames saved as {cfg['setupNames']!r}")
    check(cfg["timeoutMinutes"] == 30, f"timeoutMinutes saved as {cfg['timeoutMinutes']!r}")
    e.page.reload()
    e.menu("settings")
    e.page.wait_for_selector("#settingsDialog[open]")
    check(e.page.input_value("#setSas") == FAKE_SAS, "SAS command not shown after reload")
    check(e.page.input_value("#setTimeout") == "30", "timeout not shown after reload")
    e.page.fill("#setTimeout", "0")
    e.clear_toast()
    e.page.click('#settingsForm button[type="submit"]')
    e.wait_toast("Settings saved")


# ===========================================================================
# C. Study
# ===========================================================================

@test("T04", "Open a study: type the path, batch name, scan progress", "C. Study")
def t04(e: E2E):
    xyz = e.paths["xyz"]
    e.goto()
    e.page.wait_for_selector("#btnOpenStudyEmpty", state="visible")
    e.page.click("#btnOpenStudyEmpty")
    e.wait_study_dialog()
    with e.expect_api("GET", "/api/browse", status=200):
        e.page.fill("#studyPath", str(xyz))
    # Typing completes against the parent folder's list.
    e.page.wait_for_selector(f'#studyBrowse [data-browse="{xyz}"]')
    e.page.fill("#studyBatchName", "XYZ-101 E2E")
    progress = []
    e.page.on("response", lambda r: progress.append(r.url) if "/api/scan-progress" in r.url else None)
    with e.expect_api("POST", "/api/scan", status=200) as w:
        e.page.press("#studyBatchName", "Enter")      # T04c covers clicking "Open study"
    scan = w.json()
    check(scan["root"] == str(xyz), f"scan root {scan['root']!r}")
    check(scan["name"] == "XYZ-101 E2E", f"batch name {scan['name']!r}")
    check(len(scan["programs"]) == XYZ_PROGRAMS, f"{len(scan['programs'])} programs scanned")
    e.page.wait_for_function("() => document.querySelectorAll('#runTable tr.bs-row').length > 0")
    check(e.page.inner_text("#navLabel") == "XYZ-101 E2E", f"nav label {e.page.inner_text('#navLabel')!r}")
    check(e.page.inner_text("#statPrograms") == str(XYZ_PROGRAMS), "programs stat wrong")
    check(e.page.locator("#railTree .rail-item").count() == XYZ_PROGRAMS, "rail does not list every program")
    check(e.page.inner_text("#folderPath") == str(xyz), "folder path not shown")
    e.notes.append(f"scan-progress polls seen: {len(progress)}")


@test("T04b", "Open study dialog: click folders to browse", "C. Study")
def t04b(e: E2E):
    xyz = e.paths["xyz"]
    page = e.page
    page.click("#navLabel")
    e.wait_study_dialog()
    try:
        # Click-only navigation (no typing): up from the open study, then back down.
        page.wait_for_selector('#studyBrowse [data-browse$="/pgm"]')
        page.click('#studyBrowse [data-browse]:has-text("..")')
        page.wait_for_function("p => document.getElementById('studyPath').value === p", arg=str(e.paths["studies"]))
        page.click(f'#studyBrowse [data-browse="{xyz}"]')
        page.wait_for_function("p => document.getElementById('studyPath').value === p", arg=str(xyz))
        page.click('#studyBrowse [data-browse$="/pgm"]')
        try:
            page.wait_for_function("() => /has programs/.test(document.getElementById('studyBrowse').textContent)",
                                   timeout=5000)
        except Exception:  # noqa: BLE001
            raise Failure("pgm folder not flagged as having programs")
        # Type a folder, then click a sub-folder in the list (what most people do).
        page.click("#studyPath")
        page.keyboard.press("Control+a")
        page.keyboard.type(str(e.paths["studies"]) + "/")
        page.wait_for_selector(f'#studyBrowse [data-browse="{xyz}"]')
        page.wait_for_timeout(300)
        page.click(f'#studyBrowse [data-browse="{xyz}"]', delay=120)   # a human click: ~120 ms down to up
        try:
            page.wait_for_function("p => document.getElementById('studyPath').value === p", arg=str(xyz), timeout=3000)
        except Exception:  # noqa: BLE001
            raise Failure("after typing a folder, the first click on a sub-folder in the list is ignored "
                          f"(path stayed {page.input_value('#studyPath')!r})")
    finally:
        e.close_dialogs()


@test("T04c", "Open study dialog: type a path, then click Open study", "C. Study")
def t04c(e: E2E):
    page = e.page
    page.click("#navLabel")
    e.wait_study_dialog()
    try:
        page.click("#studyPath")
        page.keyboard.press("Control+a")
        page.keyboard.type(str(e.paths["abc"]))
        page.wait_for_selector(f'#studyBrowse [data-browse="{e.paths["abc"]}"]')
        page.wait_for_timeout(300)
        scans = []

        def record_scan(request):
            if "/api/scan" in request.url:
                scans.append(request)

        if e.edition == "r":
            offset = page.evaluate("window.__bsApi.length")
        else:
            page.on("request", record_scan)
        try:
            page.click('#studyForm button[type="submit"]', delay=120)   # a human click: ~120 ms down to up
            page.wait_for_timeout(1500)
        finally:
            if e.edition == "python":
                page.remove_listener("request", record_scan)
        if e.edition == "r":
            scans = page.evaluate("offset => window.__bsApi.slice(offset).filter(reply => reply.path.includes('/api/scan'))",
                                  offset)
        if not scans:
            raise Failure("clicking Open study right after typing a path did nothing: the folder list re-rendered "
                          "on blur and the button moved before the click finished")
        page.wait_for_function("r => window.BatchStudio.state.root === r", arg=str(e.paths["abc"]), timeout=15000)
    finally:
        e.close_dialogs()
    e.open_study(e.paths["xyz"])


@test("T05", "Run Order table in dependency order", "C. Study")
def t05(e: E2E):
    e.ensure_study(e.paths["xyz"])
    e.tab("order")
    names = e.table_order()
    check(len(names) == XYZ_PROGRAMS, f"{len(names)} rows")
    edges = e.state("S.plan.edges")
    check(len(edges) >= 8, f"only {len(edges)} dependency edges")
    for edge in edges:
        if edge["producer"] in names and edge["consumer"] in names:
            check(names.index(edge["producer"]) < names.index(edge["consumer"]),
                  f"{edge['consumer']} is listed before {edge['producer']} which it reads")
    want = {("adsl.sas", "adae.sas"), ("ae.sas", "adae.sas"), ("adae.sas", "adtte.sas"), ("dm.sas", "adsl.sas")}
    have = {(x["producer"], x["consumer"]) for x in edges}
    check(want <= have, f"missing expected edges: {want - have}")
    classes = e.state("Array.from(new Set(S.programs.map(p => p.class)))")
    check(e.page.locator("#runTable tr.bs-class-row").count() == len(classes), "class header rows do not match classes")
    check(e.selection_count() == f"{XYZ_PROGRAMS} of {XYZ_PROGRAMS} selected", e.selection_count())
    check(e.page.inner_text("#btnRun") == f"Run {XYZ_PROGRAMS} programs", e.page.inner_text("#btnRun"))
    meta = e.page.inner_text("#workMeta")
    check("dependencies" in meta and "group" in meta, f"study chips: {meta!r}")


@test("T06", "Rail: filter, class chips, groups, subfolders", "C. Study")
def t06(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    page.fill("#programFilter", "ad")
    shown = page.eval_on_selector_all("#railTree .rail-item", "xs => xs.map(x => x.dataset.name)")
    check(shown and all("ad" in n for n in shown), f"filter 'ad' shows {shown}")
    page.fill("#programFilter", "")
    check(page.locator("#railTree .rail-item").count() == XYZ_PROGRAMS, "filter not cleared")
    sdtm = e.state("S.programs.filter(p => p.class === 'sdtm').length")
    page.click('#classChips [data-chip="sdtm"]')
    check(page.get_attribute('#classChips [data-chip="sdtm"]', "aria-pressed") == "false", "chip not off")
    check(len(e.table_order()) == XYZ_PROGRAMS - sdtm, "SDTM rows still in the run table")
    check(e.selection_count().startswith(f"{XYZ_PROGRAMS - sdtm} of"), e.selection_count())
    page.click('#classChips [data-chip="sdtm"]')
    check(len(e.table_order()) == XYZ_PROGRAMS, "SDTM rows did not come back")
    page.click('#railTree [data-group="adam"]')
    check(page.locator('#railTree .rail-item[data-name="adsl.sas"]').count() == 0, "ADaM group did not collapse")
    page.click('#railTree [data-group="adam"]')
    check(page.locator('#railTree .rail-item[data-name="adsl.sas"]').count() == 1, "ADaM group did not expand")
    if page.is_visible("#subfolderRow"):
        page.click("#btnSubfolders")
        hidden = page.locator("#railTree .rail-item").count()
        page.click("#btnSubfolders")
        check(page.locator("#railTree .rail-item").count() == XYZ_PROGRAMS, "subfolder programs did not come back")
        e.notes.append(f"subfolders off shows {hidden} programs")


@test("T07", "Selection: none, all, dependents, header checkbox", "C. Study")
def t07(e: E2E):
    e.ensure_study(e.paths["xyz"])
    e.tab("order")
    page = e.page
    page.click('.bs-select-links [data-select="none"]')
    check(e.selection_count() == f"0 of {XYZ_PROGRAMS} selected", e.selection_count())
    check(page.is_disabled("#btnRun"), "Run enabled with nothing selected")
    page.check('#runTable [data-select="adsl.sas"]')
    e.wait_toast("Also selected")
    selected = sorted(e.state("Object.keys(S.selected).filter(n => S.selected[n])"))
    check(selected == ["adae.sas", "adsl.sas", "adtte.sas", "l_ae.sas", "t_ae.sas"], f"selected {selected}")
    check(page.is_visible("#btnAddUpstream"), "no 'upstream not selected' notice")
    page.click("#btnAddUpstream")
    up = e.state("['dm.sas','ex.sas'].every(n => S.selected[n])")
    check(up, "Add them did not select the upstream programs")
    check(e.selection_count() == f"{XYZ_PROGRAMS - 1} of {XYZ_PROGRAMS} selected", e.selection_count())
    page.check("#runTable [data-select-all]")
    check(e.selection_count() == f"{XYZ_PROGRAMS} of {XYZ_PROGRAMS} selected", e.selection_count())
    page.uncheck("#runTable [data-select-all]")
    check(e.selection_count() == f"0 of {XYZ_PROGRAMS} selected", e.selection_count())
    page.check("#runTable [data-select-all]")
    page.click("#btnSelectAll")
    check(e.selection_count().startswith("0 of"), "Select None in the rail failed")
    page.click("#btnSelectAll")
    check(e.selection_count() == f"{XYZ_PROGRAMS} of {XYZ_PROGRAMS} selected", e.selection_count())


@test("T08", "Manual order, violation notice and Fix order", "C. Study")
def t08(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.select_all()
    e.focus_row("adae.sas")
    for _ in range(6):
        if page.is_visible("#btnFixOrder"):
            break
        page.click("#btnUp")
    check(e.state("S.mode") == "manual", "moving a program did not switch to manual order")
    check(page.is_visible("#btnFixOrder"), "no violation after moving adae above what it reads")
    notice = page.inner_text("#orderNotices")
    check("adae.sas before" in notice, f"notice: {notice!r}")
    page.click("#btnFixOrder")
    e.wait_toast("Order fixed")
    check(not page.is_visible("#btnFixOrder"), "violation still shown after Fix order")
    names = e.table_order()
    check(names.index("adsl.sas") < names.index("adae.sas"), "Fix order left adae before adsl")
    page.click("#btnDown")
    e.dependency_order()
    check(page.inner_text("#orderModeLabel") == "Dependency Order", page.inner_text("#orderModeLabel"))


@test("T09", "Order modes: Alphabetical and Modified + New", "C. Study")
def t09(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.tab("order")
    page.click("#btnOrderMode")
    page.click('#orderMenu [data-order="alphabetical"]')
    names = e.table_order()
    by_class = {}
    for n in names:
        by_class.setdefault(e.state(f"S.byName[{json.dumps(n)}].class"), []).append(n)
    for cls, group in by_class.items():
        check(group == sorted(group, key=str.lower), f"alphabetical order within {cls} is {group}")
    page.click("#btnOrderMode")
    page.click('#orderMenu [data-order="changed"]')
    page.wait_for_timeout(400)
    check(page.inner_text("#orderModeLabel") == "Modified + New", page.inner_text("#orderModeLabel"))
    changed = e.state("S.programs.filter(p => p.change).map(p => p.name)")
    selected = e.state("Object.keys(S.selected).filter(n => S.selected[n])")
    if changed:
        check(set(changed) <= set(selected), f"changed {changed} not all selected ({selected})")
    e.notes.append(f"{len(changed)} new/modified programs; {len(selected)} selected")
    e.dependency_order()
    e.select_all()


# ===========================================================================
# D. Inspect
# ===========================================================================

@test("T09b", "Drag a program to another place in the list", "C. Study")
def t09b(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.tab("order")
    page.click("#btnOrderMode")
    page.click('#orderMenu [data-order="alphabetical"]')
    before = e.table_order()
    rows = page.locator("#runTable tr.bs-row")
    rows.nth(3).locator(".drag-handle").drag_to(rows.nth(0))
    page.wait_for_timeout(300)
    after = e.table_order()
    check(after.index(before[3]) < 2, f"dragging {before[3]} to the top gave {after}")
    page.click("#btnOrderMode")
    page.click('#orderMenu [data-order="dependency"]')


@test("T10", "Program tab: code, I/O markers, search, jump, expand", "D. Inspect")
def t10(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.tab("order")
    with e.expect_api("GET", "/api/program?", status=200) as w:
        page.click('#runTable [data-open="adsl.sas"]')
    payload = w.json()
    check(e.state("S.tab") == "program", "did not switch to the Program tab")
    reads = [i for i in payload["io"] if i["kind"] == "read"]
    writes = [i for i in payload["io"] if i["kind"] == "write"]
    check(len(writes) >= 1 and len(reads) >= 2, f"io: {payload['io']}")
    page.wait_for_function("() => /write/.test(document.getElementById('programStatus').textContent)")
    check(page.locator("#programView [data-goto]").count() >= 1, "no I/O links in the program view")
    page.click("#btnProgramSearch")
    page.fill("#programSearchInput", "merge")
    check(page.inner_text("#programSearchCounter") == "1 of 1", page.inner_text("#programSearchCounter"))
    page.fill("#programSearchInput", "zzzz")
    check(page.inner_text("#programSearchCounter") == "No results", page.inner_text("#programSearchCounter"))
    page.fill("#programSearchInput", "")
    target = page.eval_on_selector_all("#programView [data-goto]", "xs => xs.map(x => x.dataset.goto).filter(Boolean)")
    check(target, "no I/O marker links to another program")
    page.click(f'#programView [data-goto="{target[0]}"]')
    check(e.state("S.focus") == target[0], f"jump went to {e.state('S.focus')}, not {target[0]}")
    page.click("#btnExpand")
    check(page.evaluate("document.body.classList.contains('bs-expanded')"), "expand did not apply")
    page.click("#btnExpand")
    title = page.inner_text("#workTitle")
    check(title == target[0], f"work title {title!r}")


@test("T11", "Dependencies tab: list, search, graph, datasets, focus, fit", "D. Inspect")
def t11(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.tab("deps")
    page.click('#depsViewSeg [data-view="list"]')
    page.wait_for_selector("#graphWrap .dep-card")
    cards = page.locator("#graphWrap .dep-card").count()
    check(cards >= XYZ_PROGRAMS - 1, f"{cards} dependency cards")
    page.fill("#depsSearch", "adtte")
    page.wait_for_timeout(300)
    after = page.locator("#graphWrap .dep-card:visible").count()
    check(0 < after < cards, f"search left {after} of {cards} cards")
    page.fill("#depsSearch", "")
    page.click('#depsViewSeg [data-view="graph"]')
    page.wait_for_selector("#graphWrap svg .bs-node")
    nodes = page.locator("#graphWrap svg .bs-node").count()
    check(nodes >= XYZ_PROGRAMS - 1, f"{nodes} graph nodes")
    page.check("#graphDatasets")
    page.wait_for_timeout(300)
    with_ds = page.locator("#graphWrap svg .bs-node").count() + page.locator("#graphWrap svg .bs-ds, #graphWrap svg [data-dataset]").count()
    page.uncheck("#graphDatasets")
    e.notes.append(f"graph: {nodes} program nodes, {with_ds} with datasets")
    page.click('#graphWrap svg .bs-node[data-name="adsl.sas"]')
    check(e.state("S.depsFocus") == "adsl.sas", f"node focus {e.state('S.depsFocus')}")
    page.keyboard.press("Escape")
    pressed = page.get_attribute("#btnGraphFit", "aria-pressed")
    page.click("#btnGraphFit")
    check(page.get_attribute("#btnGraphFit", "aria-pressed") != pressed, "fit did not toggle")
    page.click("#btnGraphFit")
    page.click('#depsViewSeg [data-view="list"]')


@test("T12", "Export dependencies PDF", "D. Inspect")
def t12(e: E2E):
    e.ensure_study(e.paths["xyz"])
    with e.expect_api("GET", "/api/program-info", status=200) as w:
        path = e.download(lambda: e.menu("export-deps-pdf"))
    info = w.json()
    check(len(info["programs"]) == XYZ_PROGRAMS, f"program-info lists {len(info['programs'])}")
    data = path.read_bytes()
    check(data[:5] == b"%PDF-", f"download is not a PDF: {data[:10]!r}")
    check(len(data) > 2000, f"PDF only {len(data)} bytes")
    check(path.name.endswith("-dependencies.pdf"), path.name)
    e.tab("deps")
    path2 = e.download(lambda: e.page.click("#btnGraphExport"))
    check(path2.read_bytes()[:5] == b"%PDF-", "graph export button did not give a PDF")


@test("T13", "Domain order dialog: invalid JSON, save", "D. Inspect")
def t13(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    with e.expect_api("GET", "/api/config/domain-order", status=200):
        e.menu("domain-order")
    page.wait_for_selector("#domainDialog[open]")
    original = json.loads(page.input_value("#domainText"))
    check(original["sdtm_domains"] and original["adam_datasets"], "domain order is empty")
    page.fill("#domainText", "{ not json")
    page.click('#domainForm button[type="submit"]')
    check(page.is_visible("#domainError"), "no error for invalid JSON")
    check("Not valid JSON" in page.inner_text("#domainError"), page.inner_text("#domainError"))
    changed = dict(original)
    changed["sdtm_domains"] = [{"domain": "AE", "groupName": "Safety"}] + \
        [d for d in original["sdtm_domains"] if d["domain"] != "AE"]
    page.fill("#domainText", json.dumps(changed))
    with e.expect_api("POST", "/api/config/domain-order", status=200):
        page.click('#domainForm button[type="submit"]')
    # 'Domain order saved' is replaced within milliseconds by the refresh's 'Refreshed: …'.
    page.wait_for_function("() => /Domain order saved|Refreshed:/.test(document.getElementById('toast').textContent)")
    check(not page.is_visible("#domainDialog"), "dialog stayed open")
    root = _q(str(e.paths["xyz"]))
    status, _ = e.api("POST", f"api/config/domain-order?root={root}", {})
    check(status == 400, f"empty domain order accepted ({status})")
    _, now = e.api("GET", f"api/config/domain-order?root={root}", expect=200)
    check(now["sdtm"][0]["name"] == "AE", f"first SDTM domain is {now['sdtm'][0]}")
    e.api("POST", f"api/config/domain-order?root={root}", original, expect=200)


@test("T14", "Program class override (API only)", "D. Inspect")
def t14(e: E2E):
    root = str(e.paths["xyz"])
    e.ensure_study(e.paths["xyz"])
    _, classes = e.api("POST", "api/config/classes", {"root": root, "program": "l_ae.sas", "class": "other"}, expect=200)
    check(classes.get("l_ae.sas") == "other", f"classes {classes}")
    status, err = e.api("POST", "api/config/classes", {"root": root, "program": "l_ae.sas", "class": "bogus"})
    check(status == 400 and "class must be one of" in err.get("error", ""), f"bad class: {status} {err}")
    _, scan = e.api("POST", "api/scan", {"root": root}, expect=200)
    cls = {p["name"]: (p["class"], p.get("classSource")) for p in scan["programs"]}
    check(cls["l_ae.sas"][0] == "other", f"l_ae class after override {cls['l_ae.sas']}")
    _, cleared = e.api("POST", "api/config/classes", {"root": root, "program": "l_ae.sas", "class": ""}, expect=200)
    check("l_ae.sas" not in cleared, f"override not cleared: {cleared}")
    e.refresh()


@test("T15", "Copy plan to the clipboard", "D. Inspect")
def t15(e: E2E):
    e.ensure_study(e.paths["xyz"])
    e.menu("copy-plan")
    e.wait_toast("Plan copied")
    text = e.page.evaluate("navigator.clipboard.readText()")
    plan = json.loads(text)
    check(len(plan["order"]) == XYZ_PROGRAMS and "edges" in plan, "clipboard does not hold the plan")


# ===========================================================================
# E. Runs
# ===========================================================================

@test("T16", "Run script: save, open, export endpoint", "E. Runs")
def t16(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    e.select_all()
    script = xyz / "batchsubmit.sh"
    if script.exists():
        script.unlink()
    with e.expect_api("POST", "/api/run-script", status=200):
        e.menu("save-script")
    e.wait_toast("Saved batchsubmit.sh")
    text = script.read_text(encoding="utf-8")
    check(text.count("-sysin") == XYZ_PROGRAMS, f"script has {text.count('-sysin')} -sysin lines")
    check(os.access(script, os.X_OK), "script is not executable")
    e.page.wait_for_function("() => !document.querySelector('#mainMenu [data-action=\"open-script\"]').hidden")
    e.page.click('.bs-select-links [data-select="none"]')
    e.menu("open-script")
    e.page.wait_for_function("n => document.getElementById('selectionCount').textContent.indexOf(n + ' of') === 0",
                             arg=str(XYZ_PROGRAMS))
    e.menu("save-script")
    e.page.wait_for_selector("#confirmDialog[open]")
    check("Replace" in e.page.inner_text("#confirmTitle"), e.page.inner_text("#confirmTitle"))
    e.page.click("#confirmOk")
    e.wait_toast("Saved batchsubmit.sh")
    order = e.state("S.plan.order")
    resp = e.request("POST", "api/export/script", {"root": str(xyz), "order": order, "os": "windows"})
    check(resp.status == 200, f"export/script {resp.status}")
    check('filename="batchsubmit.bat"' in resp.headers.get("content-disposition", ""), resp.headers.get("content-disposition"))
    check(resp.text().count("-sysin") == XYZ_PROGRAMS, "Windows export missing programs")
    _, info = e.api("GET", f"api/run-script?root={_q(str(xyz))}", expect=200)
    check(info["found"] and info["programs"] == order and info["missing"] == [], f"run-script info {info}")
    script.unlink()


@test("T17", "Sequential run with a failing program", "E. Runs")
def t17(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    e.select_all()
    e.dependency_order()
    page = e.page
    page.click('.bs-mode-seg [data-mode="sequential"]')
    page.select_option("#optPolicy", "skip-dependents")
    rec = e.start_run_ui("#btnRun")
    st = program_statuses(rec)
    check(rec["status"] == "finished", f"run status {rec['status']}")
    check(st.get("adtte.sas") == "Error", f"adtte status {st.get('adtte.sas')}")
    others = {n: s for n, s in st.items() if n != "adtte.sas"}
    check(all(s == "Ran" for s in others.values()), f"other programs: {others}")
    check(rec["summary"]["errors"] == 1, f"summary {rec['summary']}")
    toast = page.inner_text("#toast")
    check("1 error" in toast, f"toast {toast!r}")
    page.wait_for_function("() => document.getElementById('statFailed').textContent === '1'")
    run_state = page.text_content("#runState")
    check("last run 1 error" in run_state, run_state)
    check("1 error" in page.text_content("#lastRunLines"), page.text_content("#lastRunLines"))
    # progress endpoint
    _, prog = e.api("GET", f"api/runs/{rec['runId']}/progress?offset=0", expect=200)
    check(isinstance(prog, dict), f"progress reply {prog}")
    status, _ = e.api("GET", f"api/runs/{rec['runId']}/progress?offset=-1")
    check(status == 400, f"negative offset gave {status}")
    status, _ = e.api("GET", "api/runs/r-00000000-000000-0000")
    check(status == 404, f"unknown run gave {status}")
    log = xyz / "pgm" / "adam" / "adtte.log"
    check(log.is_file(), "adtte.log was not written next to the program")
    e.notes.append(f"run {rec['runId']}: {rec['summary']}")


@test("T18", "Log tab: counts, F8, search, case, regex, only issues", "E. Runs")
def t18(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.tab("order")
    with e.expect_api("GET", "/api/log?", status=200):
        page.click('#runTable [data-log="adtte.sas"]')
    page.wait_for_selector("#logView .log-line")
    check(e.state("S.tab") == "log", "status click did not open the Log tab")
    counts = page.inner_text("#logCounts")
    check(re.search(r"errors?\s*1\b", counts, re.I), f"log counts {counts!r}")
    page.keyboard.press("F8")
    page.wait_for_timeout(300)
    counter = page.inner_text('#logNav [data-kind="error"] .bs-counter')
    check(counter.startswith("1"), f"error counter after F8: {counter!r}")
    page.click("#btnLogSearch")
    page.fill("#logSearchInput", "note")
    page.wait_for_timeout(300)
    insensitive = page.inner_text("#logSearchCounter")
    check(re.search(r"\d+ of \d+", insensitive), f"search counter {insensitive!r}")
    page.click("#logCaseBtn")
    page.wait_for_timeout(300)
    sensitive = page.inner_text("#logSearchCounter")
    check(sensitive == "No results" or sensitive != insensitive, f"case-sensitive search did not change: {sensitive!r}")
    page.click("#logCaseBtn")
    page.click("#logRegexBtn")
    page.fill("#logSearchInput", "ER+OR")
    page.wait_for_timeout(300)
    check(re.search(r"\d+ of \d+", page.inner_text("#logSearchCounter")), page.inner_text("#logSearchCounter"))
    page.click("#logRegexBtn")
    page.click('#logSearch [data-lsearch="close"]')
    total = page.locator("#logView .log-line").count()
    page.check("#logOnlyIssues")
    page.wait_for_timeout(300)
    only = page.locator("#logView .log-line").count()
    check(only < total, f"only issues shows {only} of {total} lines")
    page.uncheck("#logOnlyIssues")
    link = page.locator("#logView a.ln").first
    href = link.get_attribute("href")
    link.click()
    check(page.evaluate("location.hash") == href, f"line link did not set the hash ({href})")


@test("T19", "Log Excel export", "E. Runs")
def t19(e: E2E):
    e.ensure_study(e.paths["xyz"])
    if e.state("S.tab") != "log":
        e.tab("order")
        e.page.click('#runTable [data-log="adtte.sas"]')
    e.page.wait_for_selector('#logPanel [data-export-xlsx="log"]:not([disabled])', timeout=30000)
    path = e.download(lambda: e.page.click('#logPanel [data-export-xlsx="log"]:not([disabled])'))
    check(path.suffix == ".xlsx", path.name)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    check("xl/workbook.xml" in names, f"xlsx parts: {names[:6]}")


@test("T20", "Issues card and program + log split view", "E. Runs")
def t20(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.focus_row("adtte.sas")
    page.wait_for_selector("#issueList li[data-issue-line]")
    badge = page.inner_text("#issuesBadge")
    check(badge.startswith("1 E"), f"issues badge {badge!r}")
    page.click("#issueList li[data-issue-line]")
    page.wait_for_function("() => window.BatchStudio.state.tab === 'log'")
    page.wait_for_selector("#logView .log-line")
    e.tab("program")
    page.click("#btnSplit")
    page.wait_for_selector("#splitLogView .log-line")
    check(page.get_attribute("#btnSplit", "aria-pressed") == "true", "split button not pressed")
    page.click("#btnSplit")
    check(page.is_hidden("#splitLogView"), "split log still shown")


@test("T21", "History tab: list, detail, expand, search, scope, Excel", "E. Runs")
def t21(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.tab("history")
    page.wait_for_selector("#historyList [data-run]")
    rows = page.locator("#historyList [data-run]").count()
    check(rows >= 1, "no runs in History")
    page.locator("#historyList [data-run]").first.click()
    page.wait_for_function("() => /adtte/.test(document.getElementById('historyDetail').textContent)")
    # Rows get a toggle only when their summary is cut off; a narrow window forces that.
    page.set_viewport_size({"width": 900, "height": 900})
    page.wait_for_timeout(500)
    long_rows = page.locator("#historyList .version-row.has-more").count()
    if long_rows:
        page.click("#btnHistoryExpandAll")
        check(page.locator("#historyList .version-row.is-open").count() == long_rows, "Expand all did not open the long rows")
        check(page.inner_text("#btnHistoryExpandAll") == "Collapse all", page.inner_text("#btnHistoryExpandAll"))
        page.click("#btnHistoryExpandAll")
        check(page.locator("#historyList .version-row.is-open").count() == 0, "Collapse all left rows open")
    e.notes.append(f"{rows} runs listed, {long_rows} long enough to expand at 900 px")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.click("#btnHistorySearch")
    page.fill("#historySearchInput", "adtte")
    page.wait_for_function("() => !window.BatchStudio.state.historySearching", timeout=15000)
    page.wait_for_timeout(300)
    check(page.locator("#historyList [data-run]:visible").count() >= 1, "search hid every run")
    page.fill("#historySearchInput", "no-such-program-xyz")
    page.wait_for_function("() => !window.BatchStudio.state.historySearching", timeout=15000)
    page.wait_for_timeout(300)
    check(page.locator("#historyList [data-run]:visible").count() == 0, "search for nothing still shows runs")
    page.fill("#historySearchInput", "")
    page.keyboard.press("Escape")
    with e.expect_api("GET", "/api/runs?", status=200):
        page.click("#btnHistoryScope")
        page.click('#historyScopeMenu [data-scope="all"]')
    page.wait_for_selector("#historyList [data-run]")
    page.click("#btnHistoryScope")
    page.click('#historyScopeMenu [data-scope="mine"]')
    page.wait_for_selector("#historyList [data-run]")
    path = e.download(lambda: page.click('[data-export-xlsx="history"]'))
    with zipfile.ZipFile(path) as z:
        check("xl/workbook.xml" in z.namelist(), "history export is not an .xlsx")


@test("T22", "Re-run failed and skipped from History", "E. Runs")
def t22(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.tab("history")
    page.wait_for_selector("#historyList [data-run]")
    failed = [r for r in e.runs(xyz)["runs"] if (r.get("summary") or {}).get("errors")]
    check(failed, "no failed run to re-run")
    page.click(f'#historyList [data-run="{failed[0]["runId"]}"]')
    page.wait_for_selector('#historyDetail [data-rerun="failed"]')
    with e.expect_api("POST", "/api/runs", status=201) as w:
        page.click('#historyDetail [data-rerun="failed"]')
    rec = e.wait_run(w.json()["runId"])
    names = [p["name"] for p in rec["programs"]]
    check(names == ["adtte.sas"], f"re-run ran {names}")
    e.wait_toast("Run finished")
    page.wait_for_timeout(2300)


@test("T23", "Run this program / Run from here", "E. Runs")
def t23(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.select_all()
    e.focus_row("adsl.sas")
    e.tab("program")
    rec = e.start_run_ui("#btnRunThis")
    check([p["name"] for p in rec["programs"]] == ["adsl.sas"], f"Run this ran {rec['programs']}")
    rec = e.start_run_ui("#btnRunFromHere")
    names = [p["name"] for p in rec["programs"]]
    check(names[0] == "adsl.sas" and set(names) == {"adsl.sas", "adae.sas", "adtte.sas", "t_ae.sas", "l_ae.sas"},
          f"Run from here ran {names}")
    e.tab("order")


@test("T24", "Parallel groups run with 4 workers", "E. Runs")
def t24(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.select_all()
    page.click('.bs-mode-seg [data-mode="waves"]')
    check(page.is_enabled("#optWorkers"), "workers list disabled in parallel mode")
    page.select_option("#optWorkers", "4")
    rec = e.start_run_ui("#btnRun")
    opts = rec.get("options", {})
    check(opts.get("executionMode") == "waves" and opts.get("maxWorkers") == 4, f"options {opts}")
    check(rec["summary"]["errors"] == 1 and len(rec["programs"]) == XYZ_PROGRAMS, f"summary {rec['summary']}")
    page.click('.bs-mode-seg [data-mode="sequential"]')
    check(page.is_disabled("#optWorkers"), "workers list enabled in sequential mode")


@test("T25", "Failure policies: skip dependents, stop, continue", "E. Runs")
def t25(e: E2E):
    xyz = e.paths["xyz"]
    adae = xyz / "pgm" / "adam" / "adae.sas"
    e.ensure_study(xyz)
    page = e.page
    set_fake_header(adae, "error=1")
    try:
        e.refresh()
        e.select_all()
        e.dependency_order()
        page.select_option("#optPolicy", "skip-dependents")
        st = program_statuses(e.start_run_ui())
        check(st["adae.sas"] == "Error", f"adae {st['adae.sas']}")
        check(st["l_ae.sas"] == "Skipped" and st["t_ae.sas"] == "Skipped", f"dependents {st}")
        check(st["adtte.sas"] == "Skipped", f"adtte {st['adtte.sas']}")
        check(st["ts.sas"] == "Ran", "independent program did not run")
        page.select_option("#optPolicy", "stop")
        rec = e.start_run_ui()
        st = program_statuses(rec)
        order = [p["name"] for p in rec["programs"]]
        after = order[order.index("adae.sas") + 1:]
        check(all(st[n] != "Ran" for n in after), f"stop policy still ran {[(n, st[n]) for n in after]}")
        page.select_option("#optPolicy", "continue")
        st = program_statuses(e.start_run_ui())
        check(st["l_ae.sas"] == "Ran" and st["t_ae.sas"] == "Ran", f"continue policy: {st}")
    finally:
        set_fake_header(adae, "")
        page.select_option("#optPolicy", "skip-dependents")
        e.refresh()


@test("T26", "Order-violation confirm when running", "E. Runs")
def t26(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.select_all()
    e.focus_row("adae.sas")
    for _ in range(6):
        if page.is_visible("#btnFixOrder"):
            break
        page.click("#btnUp")
    page.click("#btnRun")
    page.wait_for_selector("#confirmDialog[open]")
    check(page.inner_text("#confirmTitle") == "Order breaks dependencies", page.inner_text("#confirmTitle"))
    check("adae.sas reads data from" in page.inner_text("#confirmBody"), page.inner_text("#confirmBody"))
    page.click("#confirmDialog [data-close]")
    check(e.state("S.run && S.run.status === 'queued'") in (False, None), "Cancel still started a run")
    page.click("#btnRun")
    page.wait_for_selector("#confirmDialog[open]")
    with e.expect_api("POST", "/api/runs", status=201) as w:
        page.click("#confirmAlt")
    rec = e.wait_run(w.json()["runId"])
    names = [p["name"] for p in rec["programs"]]
    check(names.index("adsl.sas") < names.index("adae.sas"), f"Fix order ran {names}")
    e.wait_toast("Run finished")
    page.wait_for_timeout(2300)
    e.dependency_order()


@test("T27", "Cancel a running run", "E. Runs")
def t27(e: E2E):
    xyz = e.paths["xyz"]
    t_ae = xyz / "pgm" / "tlf" / "t_ae.sas"
    e.ensure_study(xyz)
    page = e.page
    set_fake_header(t_ae, "sleep=60")
    try:
        e.refresh()
        e.tab("order")
        page.click('.bs-select-links [data-select="none"]')
        page.check('#runTable [data-select="t_ae.sas"]')
        with e.expect_api("POST", "/api/runs", status=201) as w:
            page.click("#btnRun")
        run_id = w.json()["runId"]
        page.wait_for_selector("#btnCancelRun", state="visible")
        page.wait_for_function("() => window.BatchStudio.state.run && window.BatchStudio.state.run.status === 'running'",
                               timeout=30000)
        page.wait_for_timeout(1500)
        with e.expect_api("POST", "/cancel", status=200):
            page.click("#btnCancelRun")
            page.wait_for_selector("#confirmDialog[open]")
            page.click("#confirmOk")
        e.wait_toast("Cancelling")
        t0 = time.time()
        rec = e.wait_run(run_id, timeout=30)
        took = time.time() - t0
        check(rec["status"] == "cancelled", f"status {rec['status']}")
        check(program_statuses(rec)["t_ae.sas"] == "Cancelled", f"program {program_statuses(rec)}")
        check(took < 15, f"cancel took {took:.1f}s")
        e.notes.append(f"cancel finished in {took:.1f}s")
        page.wait_for_selector("#btnCancelRun", state="hidden", timeout=15000)
        status, _ = e.api("POST", f"api/runs/{run_id}x/cancel")
        check(status == 404, f"cancel of unknown run gave {status}")
    finally:
        set_fake_header(t_ae, "")


@test("T28", "Second run while one is active gives 409", "E. Runs")
def t28(e: E2E):
    xyz = e.paths["xyz"]
    t_ae = xyz / "pgm" / "tlf" / "t_ae.sas"
    e.ensure_study(xyz)
    page = e.page
    set_fake_header(t_ae, "sleep=60")
    run_id = None
    try:
        _, started = e.api("POST", "api/runs", {"root": str(xyz), "programs": ["t_ae.sas"], "orderMode": "dependency",
                                               "options": {"executionMode": "sequential"}}, expect=201)
        run_id = started["runId"]
        status, body = e.api("POST", "api/runs", {"root": str(xyz), "programs": ["ts.sas"], "orderMode": "dependency"})
        check(status == 409 and body.get("activeRunId") == run_id, f"second run: {status} {body}")
        e.select_all()
        page.click("#btnRun")
        e.wait_toast("already active")
        page.wait_for_function("id => window.BatchStudio.state.run && window.BatchStudio.state.run.runId === id",
                               arg=run_id, timeout=10000)
    finally:
        if run_id:
            e.api("POST", f"api/runs/{run_id}/cancel")
            e.wait_run(run_id, timeout=30)
        set_fake_header(t_ae, "")
    page.wait_for_selector("#btnCancelRun", state="hidden", timeout=15000)
    e.refresh()


# ===========================================================================
# F. Schedules
# ===========================================================================

def _open_new_schedule(e: E2E):
    e.page.click("#btnSchedule")
    e.page.wait_for_selector("#scheduleDialog[open]")


@test("T29", "Create and edit a schedule", "F. Schedules")
def t29(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    e.select_all()
    _open_new_schedule(e)
    check(page.inner_text("#scheduleDialogTitle") == "Schedule batch run", page.inner_text("#scheduleDialogTitle"))
    page.fill("#schName", "Nightly SDTM")
    page.click('.bs-sch-type [data-type="weekly"]')
    page.click('#schDays [data-day="Thu"]')
    page.fill("#schStart", "2099-01-01")
    page.fill("#schEnd", "2099-12-31")
    page.wait_for_timeout(200)
    summary = page.inner_text("#schSummary")
    check("Thu" in summary or "Thursday" in summary, f"summary {summary!r}")
    with e.expect_api("POST", "/api/schedules", status=200) as w:
        page.click('#scheduleForm button[type="submit"]')
    rec = w.json()
    check(rec["recurrence"]["type"] == "weekly" and "Thu" in rec["recurrence"]["daysOfWeek"], f"saved {rec['recurrence']}")
    check(rec["selection"]["programs"] and rec["enabled"], f"saved {rec['selection']}")
    e.wait_toast("Scheduled:")
    page.wait_for_selector(f'#scheduleList [data-schedule="{rec["id"]}"]')
    check(page.inner_text("#scheduleBadge") == "1", page.inner_text("#scheduleBadge"))
    page.click(f'#scheduleList [data-schedule="{rec["id"]}"] [data-sch="edit"]')
    page.wait_for_selector("#scheduleDialog[open]")
    check(page.inner_text("#scheduleDialogTitle") == "Edit schedule", "edit dialog title")
    check(page.input_value("#schName") == "Nightly SDTM", page.input_value("#schName"))
    page.fill("#schName", "Nightly SDTM v2")
    with e.expect_api("POST", "/api/schedules", status=200) as w2:
        page.click('#scheduleForm button[type="submit"]')
    check(w2.json()["id"] == rec["id"], "editing created a new schedule")
    _, listing = e.api("GET", f"api/schedules?root={_q(str(xyz))}", expect=200)
    check([s["name"] for s in listing["schedules"]] == ["Nightly SDTM v2"], f"schedules {listing['schedules']}")
    e.notes.append(f"next run: {listing['schedules'][0].get('nextRunAt')}")


@test("T30", "OS command dialog: Linux, Windows, Posit Connect", "F. Schedules")
def t30(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    page.wait_for_selector('#scheduleList [data-sch="edit"]')
    page.click('#scheduleList [data-sch="edit"]')
    page.wait_for_selector("#scheduleDialog[open]")
    page.click("#schOsCommand")
    page.wait_for_selector("#osDialog[open]")
    tabs = page.eval_on_selector_all("#osSeg [data-os]", "bs => bs.map(b => b.dataset.os)")
    check({"linux", "windows", "connect"} <= set(tabs), f"tabs {tabs}")
    texts = {}
    for os_name in ("linux", "windows", "connect"):
        with e.expect_api("GET", f"os-command?os={os_name}", status=200):
            page.click(f'#osSeg [data-os="{os_name}"]')
        page.wait_for_timeout(200)
        texts[os_name] = page.inner_text("#osCommand")
    cli = "bs_cli.R" if e.edition == "r" else "bs_cli.py"
    check(cli in texts["linux"] and "--schedule" in texts["linux"], texts["linux"])
    if e.edition == "r":
        check("schtasks" in texts["windows"].lower(), texts["windows"])
        check("source(" in texts["connect"] and "bs_cli_main" in texts["connect"], texts["connect"])
    else:
        check("schtasks" in texts["windows"].lower() or cli in texts["windows"], texts["windows"])
        check("bs_cli" in texts["connect"] and "import" in texts["connect"], texts["connect"])
    page.click('#osDialog button[type="submit"]')
    e.close_dialogs()


@test("T31", "Schedule: pause, resume, run now, remove", "F. Schedules")
def t31(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    page.wait_for_selector("#scheduleList [data-schedule]")
    sid = page.get_attribute("#scheduleList [data-schedule]", "data-schedule")
    with e.expect_api("POST", "/enable", status=200):
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="toggle"]')
    page.wait_for_selector(f'#scheduleList [data-schedule="{sid}"].is-paused')
    _, rec = e.api("GET", f"api/schedules/{sid}", expect=200)
    check(rec["enabled"] is False, "pause did not disable")
    page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="toggle"]')
    page.wait_for_selector(f'#scheduleList [data-schedule="{sid}"]:not(.is-paused)')
    with e.expect_api("POST", "/run-now", status=201) as w:
        page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="run"]')
    e.wait_toast("Scheduled run started")
    run = e.wait_run(w.json()["runId"])
    check(len(run["programs"]) == XYZ_PROGRAMS, f"scheduled run had {len(run['programs'])} programs")
    e.wait_toast("Run finished", timeout=60000)
    page.wait_for_timeout(2300)
    page.click(f'#scheduleList [data-schedule="{sid}"] [data-sch="edit"]')
    page.wait_for_selector("#scheduleDialog[open]")
    with e.expect_api("DELETE", f"/api/schedules/{sid}", status=200):
        page.click("#schRemove")
        page.wait_for_selector("#confirmDialog[open]")
        page.click("#confirmOk")
    e.wait_toast("Schedule removed")
    page.wait_for_function("() => document.getElementById('scheduleBadge').textContent === '0'")
    status, _ = e.api("GET", f"api/schedules/{sid}")
    check(status == 404, f"removed schedule still answers {status}")


# ===========================================================================
# G. More studies and languages
# ===========================================================================

@test("T32", "Refresh finds new and removed programs", "G. Studies and languages")
def t32(e: E2E):
    xyz = e.paths["xyz"]
    e.ensure_study(xyz)
    page = e.page
    new = xyz / "pgm" / "tlf" / "t_dm.sas"
    new.write_text("proc freq data=sdtm.dm; tables sex; run;\n", encoding="utf-8")
    try:
        e.clear_toast()
        with e.expect_api("POST", "/api/scan", status=200):
            page.click("#btnRefreshStudy")
        text = e.wait_toast("Refreshed")
        check(f"{XYZ_PROGRAMS + 1} programs" in text and "+1 new" in text, f"toast {text!r}")
        check("t_dm.sas" in e.table_order(), "new program not in the run table")
        change = e.state("S.byName['t_dm.sas'].change")
        if e.runs(xyz, 1)["runs"]:        # "new" is relative to the last run; none before any run
            check(change == "new", f"t_dm change badge is {change!r}")
        names = e.table_order()
        check(names.index("dm.sas") < names.index("t_dm.sas"), "new program not ordered after dm")
    finally:
        new.unlink()
    text = e.refresh()
    check(f"{XYZ_PROGRAMS} programs" in text and "1 removed" in text, f"toast {text!r}")


@test("T33", "Recent studies menu: open a second study, switch back", "G. Studies and languages")
def t33(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.open_study(e.paths["abc"])
    check(page.inner_text("#navLabel") == "abc202", page.inner_text("#navLabel"))
    check(len(e.table_order()) == 2, f"abc202 rows {e.table_order()}")
    with e.expect_api("GET", "/api/studies", status=200) as w:
        page.click("#btnStudyMenu")
    roots = [s["root"] for s in w.json()]
    check(str(e.paths["abc"]) in roots and str(e.paths["xyz"]) in roots, f"recent {roots}")
    page.wait_for_selector("#studyMenu:not([hidden])")
    with e.expect_api("POST", "/api/scan", status=200):
        page.click(f'#studyMenu [data-recent="{e.paths["xyz"]}"]')
    page.wait_for_function("r => window.BatchStudio.state.root === r", arg=str(e.paths["xyz"]))
    page.wait_for_function("() => document.getElementById('navLabel').textContent === 'XYZ-101 E2E'")


def _language_study(e: E2E, path, language, failing, ext):
    page = e.page
    page.goto(e.url + "?root=" + _q(str(path)))
    page.wait_for_function("r => window.BatchStudio.state.root === r", arg=str(path), timeout=30000)
    page.wait_for_timeout(500)
    e.menu("settings")
    page.wait_for_selector("#settingsDialog[open]")
    page.select_option("#setLanguage", language)
    with e.expect_api("POST", "/api/config/language", status=200) as w:
        page.click('#settingsForm button[type="submit"]')
    check(w.json()["language"] == language, f"language saved {w.json()}")
    e.wait_settings_saved()
    page.wait_for_function("() => document.querySelectorAll('#runTable tr.bs-row').length === 2", timeout=30000)
    names = e.table_order()
    check(names == [f"make_data.{ext}", f"summarise.{ext}"], f"{language} programs in order {names}")
    edges = e.state("S.plan.edges.map(x => x.producer + '>' + x.consumer)")
    e.notes.append(f"{language} edges: {edges}")
    e.select_all()
    rec = e.start_run_ui()
    st = program_statuses(rec)
    check(st[f"make_data.{ext}"] == "Ran" and st[failing] == "Error", f"{language} run {st}")
    check((path / "subjects.csv").is_file(), "first script did not write its output")
    with e.expect_api("GET", "/api/log?", status=200) as lw:
        page.click(f'#runTable [data-log="{failing}"]')
    page.wait_for_selector("#logView .log-line")
    body = page.inner_text("#logView")
    check("failed on purpose" in body, f"{language} log does not show the error")
    check(lw.json()["actionable"]["errors"] >= 1, f"{language} log errors {lw.json()['actionable']}")


@test("T34", "Python study: language, scan, run, traceback in the log", "G. Studies and languages")
def t34(e: E2E):
    _language_study(e, e.paths["py"], "python", "summarise.py", "py")


@test("T35", "R study: language, scan, run, error in the log", "G. Studies and languages")
def t35(e: E2E):
    _language_study(e, e.paths["r"], "r", "summarise.R", "R")


# ===========================================================================
# H. Usability
# ===========================================================================

@test("T36", "Keyboard shortcuts", "H. Usability")
def t36(e: E2E):
    e.goto("?root=" + _q(str(e.paths["xyz"])))
    e.page.wait_for_function("r => window.BatchStudio.state.root === r && !!window.BatchStudio.state.plan",
                             arg=str(e.paths["xyz"]), timeout=30000)
    e.page.wait_for_timeout(500)
    page = e.page
    e.select_all()
    e.focus_row("dm.sas")
    names = e.table_order()
    page.keyboard.press("ArrowDown")
    check(e.state("S.focus") == names[names.index("dm.sas") + 1], f"ArrowDown focus {e.state('S.focus')}")
    page.keyboard.press("ArrowUp")
    check(e.state("S.focus") == "dm.sas", "ArrowUp did not come back")
    page.keyboard.press("Space")
    check(e.state("S.selected['dm.sas']") is False, "Space did not untick")
    page.keyboard.press("Space")
    check(e.state("S.selected['dm.sas']") is True, "Space did not tick")
    page.keyboard.press("Alt+ArrowDown")
    check(e.state("S.mode") == "manual", "Alt+ArrowDown did not move the program")
    e.dependency_order()
    e.tab("program")
    page.wait_for_timeout(300)
    page.keyboard.press("Control+f")
    check(page.is_visible("#programSearch"), "Ctrl+F did not open program search")
    e.tab("log")
    page.keyboard.press("Control+f")
    e.tab("order")


@test("T37", "Dark theme and phone width", "H. Usability")
def t37(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    e.menu("settings")
    page.wait_for_selector("#settingsDialog[open]")
    page.select_option("#setTheme", "dark")
    page.click('#settingsForm button[type="submit"]')
    e.wait_settings_saved()
    check(page.get_attribute("html", "data-theme") == "dark", "dark theme not applied")
    e.tab("log")
    e.shot("T37-dark")
    page.set_viewport_size({"width": 375, "height": 800})
    page.wait_for_timeout(500)
    for tab in ("order", "log", "history"):
        e.tab(tab)
        page.wait_for_timeout(300)
        width = page.evaluate("document.documentElement.scrollWidth")
        check(width <= 375, f"{tab} tab scrolls sideways at 375 px ({width}px)")
    e.shot("T37-375")
    page.set_viewport_size({"width": 1440, "height": 900})
    e.menu("settings")
    page.wait_for_selector("#settingsDialog[open]")
    e.clear_toast()
    page.select_option("#setTheme", "light")
    page.click('#settingsForm button[type="submit"]')
    e.wait_settings_saved()
    check(page.get_attribute("html", "data-theme") == "light", "light theme not applied")


@test("T38", "Lost connection banner", "H. Usability")
def t38(e: E2E):
    e.ensure_study(e.paths["xyz"])
    page = e.page
    if e.edition == "python":
        page.route("**/api/**", lambda route: route.abort("connectionrefused"))
    try:
        if e.edition == "r":
            page.evaluate("() => window.Shiny.shinyapp.$socket.close()")
        else:
            page.click("#btnRefreshStudy")
        page.wait_for_selector("#banner:not([hidden])", timeout=10000)
        text = page.inner_text("#bannerText")
        check("lost its connection" in text, f"banner {text!r}")
        check(page.evaluate("window.BSBridge.state.disconnected") is True, "bridge not marked disconnected")
    finally:
        if e.edition == "python":
            page.unroute("**/api/**")
    page.reload()
    page.wait_for_function("() => window.BatchStudio.state.root", timeout=30000)


# ===========================================================================
# I. Shared-server security (each starts its own server)
# ===========================================================================

def _other_server(e: E2E, name, env=None, args=None, sample=False):
    srv = Server(name, e.server.data_dir.parent / f"data-{name}", e.server.log_path.parent, env=env, args=args,
                 edition=e.edition, r_app=e.server.r_app, sample=sample)
    try:
        srv.start()
    except Exception:
        srv.stop()
        raise
    return srv


@test("T39", "Server roots restrict browse and scan", "I. Shared-server security")
def t39(e: E2E):
    xyz = e.paths["xyz"]
    srv = _other_server(e, "roots", env={"BATCH_STUDIO_SAS_CMD": FAKE_SAS}, args=["--server-roots", str(xyz)])
    page = e.page.context.new_page()
    try:
        other = E2E(page, srv, e.paths, e.out)
        other.goto()
        page.wait_for_selector("#btnOpenStudyEmpty", state="visible")
        with other.expect_api("GET", "/api/browse") as w:
            page.click("#btnOpenStudyEmpty")
        browse = w.json()
        check(browse["path"] == str(xyz), f"browse started at {browse['path']}")
        check(browse["parent"] in ("", None), f"parent above the root: {browse['parent']!r}")
        resp = other.request("GET", "api/browse?path=" + _q(str(e.paths["studies"])))
        check(resp.status == 403, f"browse outside roots: {resp.status}")
        resp = other.request("POST", "api/scan", {"root": str(e.paths["abc"])})
        check(resp.status == 403, f"scan outside roots: {resp.status}")
        resp = other.request("GET", "api/log?path=" + _q("/etc/passwd"))
        check(resp.status == 403, f"log outside roots: {resp.status}")
        page.fill("#studyPath", str(e.paths["abc"]))
        page.dispatch_event("#studyPath", "change")
        page.wait_for_function("() => /not found/i.test(document.getElementById('studyBrowse').textContent)")
        page.fill("#studyPath", str(xyz))
        page.click('#studyForm button[type="submit"]')
        page.wait_for_function("() => document.querySelectorAll('#runTable tr.bs-row').length > 0", timeout=30000)
    finally:
        page.close()
        srv.stop()


@test("T40", "Users allowlist shows Access denied", "I. Shared-server security")
def t40(e: E2E):
    srv = _other_server(e, "users", env={"BATCH_STUDIO_USERS": "someone-else"})
    page = e.page.context.new_page()
    try:
        other = E2E(page, srv, e.paths, e.out)
        other.goto()
        page.wait_for_selector("#confirmDialog[open]", timeout=15000)
        check(page.inner_text("#confirmTitle") == "Access denied", page.inner_text("#confirmTitle"))
        check("not allowed" in page.inner_text("#confirmBody"), page.inner_text("#confirmBody"))
        resp = other.request("GET", "api/studies")
        check(resp.status == 403 and resp.json().get("accessDenied") is True, f"api/studies {resp.status}")
        page.click("#confirmOk")
        page.wait_for_function("() => /session has ended/i.test(document.body.textContent)")
    finally:
        page.close()
        srv.stop()


@test("T41", "Admins list: non-admin cannot save Settings", "I. Shared-server security")
def t41(e: E2E):
    srv = _other_server(e, "admins", env={"BATCH_STUDIO_ADMINS": "someone-else"})
    page = e.page.context.new_page()
    try:
        other = E2E(page, srv, e.paths, e.out)
        other.goto()
        page.wait_for_selector("#btnMainMenu")
        page.wait_for_timeout(500)
        page.click("#btnMainMenu")
        page.click('#mainMenu [data-action="settings"]')
        page.wait_for_selector("#settingsDialog[open]")
        check(page.is_visible("#settingsReadOnly"), "no read-only note for a non-admin")
        check(page.is_disabled("#setTimeout") and page.is_disabled("#setSas"), "a non-admin can edit Settings")
        resp = other.request("POST", "api/config/settings", {"timeoutMinutes": 5})
        check(resp.status == 403, f"non-admin save: {resp.status}")
        resp = other.request("GET", "api/config/settings")
        check(resp.status == 200, f"reading settings as non-admin: {resp.status}")
    finally:
        page.close()
        srv.stop()


# ===========================================================================
# J. Exit
# ===========================================================================

@test("T43", "First open shows the copy's own sample study", "J. First open")
def t43(e: E2E):
    srv = _other_server(e, "first-open", sample=True)
    try:
        page = e.page.context.browser.new_page()
        try:
            page.goto(srv.url)
            page.wait_for_selector("#folderPath:not([hidden])", timeout=20000)
            shown = page.inner_text("#folderPath")
            check(Path(shown).resolve() == (srv.app / "sample").resolve(), f"first open shows {shown!r}")
        finally:
            page.close()
    finally:
        srv.stop()


@test("T42", "Exit Batch Studio stops the server", "J. Exit")
def t42(e: E2E):
    page = e.page
    e.goto()
    page.wait_for_selector("#btnMainMenu")
    page.wait_for_timeout(300)
    e.menu("exit")
    page.wait_for_selector("#confirmDialog[open]")
    check(page.inner_text("#confirmTitle") == "Exit Batch Studio?", page.inner_text("#confirmTitle"))
    if e.edition == "r":
        page.click("#confirmOk")
        exit_reply = page.wait_for_function("() => window.__bsExited").json_value()
    else:
        with e.expect_api("POST", "/api/exit", status=200) as w:
            page.click("#confirmOk")
        exit_reply = w.json()
    check(exit_reply.get("stopped") is True, f"exit reply {exit_reply}")
    page.wait_for_function("() => /Batch Studio has stopped/.test(document.body.textContent)")
    deadline = time.time() + 15
    while time.time() < deadline and e.server.alive():
        time.sleep(0.2)
    check(not e.server.alive(), "server process still running 15 s after Exit")


# ===========================================================================
# Runner
# ===========================================================================

SETUP = ("T03", "T04")


def write_reports(out: Path, results, meta):
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": results}, indent=1), encoding="utf-8")
    passed = sum(r["status"] == "PASS" for r in results)
    failed = [r for r in results if r["status"] == "FAIL"]
    edition = "R Shiny" if meta["edition"] == "r" else "Python"
    lines = [
        f"# Batch Studio {edition} edition end-to-end test results", "",
        f"- **When:** {meta['started']} (took {meta['seconds']:.0f} s)",
        f"- **Where:** {meta['platform']}, Python {meta['python']}, Chromium via Playwright {meta['playwright']}",
        f"- **App:** Batch Studio {meta.get('version', '?')}, {edition} edition, fake SAS (`tests/fixtures/fake_sas.py`)",
        f"- **Result: {passed} passed, {len(failed)} failed, {len(results)} total**", "",
        "| # | Test | Result | Time | Detail |", "|---|---|---|---|---|",
    ]
    phase = None
    for r in results:
        if r["phase"] != phase:
            phase = r["phase"]
            lines.append(f"| | **{phase}** | | | |")
        detail = r["error"] if r["status"] == "FAIL" else "; ".join(r["notes"])
        detail = detail.replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {r['id']} | {r['title']} | {'✅ PASS' if r['status'] == 'PASS' else '❌ FAIL'} | "
                     f"{r['seconds']:.1f} s | {detail} |")
    if failed:
        lines += ["", "## Failures", ""]
        for r in failed:
            lines += [f"### {r['id']} {r['title']}", "", "```", r["error"], "```", "",
                      f"Screenshot: `{r.get('shot') or '-'}`", ""]
    (out / "TEST_RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the Batch Studio browser tests.")
    parser.add_argument("--edition", choices=("python", "r"), default="python")
    parser.add_argument("--r-app", type=Path, default=APP.parent / "r")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--coverage", action="store_true")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("tests", metavar="Tnn", nargs="*")
    args = parser.parse_intermixed_args(argv)
    if args.edition == "r" and args.coverage:
        parser.error("--coverage is available only with --edition python")
    r_app = args.r_app.expanduser().resolve()
    if args.edition == "r" and not (r_app / "run_batch_studio.R").is_file():
        parser.error(f"run_batch_studio.R was not found in {r_app}")
    if args.edition == "r" and not find_rscript():
        print("Skipping the R edition because Rscript was not found. Set BATCH_STUDIO_RSCRIPT to its path.")
        return 0
    wanted = {name for name in args.tests if re.match(r"^T\d\d[a-z]?$", name)}
    selected = TESTS if not wanted else [t for t in TESTS if t["id"] in wanted | set(SETUP)]

    from playwright.sync_api import sync_playwright
    import importlib.metadata as md
    results = []
    out = Path(__file__).resolve().parent / "results"
    with sync_playwright() as pw, ExitStack() as resources:
        browser = launch_browser(pw.chromium, headless=not args.headed)
        resources.callback(browser.close)
        for sub in ("shots", "downloads"):
            d = out / sub
            if d.exists():
                for f in d.iterdir():
                    f.unlink()
        out.mkdir(exist_ok=True)
        base = new_temp_base()
        if args.edition == "r":
            base = base.resolve()  # Shiny reports canonical paths for the test studies.
        if not args.keep:
            resources.callback(cleanup, base)
        paths = build_workspace(base)
        cov_rc = base / "coveragerc" if args.coverage else None
        server = Server("main", base / "data", out, coverage_rc=cov_rc, edition=args.edition, r_app=r_app)
        if cov_rc:
            cov_rc.write_text(f"[run]\nparallel = True\nconcurrency = thread\nsource = {server.app}/batchstudio,{server.app}\n"
                              f"omit = {server.app}/tests/*\n  {server.app}/tools/*\ndata_file = {out}/.coverage\n", encoding="utf-8")
            for f in out.glob(".coverage*"):
                f.unlink()
            import coverage_report
            coverage_report.install_hook()
            resources.callback(coverage_report.remove_hook)
        resources.callback(server.stop)
        server.start()
        meta = {"started": datetime.now().strftime("%Y-%m-%d %H:%M"), "platform": platform.platform(),
                "python": platform.python_version(), "playwright": md.version("playwright"),
                "url": server.url, "edition": args.edition}
        t_start = time.time()
        context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=server.url.rstrip("/"))
        page = context.new_page()
        page.set_default_timeout(20000)
        e = E2E(page, server, paths, out)
        page.on("pageerror", lambda err: e.page_errors.append(str(err)))
        try:
            if e.edition == "r":
                e.goto()
            _, v = e.api("GET", "api/version")
            meta["version"] = v.get("version")
        except Exception:  # noqa: BLE001
            pass
        for t in selected:
            e.page_errors.clear()
            e.notes = []
            t0 = time.time()
            rec = {"id": t["id"], "title": t["title"], "phase": t["phase"], "status": "PASS", "error": "",
                   "notes": [], "seconds": 0.0}
            try:
                t["fn"](e)
                if e.page_errors:
                    raise Failure("JavaScript error on the page: " + e.page_errors[0])
            except Exception as exc:  # noqa: BLE001
                rec["status"] = "FAIL"
                first = str(exc).strip().split("\n")[0] if str(exc).strip() else ""
                rec["error"] = f"{type(exc).__name__}: {first}"
                rec["traceback"] = traceback.format_exc()
                rec["serverLog"] = server.log_tail()
                shot = e.shot(t["id"])
                rec["shot"] = f"shots/{t['id']}.png" if shot else None
                e.close_dialogs()
                if t["id"] != "T42" and not server.alive():
                    server.start()
            rec["notes"] = list(e.notes)
            rec["seconds"] = time.time() - t0
            results.append(rec)
            mark = "PASS" if rec["status"] == "PASS" else "FAIL"
            print(f"{mark}  {t['id']}  {t['title']}  ({rec['seconds']:.1f}s)  {rec['error']}", flush=True)
        meta["seconds"] = time.time() - t_start
        write_reports(out, results, meta)
        if args.coverage:
            server.stop()
            coverage_report.write(out, server.app)
    failed = sum(r["status"] == "FAIL" for r in results)
    print(f"\n{len(results) - failed} passed, {failed} failed. Report: {out / 'TEST_RESULTS.md'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
