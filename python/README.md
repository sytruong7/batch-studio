# Batch Studio — Python edition

The Python edition of Batch Studio (Beta 0.3.1). It orders, runs, schedules and inspects batches of SAS, R and Python programs, with the same screens, controls, API replies, files, CLI commands and exit codes as the R Shiny edition in `../r`.

- **Same browser app.** `www/` is the R edition's, byte for byte, except three `index.html` head lines and one script: `js/bs-py-bridge.js` replaces `js/bs-shiny-bridge.js`. `tools/check_www_parity.py` enforces this against the R edition's manifest.
- **Same answers.** Every `/api/*` route is answered in Python. Recorded goldens from the R edition (`tests/parity/`) prove the replies match, route by route, and a differential corpus proves the parsers match R's output on thousands of generated inputs.
- **Same files.** Both editions share `settings.json`, `studies.json`, `runs/`, `schedules/` and `<study>/.batchstudio/`. A team can switch editions, or run both at once, on one data folder: one active run per study and one firing per schedule hold across editions.
- **Standard library only.** Python 3.9 or later; no packages to install. Node.js is needed for the JS tests only, and R only for the parity tools.

The architecture is in [`docs/00-overview.md`](docs/00-overview.md), and server setup is in [`docs/deployment.md`](docs/deployment.md).

## Start it

```sh
python3 tools/check_env.py                       # what is installed, what is missing
python3 run_batch_studio.py                      # first free port 8840-8859, opens the browser
python3 run_batch_studio.py --port 8850 --no-open
python3 run_batch_studio.py --root /studies/xyz101   # pre-allow a study folder; repeatable
python3 run_batch_studio.py --server-roots /studies:/shared   # only these folders (shared servers)
python3 run_batch_studio.py --data-dir D:/bs_data --no-scheduler
```

On Windows use `py -3` or the full path to `python.exe`. The app opens at the same address and port range as the R edition, so the browser keeps your theme. Each copy opens its own `sample/` folder the first time and its own last study after that. `python3 batch_studio.py ...` is an alternative entry point.

### Desktop shortcut (Windows)

Double-click `setup.cmd`, or run `powershell -ExecutionPolicy Bypass -File .\setup.ps1`.

- **What it does.** It finds Python 3.9 or later and puts a **Batch Studio** shortcut with the app icon (`assets\batch-studio.ico`) on your desktop. The shortcut runs `run_batch_studio.py` in a minimised console window and opens your browser.
- **Stopping.** Close that window, or use ⋯ → Exit Batch Studio.
- **Options.**
  - `-Python <path>`: use this Python.
  - `-Port 8850`: a fixed port.
  - `-DataDir <folder>`: a data folder.
  - `-StartMenu`: also add the shortcut to the Start menu.
  - `-Check`: run the environment check afterwards.
  - `-Uninstall`: remove the shortcut.
- **After changes.** Run it again after moving the folder or changing Python.

### Headless (cron, Task Scheduler, Posit Connect)

Same commands, output and exit codes as `Rscript bs_cli.R`:

```sh
python3 bs_cli.py check --root /studies/xyz101
python3 bs_cli.py plan  --root /studies/xyz101 [--json]
python3 bs_cli.py run   --root /studies/xyz101 --classes sdtm,adam --mode waves --workers 4
python3 bs_cli.py run   --schedule <id>                     # what the OS scheduler calls
```

| `run` exit code | Meaning |
|---|---|
| 0 | All programs ran |
| 1 | Warnings |
| 2 | An error, including errors in a log, or a program was skipped |
| 3 | The run could not start, for example because another run holds the study |

### Try it without SAS

```sh
python3 tests/fixtures/sample_study.py /tmp/xyz101
BATCH_STUDIO_SAS_CMD="python3 \"$PWD/tests/fixtures/fake_sas.py\"" python3 run_batch_studio.py --root /tmp/xyz101
```

**Sample study.** Open `sample/` for programs in R and Python. The R programs use base R. For the Python programs, run `python3 -m pip install -r requirements-sample.txt` in the environment Batch Studio uses. The programs write outputs next to the source files, and the repository's `.gitignore` covers those outputs. The warnings and errors printed by `t_ae.r` are deliberate examples, so that program ends as an error.

## How runs work

A run executes in a **detached worker process**, `python bs_cli.py run-worker <runfile>`, not in the web server. Closing the tab, Ctrl+C on the launcher, or stopping the app does not stop the run, and the app stays responsive during long batches.

