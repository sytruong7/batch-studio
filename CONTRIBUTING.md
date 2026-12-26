# Contributing to Batch Studio

Thanks for helping. Bug reports, fixes, tests and documentation are all welcome.

## Before you start

- Search the [issues](https://github.com/sytruong7/batch-studio/issues) first. For a larger change, open an issue to agree the approach before writing code.
- Read the `AGENTS.md` of the edition you are changing (`r/AGENTS.md`, `python/AGENTS.md`). It lists the rules the code follows and the commands to run.

## The parity rule

Batch Studio ships as two editions that must behave the same. A pull request that changes behaviour, an API reply or the UI changes **both** editions:

- **UI (`www/`).** Make the change in both `r/www/` and `python/www/`, then refresh the manifest in one edition and run the check in both:
  ```sh
  cd r && Rscript tools/check_www_parity.R --write-manifest
  cp tools/www_manifest.json ../python/tools/www_manifest.json
  cd ../python && python3 tools/check_www_parity.py
  ```
- **API replies.** The R edition is the reference. Change R first, re-record the goldens with `python/tools/make_r_goldens.R`, then make the Python edition match. Never hand-edit files in `tests/parity/`.
- **Engine-only fixes** (a bug in one edition's port) need only that edition, plus a test that would have caught it.

If you can only work in one language, say so in the pull request and a maintainer will help with the other edition.

## Tests

Run the tests for the files you changed first, then the full suites once before you push:

```sh
(cd r && Rscript tools/run_r_tests.R && Rscript tools/run_js_tests.R && Rscript tools/check_www_parity.R)
(cd python && python3 tools/run_tests.py && python3 tools/run_js_tests.py && python3 tools/check_www_parity.py)
```

UI changes should also pass the browser tests (`python/tests/e2e/run_e2e.py`, and `--edition r --r-app ../r` for the R edition) and the screen walkthrough (`python/tests/e2e/walk_screens.py --edition both`).

Tests never run real SAS. Use `tests/fixtures/fake_sas.R` or `fake_sas.py`.

## Style

- Python edition: standard library only at runtime, Python 3.9 syntax.
- R edition: only the packages listed in `r/AGENTS.md`; no new dependencies without discussion.
- Keep changes focused. No repository-wide reformatting.
- Keep the Apache-2.0 headers on files that have them.
- Add one line to both `CHANGELOG.md` files for a user-visible change.

## Pull requests

- One topic per pull request, with a short description of what changed and why.
- Link the issue it fixes.
- CI must pass.

By contributing, you agree that your contribution is licensed under the Apache License, Version 2.0, as described in section 5 of the [LICENSE](LICENSE).
