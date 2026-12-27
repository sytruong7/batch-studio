# Deployment (Python edition)

## Requirements

Python 3.9 or later. Nothing to install: the app uses the standard library only. Run `python3 tools/check_env.py` on the target; it checks Python, the data folder, the SAS command, the R and Python interpreters used by R and Python studies, and whether a detached worker can start.

## Desktop

1. Copy the folder and run `python3 tools/check_env.py` (Windows: `py -3 tools\check_env.py`).
2. Start the app: `python3 run_batch_studio.py`.
3. Set the SAS command in ⋯ → Settings. It is stored in the shared `settings.json`, so the R edition sees it too.

There is nothing to migrate from the R edition: settings, runs, schedules and study files are already in the per-user data folder both editions use.

## Shared server behind a reverse proxy

```sh
BATCH_STUDIO_SERVER_ROOTS=/studies:/shared/biostat \
BATCH_STUDIO_DATA_DIR=/srv/batch_studio/data \
BATCH_STUDIO_SAS_CMD=/opt/sas/SASHome/SASFoundation/9.4/sas \
BATCH_STUDIO_USER_HEADER=X-Remote-User \
BATCH_STUDIO_ALLOWED_HOSTS=batch.example.org \
BATCH_STUDIO_ADMINS=jdoe \
python3 run_batch_studio.py --host 127.0.0.1 --port 8840 --no-open
```

The proxy authenticates users and sets `X-Remote-User`; it must strip that header from client requests. The app trusts it only because `BATCH_STUDIO_USER_HEADER` names it. Any WSGI server works too, with **one process and several threads** (study state and caches live in the process):

```sh
waitress-serve --threads 8 --listen 127.0.0.1:8840 wsgi:app
gunicorn --workers 1 --threads 8 --bind 127.0.0.1:8840 wsgi:app
```

| Variable | Example | Why |
|---|---|---|
| `BATCH_STUDIO_SERVER_ROOTS` | `/studies:/shared/biostat` | **Required.** The allowlist for open, browse, scan, logs and runs |
| `BATCH_STUDIO_DATA_DIR` | `/srv/batch_studio/data` | Outside the app folder; writable by the run-as account and shared by all users |
| `BATCH_STUDIO_SAS_CMD` | `/opt/sas/.../sas` | Fixed and validated. It overrides Settings |
| `BATCH_STUDIO_USER_HEADER` | `X-Remote-User` | Trusted identity header set by the proxy |
| `BATCH_STUDIO_ALLOWED_HOSTS` | `batch.example.org` | Comma-separated public proxy hostnames. Enables the request guard on a hosted WSGI app |
| `BATCH_STUDIO_USERS` | `jdoe,asmith` | Optional allowlist of user ids |
| `BATCH_STUDIO_ADMINS` | `jdoe` | Who may change Settings and the study language |
| `BATCH_STUDIO_SCHEDULER` | `FALSE` when cron or Connect fires schedules | Avoids double firing (the firing lock also guards it) |
| `BATCH_STUDIO_LOG_FILE` | `/srv/batch_studio/app.log` | App log, including the workers' run log lines |

## Posit Connect

Deploy as a Python API with entrypoint `wsgi:app` (for example `rsconnect deploy api --entrypoint wsgi:app .`). Connect sets `RSTUDIO_PRODUCT=CONNECT`, and the app then reads the user from Connect's `RStudio-Connect-Credentials` header. Set the variables above in the content's Vars. Keep **Min processes = 1** and **Max processes = 1** with several connections per process, so the in-app scheduler stays alive and study state stays in one process.

**Worker survival.** Runs execute in detached `python bs_cli.py run-worker` processes. Rehearse before relying on them: start a 10-minute fake run (`/* fake: sleep=600 */` at the top of a program, `tests/fixtures/fake_sas.py` as the SAS command), restart the content, and check that the run record still reaches `finished`. If Connect ends the process sandbox, fire schedules from cron or a Connect scheduled document instead.

## Scheduling on servers

1. **In-app.** The scheduler thread (default). Keep one long-lived process.
2. **cron or Task Scheduler.** The OS-command dialog shows the command, for example `0 2 * * 1,4 /usr/bin/python3 /opt/batch-studio/bs_cli.py --data-dir /srv/batch_studio/data run --schedule s-1a2b3c4d`.
3. **A Posit Connect scheduled document.** The dialog's "Posit Connect" tab gives the snippet:

   ```python
   import os, sys
   os.environ["BATCH_STUDIO_DATA_DIR"] = "/srv/batch_studio/data"
   sys.path.insert(0, "/opt/batch-studio")
   import bs_cli
   status = bs_cli.main(["run", "--schedule", "s-1a2b3c4d"])
   ```

   Put it in a Jupyter notebook or Quarto document and schedule it at the schedule's time. The rendered page is the run summary.

If you use option 2 or 3, set `BATCH_STUDIO_SCHEDULER=FALSE` on the app.

## SAS on another machine

`sasExecutable` can be a wrapper that runs SAS remotely (for example over `ssh`). It must accept `-sysin <prog> -log <log> -print <lst>`, pass the exit code through, and see the program folder at the same path on both hosts.

## Running both editions

Both editions can serve the same data folder at the same time: one active run per study and one firing per schedule hold across editions, and each reads the other's run records, schedules and settings. Give each its own port (the desktop launchers both scan 8840–8859).

## Validation notes (GxP)

- **Unchanged from the R edition.** `www/` UI code (proven by `tools/check_www_parity.py`), the run semantics and the file formats.
- **Changed platform layer** (in scope for OQ): the Python engine (`batchstudio/*.py`), the HTTP server and bridge, worker processes, lock and cancel files, the scheduler thread.
- **Evidence.**
  - `python3 tools/run_tests.py`: 17 golden cases (10 recorded from the R edition), the R-oracle parser corpus, runs, scheduler, CLI, HTTP, logging, tracing and live interoperability with the R edition.
  - `python3 tools/run_js_tests.py` and `python3 tools/check_www_parity.py`.
  - `tools/ui_walkthrough.py` against both editions, with `--compare`.
  - A real SAS run, and an R and a Python study with tracing on, on the target OS and storage.
- **Configuration to record.** Python version (`tools/check_env.py`), the environment variables above, the SAS command.
