# Batch Studio Python edition: end-to-end test plan

This plan checks every user-facing function of the Python edition in a real browser (Playwright with Chromium). Each test drives the UI the way a person would and also checks the API reply that the action triggers.

It complements, and does not replace, the unit and parity suites (`tools/run_tests.py`, `tools/run_js_tests.py`). Those prove the engine matches the R edition. This plan proves the assembled app works end to end.

## 1. Review: what "a function" is here

The app has five layers. Every row in section 3 exercises all of them for one feature.

| Layer | Files | What the review covered |
|---|---|---|
| UI | `www/index.html`, `www/js/bs-*.js` | Every button, menu item, dialog, tab, filter and keyboard shortcut bound in `bs-app.js` `bind()`, plus the bridge's Exit, offline and access-denied handling |
| Transport | `batchstudio/web.py`, `www/js/bs-py-bridge.js` | Static files, `/api/*`, scan progress (`X-BS-Scan-Id`), `POST /api/exit` |
| API | `batchstudio/api.py` | All 33 routes in `route()`, `route_runs()`, `route_schedules()` and `route_config()` |
| Engine | `study`, `store`, `classify`, `sasdeps`, `codeio`, `saslog`, `runner`, `runfiles`, `worker`, `procs`, `scheduler`, `config`, `util`, `jsonio` | 376 Python functions in all. The run records which of them the browser tests reach (section 5). |
| Launch | `run_batch_studio.py`, `wsgi.py` | Port choice, data folder, server roots, user and admin lists, exit |

**Features with no UI.** These are tested through the API from the same browser session:

- `POST /api/config/classes`
- `GET /api/runs/{id}/progress`
- `POST /api/export/script`
- the 409 reply when a second run starts while one is active

**Out of scope for the browser.** The command line (`bs_cli.py`) and the scheduler firing at a clock time are covered by `tests/test_cli.py` and `tests/test_scheduler.py`. The browser tests use "Run now" for schedules.

## 2. Test environment

- **Machine.** Windows, macOS or Linux with Python 3 and Playwright for Python. The harness tries its default Chromium, then Microsoft Edge, then Google Chrome.
- **R edition.** Set `BATCH_STUDIO_RSCRIPT` to the full path if needed. The harness checks that setting first, then PATH, then standard Windows R installation folders.
- **App.** `run_batch_studio.py --no-open --port P --data-dir <temp>`, started fresh by the harness. It can optionally run under `coverage` (`--coverage`).
- **Isolation.** Each server runs from a temporary app copy. T43 includes the bundled sample in its copy, and the walkthrough opens a separate temporary study.
- **SAS.** `tests/fixtures/fake_sas.py`, entered as the SAS command in Settings (T03) rather than through `BATCH_STUDIO_SAS_CMD`, so Settings itself is tested.
- **SAS study.** Synthetic XYZ-101 from `tests/fixtures/sample_study.py`, plus:
  - `adtte.sas` fails (`/* fake: error=1 */`);
  - `t_ae.sas` sleeps for the cancel test;
  - a second study, `abc202`, for the recent-studies menu.
- **R and Python studies.** Small two-script studies; one script fails.
- **Separate servers.** T39–T41 start their own servers with `BATCH_STUDIO_SERVER_ROOTS`, `BATCH_STUDIO_USERS` and `BATCH_STUDIO_ADMINS`.
- **Exit test.** T42 runs last because it stops the server.

## 3. Tests, in run order

The order follows dependencies: nothing can be run before Settings has a SAS command and a study is open; logs and history need a finished run; and so on. A test that fails does not stop the ones after it. Each later test re-creates the state it needs when it can.