| File (under `runs/<study hash>/`) | Role |
|---|---|
| `active.lock` | One active run per study (either edition). Reclaimed if its worker died; that run is marked `worker stopped` |
| `<runId>.cancel` | Requests a cancel. The worker sees it within 0.2 s and stops the program's process tree |
| `<runId>.json` | The run record. Only the worker writes it, atomically |
| `<runId>.progress.log` | Append-only progress events (`GET /api/runs/<id>/progress`) |

Schedules fire from a scheduler thread in the app. A firing lock stops two processes (of either edition) from firing the same due time twice. The OS-command dialog shows the cron and Task Scheduler commands for the Python edition, and a **Posit Connect** tab with a Python (Jupyter/Quarto) snippet.

## Configuration

A launcher flag beats an environment variable, which beats the default.

| Flag | Environment variable | Default |
|---|---|---|
| `--data-dir` | `BATCH_STUDIO_DATA_DIR` | `%LOCALAPPDATA%\Batch Studio`, `~/Library/Application Support/Batch Studio` or `~/.local/share/Batch Studio` |
| `--server-roots` | `BATCH_STUDIO_SERVER_ROOTS` | none (desktop: any folder). **Set on shared servers** |
| | `BATCH_STUDIO_ALLOWED_HOSTS` | none. Comma-separated trusted hostnames for reverse proxies |
| `--root` (repeat) | `BATCH_STUDIO_ROOTS` | none |
| | `BATCH_STUDIO_SAS_CMD` | `sasExecutable` in Settings |
| | `BATCH_STUDIO_R_CMD`, `BATCH_STUDIO_PYTHON_CMD` | `rExecutable` / `pythonExecutable` in Settings |
| | `BATCH_STUDIO_USERS` | everyone |
| | `BATCH_STUDIO_ADMINS` | everyone may change Settings |
| `--no-scheduler` | `BATCH_STUDIO_SCHEDULER` | `TRUE` |
| | `BATCH_STUDIO_PYTHON` | this interpreter (workers and OS commands) |
| | `BATCH_STUDIO_LOG_FILE` | none (app log) |
| | `BATCH_STUDIO_USER_HEADER` | none (trusted identity header behind a proxy, e.g. `X-Remote-User`) |

`BATCH_STUDIO_ENGINE` and `--engine` are accepted and ignored: the Python edition is its own engine.

## Tests

```sh
python3 tools/run_tests.py                   # unit and parity tests
python3 tools/run_js_tests.py                # the R edition's Node UI tests plus the bridge test
python3 tools/check_www_parity.py            # www/ unchanged apart from the allowed edits
BATCH_STUDIO_PERF=1 python3 tools/run_tests.py performance
python3 tools/ui_walkthrough.py --url http://localhost:8852/ --root /tmp/xyz101 --out shots/py
python3 tools/ui_walkthrough.py --compare shots/py/result.json shots/r/result.json
```

Regenerating the goldens needs R and the R edition next to this folder:

```sh
python3 tools/parity_cases.py && Rscript tools/make_r_goldens.R --r-app ../r
python3 tools/engine_corpus.py make && Rscript tools/engine_oracle.R --r-app ../r
```

Never edit `tests/parity/*.json` by hand.

## Layout

```
run_batch_studio.py   launcher (twin of run_batch_studio.R)
setup.ps1, setup.cmd  Windows desktop shortcut with the app icon (assets/batch-studio.ico)
bs_cli.py             headless check | plan | run | run --schedule | run-worker | selftest
batch_studio.py       compatibility entry point
wsgi.py               WSGI entry point for hosted servers (Posit Connect, waitress, gunicorn)
batchstudio/              config, jsonio, errors, util, store, classify, sasdeps, codeio, saslog,
                      runfiles, procs, runner, worker, scheduler, study, api, web
config/               default CDISC domain order (same file as the R edition)
trace/                dataset tracing for R and Python programs (same files)
www/                  the R edition's www/ + js/bs-py-bridge.js
tests/                unittest suites, Node tests, fixtures, parity goldens and corpus
tools/                check_env, run_tests, run_js_tests, check_www_parity, parity and corpus makers,
                      ui_walkthrough
docs/                 00-overview.md, deployment.md
```

## Licence

The CSS, the launcher pattern, the theme script and the bridge pattern come from Migrate Studio, Copyright (c) 2026 Meta-Xceed, Inc. They are licensed under Apache-2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
