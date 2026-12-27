# Batch Studio — R Shiny edition

The R Shiny edition of Batch Studio. Screens, controls, shortcuts and results are the same as the Python edition in `../python` (Beta 0.3.1). It orders, runs, schedules and inspects batches of SAS, R and Python programs, and runs where Python is not allowed.

- **Same browser app.** `www/` is the Python edition's, byte for byte. The only differences are three `index.html` head edits and two new files: `js/bs-shiny-bridge.js` and `css/bs-shiny.css`. `tools/check_www_parity.R` enforces this.
- **Same answers.** All `/api/*` calls go over the Shiny websocket and are answered in R. Golden-output parity tests generated from the Python edition show the replies match it, route by route.
- **Same files.** The editions share `settings.json`, `studies.json`, `runs/`, `schedules/` and `<study>/.batchstudio/`, so a team can switch editions, or run both, on one data folder.
- **Two engines.** `r` (the default) is a native port of the Python modules. `python` runs the Python edition's own router through reticulate.

The architecture is in [`docs/00-overview.md`](docs/00-overview.md), and server setup is in [`docs/deployment.md`](docs/deployment.md).

## Start it

You need R 4.2.3 or later and these packages: `shiny`, `jsonlite`, `digest`, `processx`, `ps` and `later`. `testthat` and `withr` are needed for the tests only, and `reticulate` for the Python engine only.

```sh
Rscript -e 'install.packages(c("shiny","jsonlite","digest","processx","ps","later"), repos="https://cloud.r-project.org")'
Rscript tools/check_env.R                      # what is installed, what is missing
Rscript run_batch_studio.R                     # first free port 8840-8859, opens the browser
Rscript run_batch_studio.R --port 8850 --no-open
Rscript run_batch_studio.R --root /studies/xyz101   # pre-allow a study folder; repeatable
Rscript run_batch_studio.R --engine python     # answer with the Python edition's code
```

On macOS with CRAN R, `Rscript` is `/usr/local/bin/Rscript`.

The app opens at the same address and port range as the Python edition, so the browser keeps your theme. Each copy opens its own `sample/` folder the first time and its own last study after that.

**Sample study.** Open `sample/` to try a synthetic study with base R and Python programs. To run the Python programs, install their optional dependencies with `python3 -m pip install -r ../python/requirements-sample.txt`. The warnings and errors printed by `t_ae.r` are deliberate examples, so that program ends as an error.

### Headless (cron, Task Scheduler, Posit Connect)

These commands and their exit codes match `python batch_studio.py`:

```sh
Rscript bs_cli.R check --root /studies/xyz101
Rscript bs_cli.R plan  --root /studies/xyz101 [--json]
Rscript bs_cli.R run   --root /studies/xyz101 --classes sdtm,adam --mode waves --workers 4
Rscript bs_cli.R run   --schedule <id>                     # what the OS scheduler calls
```

| `run` exit code | Meaning |
|---|---|
| 0 | All programs ran |
| 1 | Warnings |
| 2 | An error, including errors in a log, or a program was skipped |
| 3 | The run could not start, for example because another run holds the study |

### Try it without SAS

```sh
Rscript tests/fixtures/sample_study.R /tmp/xyz101
BATCH_STUDIO_SAS_CMD="Rscript \"$PWD/tests/fixtures/fake_sas.R\"" Rscript run_batch_studio.R --root /tmp/xyz101
```

## How runs work

A run executes in a **detached worker process**, `Rscript bs_cli.R run-worker <runfile>`, not in the Shiny process. Because of that:

- **Closing the tab.** The run keeps going after the tab is closed. When the page reopens, it reattaches to the run.
- **Ctrl+C on the launcher.** This does not stop the run either.
- **The app stays responsive.** Even during long batches, the app keeps answering.

Three files coordinate the run, under `runs/<study hash>/`:

| File | Role |
|---|---|
| `active.lock` | Allows one active run per study. It is reclaimed if its worker died, and that run is marked `worker stopped` |
| `<runId>.cancel` | Requests a cancel. The worker sees it within 0.2 s and stops the SAS process tree |
| `<runId>.json` | The run record. Only the worker writes it, atomically |

