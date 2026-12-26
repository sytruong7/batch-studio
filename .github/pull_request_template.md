## What and why

<!-- One topic per pull request. Link the issue: Fixes #123 -->

## Checklist

- [ ] The change is made in both editions, or it is an engine-only fix (see CONTRIBUTING.md).
- [ ] Tests added or updated for the change.
- [ ] R: `Rscript tools/run_r_tests.R && Rscript tools/run_js_tests.R && Rscript tools/check_www_parity.R` pass.
- [ ] Python: `python3 tools/run_tests.py && python3 tools/run_js_tests.py && python3 tools/check_www_parity.py` pass.
- [ ] UI change: browser tests and `walk_screens.py --edition both` pass.
- [ ] A line in both `CHANGELOG.md` files for a user-visible change.
- [ ] No real study data, credentials or personal paths in the change.
