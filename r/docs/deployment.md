# Deployment (R Shiny edition)

## Packages

Use R 4.2.3 or later. Pin the packages with a dated Posit Package Manager snapshot and `renv`. Choose the date so that `processx` and `ps` still support your R version.

```r
options(repos = c(CRAN = "https://packagemanager.posit.co/cran/<YYYY-MM-DD>"))
install.packages("renv"); renv::init(bare = TRUE)
install.packages(c("shiny", "jsonlite", "digest", "processx", "ps", "later",
                   "testthat", "withr", "reticulate"))
renv::snapshot()
```

Then run `Rscript tools/check_env.R` on the target. It checks R and the packages, and the optional Python engine. It reports the SAS command and `node`, and whether `Rscript` can start a detached worker.

## Desktop

1. Copy the folder and run `Rscript tools/check_env.R`.
2. Start the app: `Rscript run_batch_studio.R`. On a Mac with CRAN R, that is `/usr/local/bin/Rscript run_batch_studio.R`.
3. Set the SAS command in ⋯ → Settings. It is stored in the shared `settings.json`, so the Python edition sees it too.

On Windows, double-click `setup.cmd` in the app folder to create a **Batch Studio** desktop shortcut.

There is nothing to migrate. Settings, runs and schedules are already in the per-user data folder that both editions use.

## Posit Workbench

Open the project and run `shiny::runApp()`. The R process runs as you, so SAS runs with your permissions and the data folder is per user. This is the simplest server option.

## Posit Connect and Shiny Server

SAS must run on the same host as R, or through a wrapper (see below). The study folders must be mounted there too.

```r
rsconnect::deployApp(appDir = ".",
  appFiles = c("app.R", "run_batch_studio.R", "bs_cli.R", "R", "www", "python", "config",
               "README.md", "LICENSE", "NOTICE"),
  appTitle = "Batch Studio")
```

| Variable | Example | Why |
|---|---|---|
| `BATCH_STUDIO_SERVER_ROOTS` | `/studies:/shared/biostat` | **Required.** The allowlist for open, browse, scan, logs and runs |
| `BATCH_STUDIO_DATA_DIR` | `/srv/batch_studio/data` | Outside the bundle, which a redeploy replaces. Writable by the run-as account and shared by all users |
| `BATCH_STUDIO_SAS_CMD` | `/opt/sas/SASHome/SASFoundation/9.4/sas` | Fixed and validated. It overrides Settings |
| `BATCH_STUDIO_USER_HEADER` | `X-Remote-User` | Trusted identity header set by a reverse proxy. The proxy must strip it from client requests. |
| `BATCH_STUDIO_ALLOWED_HOSTS` | `batch.example.org` | Comma-separated public proxy hostnames. Enables the request guard on hosted Shiny |
| `BATCH_STUDIO_USERS` | `jdoe,asmith` | Optional allowlist of resolved user IDs |
| `BATCH_STUDIO_ADMINS` | `jdoe` | Who may change Settings |
| `BATCH_STUDIO_ENGINE` | `r` | Fixed, so the validated configuration is known |
| `BATCH_STUDIO_SCHEDULER` | `FALSE` when cron or a Connect document fires schedules | Avoids double firing (the firing lock also guards it) |

For a launcher behind a reverse proxy, set `BATCH_STUDIO_ALLOWED_HOSTS=batch.example.org` to its public hostname. When no hostnames are configured, Posit Connect, Shiny Server and Workbench rely on the host platform for request checks.

### Processes and worker survival

- **Several R processes.** Lock files make this safe. `active.lock` keeps one run per study, and the firing locks make each schedule fire once.
- **Min processes = 1.** This keeps the in-app scheduler alive.
- **Worker survival.** Runs execute in detached `Rscript bs_cli.R run-worker` processes. Before you rely on them on a platform, rehearse:

  1. Start a 10-minute fake run. Put `/* fake: sleep=600 */` at the top of a program and use `tests/fixtures/fake_sas.R` as the SAS command.
  2. Restart the content, or stop the app.
  3. Check that the run record still reaches `finished`.

Results so far:

| Platform | Result |
|---|---|
| Linux, `Rscript run_batch_studio.R`, app stopped with SIGINT to its process group | **Worker survived**, run finished, lock released (tested during the build) |
| macOS desktop | Expected to survive (same POSIX launch). Rehearse on the target |
| Windows desktop | The worker is started with `windows_detached_process = TRUE`. Rehearse on the target |
| Posit Connect | **Not yet tested.** Connect may end the whole process sandbox on restart. If workers are killed, set Min processes = 1 with a long idle timeout, or fire schedules from cron or a Connect scheduled document |

### Run-as account

SAS runs as the account that runs the app. On Connect that is either a service account with access to the study roots, or the current user (PAM). For GxP traceability, the run record's `user` field always holds `session$user`.


### SAS on another machine

`sasExecutable` can be a wrapper script that runs SAS remotely, for example over `ssh` or with a site `sasgsub` wrapper. The wrapper must:

- accept `-sysin <prog> -log <log> -print <lst>`;
- pass the exit code through;
- see the program folder at the same path on both hosts.

```sh
#!/bin/sh
# /opt/batch-studio/sas-remote: run SAS on the grid with the same arguments
exec ssh sasbatch@grid /opt/sas/sas "$@"
```

## Scheduling on servers

You have three ways to fire schedules:

1. **In-app.** Use the default `later` loop. Keep Min processes = 1.
2. **cron or Task Scheduler.** The OS-command dialog shows the command, for example `0 2 * * 1,4 /usr/lib/R/bin/Rscript /opt/batch-studio/bs_cli.R --data-dir /srv/batch_studio/data run --schedule s-1a2b3c4d`.
3. **A Posit Connect scheduled document.** The dialog's "Posit Connect" tab gives the snippet:

   ```r
   Sys.setenv(BATCH_STUDIO_DATA_DIR = "/srv/batch_studio/data")
   source("/opt/batch-studio/bs_cli.R")
   status <- bs_cli_main(c("run", "--schedule", "s-1a2b3c4d"))
   ```

   Put it in a Quarto or R Markdown document and schedule that document at the schedule's time. The rendered page is the run summary, which gives you an audit trail.

If you use option 2 or 3, set `BATCH_STUDIO_SCHEDULER=FALSE` on the app.

## Validation notes (GxP)

- **Unchanged.** `www/` UI code (proven by `tools/check_www_parity.R`), the run semantics and the file formats.
- **Changed platform layer** (in scope for OQ):
  - the bridge
  - the R engine (`R/*.R`)
  - worker processes
  - lock and cancel files
  - the `later` scheduler
- **Evidence.**
  - `Rscript tools/run_r_tests.R`. This includes golden parity under both engines.
  - `Rscript tools/run_js_tests.R`.
  - `tools/ui_walkthrough.py`, run against both editions, with `--compare`.
  - The browser tests and the screen walkthrough in `../python/tests/e2e/` with `--edition r`, on the target OS and storage.
- **Configuration to record.**
  - R and package versions (`renv.lock`)
  - the engine
  - the Python version (engine python)
  - the SAS command and version
  - the OS
  - the storage type of the study roots
  - `BATCH_STUDIO_SERVER_ROOTS`
  - the scheduler mode
  - Connect Min and Max processes and idle timeout
