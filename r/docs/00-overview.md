# 00 · Current Architecture (R Shiny edition)

This describes the current R edition.

## Request path

```
bs-app.js  fetch('/api/runs/r-…')                    unchanged Python-edition code
   │ window.fetch, wrapped by www/js/bs-shiny-bridge.js
   ▼ Shiny.setInputValue('bs_api', {id, method, path, body}, {priority: 'event'})
app.R  observeEvent(input$bs_api) → bs_handle_request(ctx, req, session)
   ▼
R/api_dispatch.R  bs_route(): identity, server roots, admin check, run launch/cancel, schedules
   ├─ engine "r"      → R/api_native.R → store / classify / sasdeps / saslog / runner / scheduler
   └─ engine "python" → R/py_bridge.R → python/api.py dispatch_text() through reticulate
   ▼
reply {id, status, json} | {id, status, text, contentType, filename} | {id, status, href}
   ▼ session$sendCustomMessage('bs-api-reply', reply)
bs-shiny-bridge.js → new Response(…) → bs-app.js continues
```

- **Large replies.** A reply over 1 MB, such as a 50,000-line log, is registered with `session$registerDataObj`. The bridge then fetches it over plain HTTP.
- **Queue.** The bridge sends one request at a time. If an identical GET is already queued, it shares that request, and each caller gets its own copy of the `Response`.
- **Shiny's form and input quirks.** The bridge neutralises all three: submit-button mode, cancelled dialog-form submits, and input bindings.

## Process model

| Concern | How |
|---|---|
| Executing a run | A detached `Rscript bs_cli.R run-worker <runfile>` (engine r) or `python python/batch_studio.py run-worker <runfile>` (engine python). It is started with `processx` (`cleanup = FALSE, supervise = FALSE`); on POSIX it is wrapped in `sh -c "trap '' INT HUP; exec …"`. It survives a closed tab, the end of the session and stopping the app (tested with SIGINT to the app's process group) |
| Progress | `GET api/runs/{id}` reads the record file. Only the worker writes it, atomically |
| One active run per study | `runs/<hash>/active.lock`, created with exclusive create (`file(open = "wx")`). A lock whose worker PID is dead on this host is reclaimed, and that run's unfinished rows become `Error · worker stopped` |
| Cancel | `runs/<hash>/<runId>.cancel`. The worker sees it within 0.2 s, sends SIGTERM to the SAS process, waits 5 s, then runs `kill_tree()`. After 6 s, the app kills a worker that is still alive and finishes the record itself |
| Scheduler | `later::later` in the app process, re-armed by every tick and by `bs_scheduler_poke()` after an edit. There is a missed-run pass at start-up. `schedules/<hash>.<id>.<due>.firing` (exclusive create) makes each due time fire once across R processes |
| Off-app firing | cron or Task Scheduler with `Rscript bs_cli.R [--data-dir D] run --schedule <id>`, or a Posit Connect scheduled document (the OS-command dialog's "Posit Connect" tab) |

## Engines

- **`r` (default).**
  - It is a line-for-line port of `python/*.py`.
  - Every reply matches the Python edition's golden replies in `tests/parity/`.
  - Parsing is vectorised: no per-line or per-character loops. `saslog` loads a 50 MB, 1.1 M-line log in about the time Python takes on the same machine. Statement splitting works on bytes.
- **`python`.**
  - `python/api.py` holds the Python edition's router, moved out of `Handler` unchanged. It is called with JSON text in and JSON text out.
  - R still owns identity, the run lock, launching and cancelling runs, and the scheduler loop. Runs never start inside the embedded interpreter.
- **`auto`.** Uses Python if reticulate and Python 3.9+ are available, otherwise R.

## Shape rules for R replies (`R/json.R`)

`bs_to_json()` writes JSON with these rules, so that it serialises as the Python edition does:

| R value | JSON |
|---|---|
| Unnamed list | Array (`bs_arr()` turns a vector into one) |
| Named list | Object (`bs_obj()` is `{}`) |
| Length-1 atomic | Scalar (wrap it in `I()` to force an array) |
| `NULL` / `NA` | `null` |
| Integer | `3` |
| Double | Python float repr (`0.0`, `1e-05`) |
| String | Escaped like `json.dumps(ensure_ascii=False)` |

Sorting uses `method = "radix"` (code-point order). Regexes are PCRE with `(*UCP)`, so `\w`, `\s` and `\b` behave like Python's `re`.

## Security on shared servers

- **`BATCH_STUDIO_SERVER_ROOTS`.**
  - Browse, scan, plan, program, log, run and schedule paths must resolve, after symlinks, inside one of these roots. Otherwise the request gets a 403.
  - Browse starts at the first root, and its `parent` is blank at a root's top.
- **`BATCH_STUDIO_USERS`.** Excluded users see an "Access denied" dialog and receive a 403 on API calls. Acknowledging the dialog ends the session.
- **`BATCH_STUDIO_ADMINS`.** Only these users may `POST api/config/settings`, which includes the SAS command.
- **Identity.** `whoami` and the run record's `user` field use `session$user` when available, then the trusted proxy header configured in `BATCH_STUDIO_USER_HEADER`, then the OS account.

## Design decisions

1. **`--root`.** It keeps the Python meaning: pre-allow a study folder. The allowlist is a separate setting, `--server-roots` / `BATCH_STUDIO_SERVER_ROOTS`. Making `--root` an allowlist would have changed desktop behaviour.
2. **Overlap history.** A schedule that overlaps an active run is logged as `skipped-overlap`, with the active run id.
3. **`run --schedule <id>` (CLI).** Like the Python CLI, it starts the run and waits for it, but leaves the schedule's history alone. A per-minute firing lock stops a duplicate cron and Connect firing.
4. **The cron / Task Scheduler command.** It adds `--data-dir <dir>` when the data folder is not the OS default, so a server's `BATCH_STUDIO_DATA_DIR` is not lost.
5. **The Python engine's worker.** The bundled `python/batch_studio.py run-worker` command uses `runner.run_record_file()` to turn `<runId>.cancel` into `cancel()` and release `active.lock`.
6. **Windows quotes in the SAS command.** `split_command` keeps Python's `shlex(posix=False)` result in the record. The R worker removes surrounding quotes from each token at launch, so `"C:\Program Files\…\sas.exe"` starts.
7. **`version.python` under engine r.** It reads `not used (R x.y.z)`, so the About dialog stays truthful without a JS change. The reply also carries `edition`, `engine` and `r`.

## Not verifiable from the build machine

The code was built and tested on Linux with R 4.3.3 and shiny 1.8.0. Repeat these checks on the target:

- **Windows.** Path handling (`ntpath` rules), `windows_detached_process` workers and `kill_tree()`.
- **Posit Connect.** Worker survival when content restarts (`docs/deployment.md`).
- **The pinned versions.** R 4.2.3 and shiny 1.12.1: run `Rscript tools/check_env.R`.