| # | Test | UI steps | API checked | Main Python functions |
|---|---|---|---|---|
| **A** | **Start-up** | | | |
| T01 | Server starts and serves the UI | load `/`; no console errors; Exit item and menu icons added by the bridge | `GET /`, `/api/whoami`, `/api/version`, `/api/studies` | `run_batch_studio.main`, `web.make_app`, `web._static`, `api.version_payload`, `study.whoami`, `store.recent_studies` |
| T02 | Empty state, About and Release notes | empty state shown; About shows version and build; Release notes renders CHANGELOG | `GET /api/release-notes` | `api.route` (lock-free routes) |
| **B** | **Configuration** | | | |
| T03 | Settings | open ⋯ → Settings; detected R/Python shown; set SAS command, options, setup names and timeout; Save; reopen to see them kept | `GET/POST /api/config/settings` | `store.load_settings`, `store.save_settings`, `config.r_info`, `config.python_info` |
| **C** | **Study** | | | |
| T04 | Open a study | Open study; type the path (the list completes against the parent folder); give a batch name; Enter; progress shown; rail fills | `GET /api/browse`, `POST /api/scan`, `GET /api/scan-progress`, `POST /api/plan` | `study.browse`, `study.scan_payload`, `sasdeps.*` (listing, parse, graph, plan), `classify.*` |
| T04b | Browse by clicking folders | click `..` and sub-folders in the list; then type a folder and click a sub-folder with a human-speed click (120 ms) | `GET /api/browse` | `study.browse` |
| T04c | Type a path, click Open study | type a path, then click **Open study** with a human-speed click | `POST /api/scan` | `study.scan_payload` |
| T05 | Run Order table in dependency order | 10 programs; each class has a header; every program follows the programs it reads | `POST /api/plan` | `sasdeps.plan`, `study.make_plan` |
| T06 | Rail: filter, class chips, groups, subfolders | type in filter; turn a chip off/on; collapse a group; toggle subfolders | – | (UI only) |
| T07 | Selection | None / All; tick a program and its dependents are selected too; header select-all | – | (UI only) |
| T08 | Manual order and Fix order | move a program up past what it reads; a violation notice appears; Fix order clears it; back to dependency order | – | (UI only; plan edges from T05) |
| T09 | Order modes | Alphabetical; Modified + New selects changed programs and their dependents | – | (UI only) |
| **D** | **Inspect** | | | |
| T09b | Drag a program | Alphabetical order; drag the fourth row to the top | client only | `RL.moveTo` |
| T10 | Program tab | open a program; I/O markers; search in program; jump to producer; expand | `GET /api/program` | `study.program_io`, `codeio.parse_code_io` |
| T11 | Dependencies tab | list view and search; graph view nodes; datasets toggle; selected-only; focus a node; fit | – | (UI; plan edges) |
| T12 | Export dependencies PDF | ⋯ → Export dependencies (PDF) downloads a valid PDF | `GET /api/program-info` | `study.study` |
| T13 | Domain order | ⋯ → Domain order; invalid JSON shows an error; valid JSON saves and the study refreshes | `GET/POST /api/config/domain-order` | `classify.normalize_domain_order`, `study.domain_order` |
| T14 | Program class override (API) | set a class and clear it | `POST /api/config/classes` | `store.write_json`, `classify` |
| T15 | Copy plan | ⋯ → Copy plan puts the plan JSON on the clipboard | – | (UI) |
| **E** | **Runs** | | | |
| T16 | Run script | ⋯ → Save run script writes `batchsubmit.sh` with one `-sysin` per program; Open run script restores that selection; export endpoint | `POST/GET /api/run-script`, `POST /api/export/script` | `api.run_script_export`, `runner.parse_run_script` |
| T17 | Sequential run with a failure | Run all; toast "Run finished"; `adtte` failed; its dependents skipped; last-run card and failed count | `POST /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/progress` | `runner.start_run`, `worker.*`, `procs.spawn_detached`, `runfiles.*`, `saslog.load` |
| T18 | Log tab | open the failed log; counts; F8 jumps to the error; search with case and regex; Only issues; line link | `GET /api/log` | `saslog.load`, `saslog.parse_log` |
| T19 | Log Excel export | Excel button downloads a valid .xlsx | – | (UI) |
| T20 | Issues card and split view | issues card lists the error; clicking it opens the log line; program + log split view | `GET /api/log` | `saslog.*` |
| T21 | History tab | runs listed; select a run for detail; expand all; search; scope Current user / All users; Excel export | `GET /api/runs?root=` | `runner.run_list`, `runner.run_get` |
| T22 | Re-run failed from History | "Re-run failed and skipped" starts a run of just those programs | `POST /api/runs` | `runner.start_run` |
| T23 | Run this / Run from here | Program tab buttons run one program, then it and everything downstream | `POST /api/runs` | `runner.start_run` |
| T24 | Parallel groups run | Parallel Group with 4 workers; run finishes | `POST /api/runs` (`executionMode: waves`) | `worker` wave scheduling |
| T25 | Failure policies | Stop halts after the failure; Continue runs the rest | `POST /api/runs` | `worker` policy handling |
| T26 | Order-violation confirm on Run | manual order that breaks a dependency, then Run, shows "Order breaks dependencies"; Fix order runs in fixed order | `POST /api/runs` | `runner.start_run` violation check |
| T27 | Cancel a run | start a run with a slow program; Cancel and confirm; record ends "cancelled"; programs not run are marked | `POST /api/runs/{id}/cancel` | `runner.run_cancel`, `procs` tree kill |
| T28 | Second run while one is active | API returns 409 with `activeRunId`; UI attaches to the active run | `POST /api/runs` → 409 | `runfiles` active lock |
| **F** | **Schedules** | | | |
| T29 | Create and edit a schedule | Schedule dialog: weekly, days, dates; summary text; Save; card shown; Edit keeps the values | `POST /api/schedules`, `GET /api/schedules?root=` | `scheduler.save`, `scheduler.list_schedules`, `scheduler.summary_text`, `scheduler.next_due` |
| T30 | OS command dialog | Linux, Windows and Posit Connect tabs show commands | `GET /api/schedules/{id}/os-command` | `scheduler.os_command` |
| T31 | Pause, Run now, Remove | Pause/Resume toggles; Run now starts a run; Remove deletes the schedule | `POST …/enable`, `POST …/run-now`, `DELETE /api/schedules/{id}` | `scheduler.set_enabled`, `study.scheduled_start`, `scheduler.delete` |
| **G** | **More studies and languages** | | | |
| T32 | Refresh finds new and changed programs | add a program on disk; Refresh; it appears and counts as new | `POST /api/scan` | `study.scan_payload` caches |
| T33 | Recent studies menu | open a second study; the study menu lists both; switch back | `GET /api/studies` | `store.recent_studies` |
| T34 | Python study | set study language to Python in Settings; scan; run; one script fails; log shows the traceback | `POST /api/config/language`, run endpoints | `store.save_study_language`, `worker` (Python), `saslog` console logs |
| T35 | R study | same with R (Rscript) | same | same (R) |
| **H** | **Usability** | | | |
| T36 | Keyboard shortcuts | ↑/↓ moves focus; Space toggles; Alt+↑ moves in manual order; Ctrl+F opens program search | – | (UI) |
| T37 | Dark theme and phone width | Settings → Theme Dark applies; at 375 px nothing scrolls sideways | – | (UI) |
| T38 | Lost connection banner | with the browser offline, an action shows the "lost its connection" banner | – | `bs-py-bridge.js` |
| **I** | **Shared-server security** (separate servers) | | | |
| T39 | Server roots | browse starts at the first root; a folder outside the roots is refused (403) | `GET /api/browse`, `POST /api/scan` | `study.require_server_root` |
| T40 | Users allowlist | a user not on the list sees the "Access denied" dialog | any API → 403 `accessDenied` | `api.is_allowed_user` |
| T41 | Admins list | a non-admin sees Settings read-only, and the server refuses a save | `POST /api/config/settings` → 403 | `api.is_admin` |
| **J** | **First open and exit** | | | |
| T43 | First open shows the copy's own sample study | open a fresh browser on a separate server with its bundled sample and verify the displayed path | startup version and scan | `api.sample_root` |
| T42 | Exit Batch Studio | ⋯ → Exit Batch Studio → Exit; page shows "Batch Studio has stopped"; the server process ends | `POST /api/exit` | `web._exit` |

