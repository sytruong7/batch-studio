#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Browser walkthrough for Batch Studio (checks that both editions show the same GUI).

    python3 tools/ui_walkthrough.py --url http://localhost:8851/ --root /tmp/e2e/xyz101 --out shots/r
    python3 tools/ui_walkthrough.py --url http://localhost:8852/ --root /tmp/e2e-py/xyz101 --out shots/py
    python3 tools/ui_walkthrough.py --compare shots/py/result.json shots/r/result.json

Every section is independent: a selector that no longer matches the UI records
an "errorN" step instead of ending the walkthrough, so both editions are still
compared section by section.

Runs the same steps against either edition on a study built with the fake SAS
(adtte.sas failing) and records the texts the plan asserts plus a screenshot
per step. --compare diffs two result.json files (run ids, times and paths are
normalised). Needs Playwright for Python and Chromium.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def normalise(text: str, root: str) -> str:
    text = text.replace(root, "<root>")
    text = re.sub(r"r-\d{8}-\d{6}-[0-9a-f]{4}", "<run>", text)
    text = re.sub(r"s-[0-9a-f]{8}", "<sched>", text)
    text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:?\d{2})?", "<ts>", text)
    text = re.sub(r"\b\d{1,2}:\d{2}(:\d{2})?\s?(AM|PM)?\b", "<time>", text)
    text = re.sub(r"\d+(\.\d+)? ?s(econds)?\b", "<secs>", text)
    return text


