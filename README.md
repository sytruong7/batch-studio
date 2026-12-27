# Batch Studio

[![CI](https://github.com/sytruong7/batch-studio/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sytruong7/batch-studio/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/sytruong7/batch-studio?include_prereleases)](https://github.com/sytruong7/batch-studio/releases)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**Batch Execution for SAS, R and Python.**

Batch Studio orders, runs, schedules and inspects batches of SAS, R and Python programs from a browser. It reads a study folder, works out which programs depend on which (from the code and from the logs), runs them in dependency order or in parallel waves, and shows the logs, the issues and the run history afterwards.

It was built for clinical-trial programming teams (SDTM, ADaM and TLF programs), but it works on any folder of programs.

![Run Order screen showing six sample programs in dependency order](docs/images/run-order.png)

## Two editions, one app

| | R Shiny edition | Python edition |
|---|---|---|
| Folder | [`r/`](r/) | [`python/`](python/) |
| Runtime | R 4.2.3+ with shiny, jsonlite, digest, processx, ps, later | Python 3.9+, standard library only |
| Start | `Rscript run_batch_studio.R` | `python3 run_batch_studio.py` |
| Headless CLI | `Rscript bs_cli.R ...` | `python3 bs_cli.py ...` |

Use the R edition where Python is not allowed, and the Python edition where R is not installed. Both editions:

- share a browser UI, with edition-specific bridges and a manifest that verifies the shared files;
- give the same API replies (proved by recorded golden tests);
- share the same data files, so a team can switch editions, or run both, on one data folder.

## Install

```sh
git clone https://github.com/sytruong7/batch-studio.git
cd batch-studio
```

For the R Shiny edition, install R 4.2.3 or later and run these commands from the repository root.

```sh
cd r
Rscript -e 'install.packages(c("shiny","jsonlite","digest","processx","ps","later"), repos="https://cloud.r-project.org")'
Rscript tools/check_env.R
Rscript run_batch_studio.R
```

For the Python edition, install Python 3.9 or later. The app uses the standard library.

```sh
cd python
python3 run_batch_studio.py
```

On Windows, use `py -3` in place of `python3` if needed. Add `--no-open` to either start command to open the printed address yourself.

CI covers Ubuntu and Windows with Python 3.9 and 3.12, and macOS with Python 3.12. It covers the current R release on all three systems and R 4.2.3 on Ubuntu. The recorded API comparisons run on macOS and Ubuntu, and the browser tests run in Chromium on Ubuntu.

## Quick start with synthetic data

Try it without SAS using a fake SAS command and a synthetic study. Run either block from the repository root.

```sh
# Python edition
cd python
python3 tests/fixtures/sample_study.py /tmp/xyz101
BATCH_STUDIO_SAS_CMD="python3 \"$PWD/tests/fixtures/fake_sas.py\"" python3 run_batch_studio.py --root /tmp/xyz101
```

```sh
# R edition
cd r
Rscript tools/check_env.R
Rscript tests/fixtures/sample_study.R /tmp/xyz101
BATCH_STUDIO_SAS_CMD="Rscript \"$PWD/tests/fixtures/fake_sas.R\"" Rscript run_batch_studio.R --root /tmp/xyz101
```

The app opens in your browser on the first free port from 8840 to 8859.

**Sample study.** Both editions include a `sample/` study. The R programs use base R. For the Python programs, run `python3 -m pip install -r python/requirements-sample.txt` from the repository root in the environment Batch Studio uses. The sample programs write outputs next to the source files, and `.gitignore` covers those outputs. The messages in `t_ae.r` are deliberate examples, so that program ends as an error.

On Windows, double-click `setup.cmd` in either edition to put a Batch Studio shortcut on the desktop.

Each edition's README covers options, the headless CLI and its exit codes, scheduling and server setup:

- [R Shiny edition](r/README.md) · [architecture](r/docs/00-overview.md) · [deployment](r/docs/deployment.md)
- [Python edition](python/README.md) · [architecture](python/docs/00-overview.md) · [deployment](python/docs/deployment.md)

## Your data

| System | Default data folder |
|---|---|
| Windows | `%LOCALAPPDATA%\Batch Studio` |
| macOS | `~/Library/Application Support/Batch Studio` |
| Linux | `$XDG_DATA_HOME/Batch Studio` or `~/.local/share/Batch Studio` |

Both editions use this folder for settings, recent studies, run records containing user names, and schedules. To remove those records, stop both editions and delete the folder, or delete the folder you set with `BATCH_STUDIO_DATA_DIR`. Study files, program outputs and per-study `.batchstudio/` metadata live in the study folder.

The page loads nothing from the internet. The app sends no telemetry and processes study files on the computer running it.

## Known limitations

- Batch Studio is a beta. Running SAS programs requires your own SAS licence and installation.
- Each study can have one active run.
- In-app schedules fire while the app is running. Use the generated cron or Windows Task Scheduler command to run schedules while the app is closed.
- Desktop mode can open any folder your account can access. Use `--server-roots` and authentication for shared setups.

## Troubleshooting

| Symptom | What to do |
|---|---|
| SAS not found | Enter the full SAS executable path in Settings, or set `BATCH_STUDIO_SAS_CMD`. Use the synthetic study above to try the app without SAS. |
| `Rscript` not found | Install R, then add its `bin` folder to PATH or use the full `Rscript` path. |
| Ports 8840–8859 are busy | Start with `--port 8860`, or choose another free port. |
| An R package is missing | Rerun the package install command above, then run `Rscript tools/check_env.R` in `r/`. |
| Request from another site refused behind a proxy | Set `BATCH_STUDIO_ALLOWED_HOSTS` to the public hostname, for example `batch.example.org`. For multiple hostnames, separate them with commas. |

## Tests

```sh
# R edition
(cd r && Rscript tools/run_r_tests.R && Rscript tools/run_js_tests.R && Rscript tools/check_www_parity.R)

# Python edition
(cd python && python3 tools/run_tests.py && python3 tools/run_js_tests.py && python3 tools/check_www_parity.py)

# Browser tests
(cd python && python3 -m pip install -r requirements-dev.txt && python3 -m playwright install chromium)
(cd python && python3 tests/e2e/run_e2e.py)
(cd python && python3 tests/e2e/walk_screens.py --edition both)
```

Node.js is needed for the JavaScript tests. The Python app itself needs neither optional requirements file. No test runs real SAS.

## Contributing

Issues and pull requests are welcome at <https://github.com/sytruong7/batch-studio>. Read [CONTRIBUTING.md](CONTRIBUTING.md) first; the most important rule is that a change to one edition's behaviour or UI is made in both. Report security problems as described in [SECURITY.md](SECURITY.md).

## License

Copyright (c) 2026 Meta-Xceed, Inc. Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE) and [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

SAS is a registered trademark of SAS Institute Inc. Batch Studio is not affiliated with or endorsed by SAS Institute Inc.
