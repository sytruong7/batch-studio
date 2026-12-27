# AGENTS.md — Batch Studio R Shiny edition

## What this is
The R Shiny edition of Batch Studio. It serves **Batch Studio's `www/`**, derived from the Python edition, and answers its `/api/*` calls through a Shiny websocket bridge. The architecture is `docs/00-overview.md`.

- R 4.2.3+, shiny 1.12.1 targeted, pin packages as `docs/deployment.md` describes. Allowed packages: shiny, httpuv (installed with shiny), jsonlite, digest, processx, ps, later, testthat, withr, reticulate (optional). **Nothing else.**
- `www/` is Batch Studio's own UI; `Rscript tools/check_www_parity.R` compares it against `tools/www_manifest.json` while enforcing the Shiny head edits and required files. Refresh the manifest with `--write-manifest` after intentional UI changes.

## Reference material
- `../python/`: the Python edition — the behaviour and JSON reference (read-only).
- `python/`: the bundled Python engine, including `api.py` and the `run-worker` command in `python/batch_studio.py`. It is maintained separately from the Python edition's `batchstudio/` package. Regenerate the goldens when it changes.
- `tests/parity/*.json`: golden replies written by `python3 tools/make_parity_goldens.py`. **Never hand-edit.**

## Commands
```bash
Rscript run_batch_studio.R --no-open --port 8850               # smoke start
Rscript -e 'testthat::test_file("tests/testthat/test-<x>.R")'  # one R test file
Rscript tools/run_r_tests.R <filter>                           # matching R test files
node tests/js/test_<x>.js                                      # one JS test
Rscript tools/check_www_parity.R                               # compare www/ with the Batch Studio manifest
Rscript tools/check_www_parity.R --write-manifest              # refresh after intentional UI changes
```
Full suite (run by the user): `Rscript tools/run_r_tests.R && Rscript tools/run_js_tests.R && Rscript tools/check_www_parity.R`

## Rules
- **JSON shape parity is the contract.** Write JSON only with `bs_to_json()` (`R/json.R`). Collections are unnamed lists (`bs_arr()`), empty objects are `bs_obj()`, counts are integers. Compare with the goldens.
- **Sorting.** `order(..., method = "radix")` / `bs_sort_str()`. Never locale sort.
- **Regex.** PCRE only (`perl = TRUE`), with `(*UCP)` where Python's `\w \s \b \d` are involved.
- **No long work in the Shiny process.** SAS runs only in worker processes (`bs_cli.R run-worker`).
- **No SAS in tests.** Use `tests/fixtures/fake_sas.R` (or `fake_sas.py` for the Python engine).
- **No suppressions.** No `suppressWarnings()` around logic, no `try()` without handling, no `skip()` except the documented perf and reticulate guards.
- **Atomic JSON writes.** `bs_write_json()`: temp file, then rename, with a copy fallback.
- **Non-ASCII in R sources** only as `\uXXXX` escapes (never mixed with octal/hex escapes in one literal).
- Keep the Apache-2.0 attribution (Meta-Xceed, Inc.) on files that follow Migrate Studio.