def walkthrough(url: str, root: str, out: Path) -> dict:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    result: dict = {"url": url, "steps": {}, "console": []}
    steps = result["steps"]

    def shot(page, name):
        page.screenshot(path=str(out / f"{name}.png"), full_page=False)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = context.new_page()
        page.on("console", lambda m: result["console"].append(f"{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: result["console"].append(f"pageerror: {e}"))

        def run_section(num, fn):
            # Each section is independent: a stale selector records an error
            # (in both editions alike) instead of ending the walkthrough.
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                steps[f"error{num}"] = type(exc).__name__ + ": " + str(exc).split("\n")[0]
                try:
                    page.keyboard.press("Escape")
                    page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
                except Exception:  # noqa: BLE001
                    pass

        # 1. Run Order
        def section_1():

            page.goto(f"{url}?root={root}")
            page.wait_for_selector("#runTable tr.bs-row", timeout=60000)
            page.wait_for_timeout(500)
            steps["rows"] = page.locator("#runTable tr.bs-row").count()
            steps["classHeaders"] = page.locator("#runTable tr.bs-class-row").count()
            steps["order"] = page.eval_on_selector_all("#runTable tr.bs-row", "rs => rs.map(r => r.dataset.name)")
            steps["selection"] = page.inner_text("#selectionCount")
            steps["navLabel"] = page.inner_text("#navLabel")
            steps["statPrograms"] = page.inner_text("#statPrograms")
            steps["statStale"] = page.inner_text("#statStale")
            steps["chips"] = page.inner_text("#classChips")
            shot(page, "01-run-order")
        run_section("1", section_1)

        # 2. Violation and Fix order (manual mode, adae moved above adsl)
        def section_2():

            page.wait_for_timeout(400)
            page.click('#runTable tr.bs-row[data-name="adae.sas"] td.c-order')
            page.click("#btnUp")
            page.wait_for_timeout(400)
            steps["violation"] = page.inner_text("#orderNotices")
            steps["fixVisible"] = page.is_visible("#btnFixOrder")
            shot(page, "02-violation")
            if steps["fixVisible"]:
                page.click("#btnFixOrder")
                page.wait_for_timeout(400)
            steps["afterFix"] = page.inner_text("#orderNotices")
            page.click("#btnOrderMode")
            page.click('[data-order="dependency"]')
            page.wait_for_timeout(400)
        run_section("2", section_2)

        # 3. Run in parallel by wave, 4 workers
        def section_3():

            page.click('.bs-mode-seg [data-mode="waves"]')
            page.select_option("#optWorkers", "4")
            page.click("#btnRun")
            page.wait_for_function("document.getElementById('toast').textContent.indexOf('Run finished') >= 0",
                                   timeout=120000)
            steps["toast"] = page.inner_text("#toast")
            page.wait_for_timeout(1500)
            steps["runState"] = page.inner_text("#runState")
            steps["statFailed"] = page.inner_text("#statFailed")
            steps["lastRun"] = page.inner_text("#lastRunCard")
            shot(page, "03-finished")
        run_section("3", section_3)

        # 4. Log at the first error (adtte)
        def section_4():

            page.click('#runTable tr.bs-row[data-name="adtte.sas"] td.c-order')
            page.click('#tabs [data-tab="log"]')
            page.wait_for_timeout(1500)
            steps["logSummary"] = page.inner_text("#logPanel")
            page.wait_for_selector("#logView .log-line", timeout=10000)
            page.wait_for_timeout(800)
            page.keyboard.press("F8")
            page.wait_for_timeout(300)
            steps["logCounts"] = page.inner_text("#logCounts")
            steps["errorCounter"] = page.inner_text('#logNav [data-kind="error"] .bs-counter')
            steps["issues"] = page.inner_text("#issuesCard")
            page.click("#btnLogSearch")
            page.fill("#logSearchInput", "NOTE")
            page.wait_for_timeout(400)
            steps["logSearch"] = page.inner_text("#logSearchCounter")
            shot(page, "04-log")
            page.click('[data-lsearch="close"]')
        run_section("4", section_4)

        # 5. Program, split with the log
        def section_5():

            page.click('#tabs [data-tab="order"]')
            page.click('#runTable [data-open="adsl.sas"]')
            page.wait_for_timeout(800)
            steps["programStatus"] = page.inner_text("#programStatus")
            steps["programMarkers"] = page.locator("#programView .bs-io, #programView [data-io]").count()
            page.click("#btnSplit")
            page.wait_for_timeout(800)
            shot(page, "05-program-split")
            page.click("#btnSplit")
        run_section("5", section_5)

        # 6. Dependency graph
        def section_6():

            page.click('#tabs [data-tab="deps"]')
            page.wait_for_selector("#graphWrap svg", timeout=30000)
            steps["graphNodes"] = page.locator("#graphWrap svg g.bs-node, #graphWrap svg .bs-node").count()
            shot(page, "06-graph")
        run_section("6", section_6)

        # 7. History
        def section_7():

            page.click('#tabs [data-tab="history"]')
            page.wait_for_timeout(800)
            steps["historyItems"] = page.locator("#historyList [data-run], #historyList .history-item, #historyList li").count()
            shot(page, "07-history")
            page.click('#tabs [data-tab="order"]')
        run_section("7", section_7)

        # 8. Schedule dialog, save, OS command (and the Connect tab in the R edition)
        def section_8():

            page.click("#btnNewSchedule")
            page.wait_for_selector("#scheduleDialog[open]")
            page.fill("#schName", "Nightly SDTM")
            page.click('.bs-sch-type [data-type="weekly"]')
            page.click('#schDays [data-day="Thu"]')
            page.fill("#schStart", "2099-01-01")
            page.fill("#schEnd", "2099-12-31")
            page.wait_for_timeout(300)
            steps["scheduleSummary"] = page.inner_text("#schSummary")
            shot(page, "08-schedule-dialog")
            page.click('#scheduleForm button[type="submit"]')
            page.wait_for_timeout(1200)
            steps["scheduleCard"] = page.inner_text("#scheduleCard")
            page.click('#scheduleList [data-sch="edit"]')
            page.wait_for_selector("#scheduleDialog[open]")
            page.click("#schOsCommand")
            page.wait_for_selector("#osDialog[open]")
            page.click('#osSeg [data-os="linux"]')
            page.wait_for_timeout(600)
            steps["osTabs"] = page.eval_on_selector_all("#osSeg [data-os]", "bs => bs.map(b => b.dataset.os)")
            steps["osLinux"] = page.inner_text("#osCommand")
            if page.locator('#osSeg [data-os="connect"]').count():
                page.click('#osSeg [data-os="connect"]')
                page.wait_for_timeout(600)
                steps["osConnect"] = page.inner_text("#osCommand")
            shot(page, "09-os-command")
            page.click('#osDialog button[type="submit"]')
            page.wait_for_timeout(300)
            if page.is_visible("#scheduleDialog"):
                page.click('#scheduleDialog [data-close]')
        run_section("8", section_8)

        # 9. Settings and About
        def section_9():

            page.click("#btnMainMenu")
            page.click('#mainMenu [data-action="settings"]')
            page.wait_for_selector("#settingsDialog[open]")
            page.wait_for_timeout(400)
            steps["settingsSas"] = page.input_value("#setSas")
            shot(page, "10-settings")
            page.click('#settingsDialog [data-close]') if page.locator('#settingsDialog [data-close]').count() else page.keyboard.press("Escape")
            page.click("#btnAbout")
            page.wait_for_selector("#aboutDialog[open]")
            page.wait_for_timeout(400)
            steps["aboutVersion"] = page.inner_text("#aboutVersion")
            page.click("#aboutDialog .about-ok")
        run_section("9", section_9)

        # 10. Save the server-specific run script in the study folder.
        def section_10():

            page.click("#btnMainMenu")
            label = page.inner_text('#saveScriptLabel')
            name = "batchsubmit.bat" if ".bat" in label else "batchsubmit.sh"
            page.click('#mainMenu [data-action="save-script"]')
            page.wait_for_function("document.querySelector('#toast').textContent.startsWith('Saved ')")
            script = (Path(root) / name).read_text(encoding="utf-8")
            steps["exportName"] = name
            steps["exportSysin"] = script.count("-sysin")
        run_section("10", section_10)

        # 11. Dark theme log and a 375 px phone width
        def section_11():

            page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
            page.click('#tabs [data-tab="log"]')
            page.wait_for_timeout(500)
            shot(page, "11-log-dark")
            page.set_viewport_size({"width": 375, "height": 800})
            page.wait_for_timeout(500)
            steps["scrollWidth375"] = page.evaluate("document.documentElement.scrollWidth")
            shot(page, "12-375")
        run_section("11", section_11)
        browser.close()

    result["console"] = [c for c in result["console"] if "fonts.g" not in c and "ERR_TUNNEL" not in c
                         and "ERR_INTERNET_DISCONNECTED" not in c and "ERR_NAME_NOT_RESOLVED" not in c]
    for k, v in list(steps.items()):
        if isinstance(v, str):
            steps[k] = normalise(v, root)
        elif isinstance(v, list):
            steps[k] = [normalise(x, root) if isinstance(x, str) else x for x in v]
    (out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def compare(a_path: str, b_path: str) -> int:
    a = json.loads(Path(a_path).read_text())["steps"]
    b = json.loads(Path(b_path).read_text())["steps"]
    bad = 0
    for key in sorted(set(a) | set(b)):
        va, vb = a.get(key), b.get(key)
        # The OS commands name each edition's own interpreter and CLI, and the
        # SAS command is each server's own setting: these differ by design.
        if key in ("osLinux", "osConnect", "aboutVersion", "settingsSas"):
            continue                     # the command line and the SAS command differ by design
        if va != vb:
            bad += 1
            print(f"DIFF {key}:\n  python: {va!r}\n  r:      {vb!r}")
    print("identical" if not bad else f"{bad} difference(s)")
    return 1 if bad else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url")
    p.add_argument("--root")
    p.add_argument("--out", default="ui-shots")
    p.add_argument("--compare", nargs=2)
    args = p.parse_args(argv)
    if args.compare:
        return compare(*args.compare)
    res = walkthrough(args.url, args.root, Path(args.out))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