Schedules fire from the app on a `later` loop. A firing lock stops two R processes from firing the same due time twice. The OS-command dialog shows the cron and Task Scheduler commands for the R edition. It also has a **Posit Connect** tab, with a scheduled-document snippet.

## Configuration

Each setting can come from an R option, an environment variable or a default. If more than one is set, the option is used first, then the environment variable, then the default.

| Option | Environment variable | Default |
|---|---|---|
| `batch_studio.engine` | `BATCH_STUDIO_ENGINE` | `r` (`r`, `python`, `auto`) |
| `batch_studio.python` | `BATCH_STUDIO_PYTHON` | `python3` on PATH |
| `batch_studio.data_dir` | `BATCH_STUDIO_DATA_DIR` | `%LOCALAPPDATA%\Batch Studio`, `~/Library/Application Support/Batch Studio` or `~/.local/share/Batch Studio` |
| `batch_studio.server_roots` | `BATCH_STUDIO_SERVER_ROOTS` | none (desktop: any folder). **Set on shared servers** |
| `batch_studio.allowed_hosts` | `BATCH_STUDIO_ALLOWED_HOSTS` | none. Comma-separated trusted hostnames for reverse proxies |
| `batch_studio.roots` | `BATCH_STUDIO_ROOTS` | none. Study folders to open or pre-allow at start-up |
| `batch_studio.sas_cmd` | `BATCH_STUDIO_SAS_CMD` | `sasExecutable` in Settings |
| `batch_studio.users` | `BATCH_STUDIO_USERS` | everyone |
| `batch_studio.admins` | `BATCH_STUDIO_ADMINS` | everyone may change Settings |
| `batch_studio.scheduler` | `BATCH_STUDIO_SCHEDULER` | `TRUE` |
| `batch_studio.rscript` | `BATCH_STUDIO_RSCRIPT` | `R.home("bin")/Rscript` |
| `batch_studio.user_header` | `BATCH_STUDIO_USER_HEADER` | none. Trusted identity header supplied by the proxy |
| `batch_studio.log_file` | `BATCH_STUDIO_LOG_FILE` | none. Optional app log path |

## Tests

```sh
Rscript tools/run_r_tests.R                  # testthat and golden parity
Rscript tools/run_js_tests.R                 # the Python edition's Node tests plus the bridge test
Rscript tools/check_www_parity.R             # www/ unchanged apart from the allowed edits
BATCH_STUDIO_PERF=1 Rscript tools/run_r_tests.R performance
python3 tools/ui_walkthrough.py --url http://localhost:8851/ --root /tmp/xyz101 --out shots/r
python3 -m unittest -q tests.python.test_api_dispatch   # the bundled Python engine
```

`tests/parity/*.json` are golden replies written by the Python edition. Regenerate them with `python3 tools/make_parity_goldens.py`, and never edit them by hand.

## Layout

```
app.R                 Shiny entry: htmlTemplate(www/index.html) + one API observer
run_batch_studio.R    launcher (twin of `python batch_studio.py`)
bs_cli.R              headless check | plan | run | run --schedule | run-worker
R/                    config, json, store, classify, sasdeps, saslog, runner(_files), worker,
                      scheduler, api_native, api_dispatch, py_bridge, util
python/               the bundled Python engine, including the api.py router and the run-worker command
config/               default CDISC domain order (same file)
www/                  the Python edition's www/ + bs-shiny-bridge.js + bs-shiny.css
tests/                testthat, Node, fixtures (xyz101, fake_sas.R/.py), parity goldens
tools/                check_env, run_r_tests, run_js_tests, check_www_parity, make_parity_goldens,
                      ui_walkthrough
docs/                 00-overview.md, deployment.md, brand/
```

## Licence

The CSS, the launcher pattern, the theme script and the Shiny bridge pattern come from Migrate Studio, Copyright (c) 2026 Meta-Xceed, Inc. They are licensed under Apache-2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
