# 00 · Current Architecture (Python edition)

How the Python edition works, as built (see "Decisions taken").

## Request path

```
bs-app.js  fetch('/api/runs/r-…')                    unchanged R-edition code
   │ window.fetch, wrapped by www/js/bs-py-bridge.js (base-relative URL, scan token, offline banner)
   ▼ HTTP
batchstudio/web.py  WSGI application: static www/ (Cache-Control: no-store) | /api/* | POST /api/exit
   ▼
batchstudio/api.py  handle_request() → route(): users allowlist, identity, server roots, admin check
   │            under ctx.lock except whoami, version, scan-progress, release-notes
   ▼
batchstudio/study.py → store / classify / sasdeps / codeio / saslog / runner / runfiles / scheduler
   ▼
{status, json} | {status, text, contentType, filename}  →  JSON (ensure_ascii=False) or text download
```

- **Scan progress.** The bridge sends `X-BS-Scan-Id: <token>` with `POST /api/scan` and polls `GET /api/scan-progress?id=<token>` every 250 ms; each change becomes the window event `bs-scan-progress` that `bs-app.js` already handles (the R edition pushes the same detail over the websocket).
- **One request at a time.** The R edition answers one request per Shiny session at a time. The Python server is threaded, so `ctx.lock` (an `RLock`) serialises the handlers that touch study state and caches; the four lock-free routes keep progress polling and identity responsive during a long scan.

## Process model

| Concern | How |
|---|---|
| Executing a run | A detached `"<python>" bs_cli.py --data-dir D run-worker <runfile>` (`procs.spawn_detached`). POSIX: `start_new_session=True` inside `sh -c "trap '' INT HUP; exec …"`. Windows: `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, with `CREATE_BREAKAWAY_FROM_JOB` when the job allows it |
| Programs | `procs.Child`: own process group (POSIX, with `PR_SET_PDEATHSIG` on Linux) or a kill-on-close Job Object (Windows), so a dead worker takes its programs with it |
| Progress | `GET api/runs/{id}` reads the record; `GET api/runs/{id}/progress` tails `<runId>.progress.log` |
| One active run per study | `runs/<hash>/active.lock`, exclusive create. Staleness: record terminal; same host and PID dead (zombies count as dead); other host, lock > 24 h and record quiet > 1 h. Host names compare case-insensitively |
| Cancel | `<runId>.cancel`; the worker sees it within 0.2 s, SIGTERM, 5 s grace, then kills the tree. After 6 s a timer kills a worker that is still alive and finishes the record |
| Scheduler | `scheduler.Scheduler`: a daemon thread sleeping until the next due time (≤ 30 s), woken by `poke()` after edits; a missed-run pass at start-up; `schedules/<hash>.<id>.<due>.firing` makes each due time fire once across processes and editions |
| Off-app firing | cron or Task Scheduler with `"<python>" bs_cli.py [--data-dir D] run --schedule <id>`, or a Posit Connect scheduled Jupyter/Quarto document (`bs_cli.main(["run", "--schedule", id])`) |

## Engine modules

| Module | R source | Notes |
|---|---|---|
| `config.py` | `R/config.R` | flag → env → default; interpreter detection and version probes (cached); app log |
| `jsonio.py`, `errors.py`, `util.py` | `R/json.R`, `R/util.R` | the R edition emulated Python here; these are thin |
| `store.py` | `R/store.R` | same files and shapes |
| `classify.py` | `R/classify.R` | |
| `sasdeps.py` | `R/sasdeps.R` | listing, SAS source/log parsing, parse cache, graph, plan |
| `codeio.py` | `bs_parse_code_io` … in `R/sasdeps.R` | hand-written scanner: Python's `re` has no recursion or `(*SKIP)(*F)` |
| `saslog.py` | `R/saslog.R` | incremental reader, SAS and R/Python console logs |
| `runfiles.py`, `runner.py`, `worker.py`, `procs.py` | `R/runner_files.R`, `R/runner.R`, `R/worker.R`, processx/ps | |
| `scheduler.py` | `R/scheduler.R` | fixed-offset datetimes as `datetime.now().astimezone()` |
| `study.py`, `api.py` | `R/api_native.R`, `R/api_dispatch.R` | |
| `web.py` | `app.R`, `R/exit.R`, the Shiny bridge | |

## Security on shared servers

- **`BATCH_STUDIO_SERVER_ROOTS`.** Browse, scan, plan, program, log, run and schedule paths must resolve (after symlinks) inside a root, else 403. Browse starts at the first root; `parent` is blank at a root's top.
- **Identity.** Posit Connect's `RStudio-Connect-Credentials` header when running on Connect (`RSTUDIO_PRODUCT=CONNECT`), or the header named by `BATCH_STUDIO_USER_HEADER` behind a trusted proxy; otherwise the OS account. Headers are never trusted unless configured. The run and schedule `user` fields always come from the server.
- **`BATCH_STUDIO_USERS`.** Anyone else gets 403 `{accessDenied, title, message}` on every API call; the bridge shows the R edition's "Access denied" dialog.
- **`BATCH_STUDIO_ADMINS`.** Only these users may `POST api/config/settings` and `api/config/language`.
- **Static files** are served only from `www/`; path traversal gets 404.

## Decisions taken (differences from the R edition, by design)

1. **Posit Connect tab.** The snippet is Python for a scheduled Jupyter/Quarto document; the notes say "Jupyter notebook or Quarto document … single Python cell". This is the only intended text difference in a reply.
2. **Users allowlist.** The browser uses the HTTP 403 reply to show the Access denied dialog and ends its session after acknowledgment.
3. **`--engine`.** Accepted and ignored. `GET api/version` reports `edition: "python"`, `engine: "python"`, the real `python` version and `r` = the detected Rscript version (or `""`).
4. **Invalid JSON.** The detail after `Invalid JSON: ` is Python's parser message (the R edition's is jsonlite's).
5. **`int()` wording.** Fixed to Python 3.10+'s wording on every interpreter, as the R edition writes it.
6. **Settings `rInfo`.** `home`, `rscript` and `version` describe the Rscript found on PATH (Windows: also `%ProgramFiles%\R` and `%LOCALAPPDATA%\Programs\R`), since there is no running R.
7. **Non-ASCII file names.** Work. (In the R edition a study containing a non-ASCII file or folder name fails to scan with a 500 under a UTF-8 locale: `order(tolower(x), method = "radix")` rejects native-encoded names.)

## Not verifiable from the build machine

Built and tested on Linux with Python 3.13 and 3.9, R 4.3.3 as the oracle. Repeat on the target:

- **Windows.** `procs.py` Job Objects, detached workers, quoted `C:\Program Files\…\sas.exe`, CRLF run scripts, `ntpath` rules.
- **Posit Connect.** Identity header and worker survival on content restart (`docs/deployment.md`).
- **Performance.** The 50 MB log budget (3 s) is machine-dependent: on the 2-core build container both editions took about 3 s (R 2.8–3.3 s, Python 3.0–3.2 s).