## 4. Pass and fail rules

- **Pass.** Every assertion in the test holds, and the API replies have the expected status.
- **Fail.** Any assertion fails, an expected element never appears (timeout), or the page throws a JavaScript error.

The harness records the following for each test:

- the first failing assertion;
- a screenshot (`results/shots/Tnn.png`);
- the app's server log tail.

Before a failure is reported, it is re-checked by hand. A wrong selector in the test is a test bug: fix it and re-run. Only app behaviour that is wrong counts as a failure.

Report each confirmed failure as a GitHub issue with the symptom, the reproduction, the root cause (file and line) if known, and the test that shows it.

## 5. Function coverage

With `--coverage` the server and its run workers run under `coverage.py`. `results/FUNCTION_COVERAGE.md` then lists every Python function and whether the browser tests reached it. Functions not reached are mostly CLI-only, Windows-only or error paths; the unit suites cover those.

## 6. How to run

```bash
pip install playwright coverage && python3 -m playwright install chromium   # once
python3 tests/e2e/run_e2e.py                 # all tests, results in tests/e2e/results/
python3 tests/e2e/run_e2e.py T17 T18         # some tests (earlier set-up steps run as needed)
python3 tests/e2e/run_e2e.py --coverage      # also write FUNCTION_COVERAGE.md
python3 tests/e2e/run_e2e.py --headed        # watch it (needs a display)
```

The run writes `results/TEST_RESULTS.md` (pass/fail table) and `results/results.json`.
