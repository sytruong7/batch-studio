# AGENTS.md — Batch Studio Python edition

## What this is
The Python edition of Batch Studio. It serves the R edition's `www/` (plus `js/bs-py-bridge.js`) from a standard-library WSGI server and answers `/api/*` in Python. The architecture is `docs/00-overview.md`.

- Python 3.9+, **standard library only** at runtime. Tests use `unittest`. No third-party packages.
- `../r/` is the behaviour and JSON reference (read-only). Each module names its R source (`R: bs_...`).
- `www/` is Batch Studio's UI; `python3 tools/check_www_parity.py` compares it with `tools/www_manifest.json` (the R edition's). Copy UI changes from the R edition, then re-run it.

## Commands
```bash
python3 run_batch_studio.py --no-open --port 8852     # smoke start
python3 tools/run_tests.py [filter]                   # unittest modules matching filter
node tests/js/test_<x>.js                             # one JS test
python3 tools/check_www_parity.py                     # www/ against the manifest
python3 tests/parity_replay.py [case ...]             # replay goldens with a readable report
python3 tools/engine_corpus.py check                  # parsers against the R oracle corpus
python3 tests/e2e/run_e2e.py [--coverage] [Tnn ...]   # browser tests (Playwright); see tests/e2e/TEST_PLAN.md
python3 tests/e2e/walk_screens.py --edition both      # screen walkthrough with sample/, both editions
```
Full suite: `python3 tools/run_tests.py && python3 tools/run_js_tests.py && python3 tools/check_www_parity.py`

## Rules
- **Parity with the R edition is the contract.** Build reply dicts in the R code's key order; keep ints as ints and doubles as floats; copy error messages verbatim. Prove changes with the goldens (`tests/parity/`), recorded from R by `tools/make_r_goldens.R` and `tools/engine_oracle.R`. **Never hand-edit goldens.**
- **Sorting.** Plain `sorted()` (code-point order, R's `method = "radix"`); `key=str.lower` where R uses `bs_order_lower`.
- **No long work in the web process.** Programs run only in worker processes (`bs_cli.py run-worker`).
- **API handlers run under `ctx.lock`** (one at a time, like a Shiny session), except the lock-free routes in `api.LOCK_FREE`.
- **No SAS in tests.** Use `tests/fixtures/fake_sas.py`.
- **Atomic JSON writes** with `store.write_json()` (temp file, then `os.replace`, copy fallback).
- Python 3.9 syntax: no backslashes inside f-string expressions, no `match`, no `X | Y` types at runtime.
- Keep the Apache-2.0 attribution (Meta-Xceed, Inc.) on files that follow Migrate Studio.
