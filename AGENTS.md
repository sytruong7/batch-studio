# AGENTS.md — Batch Studio

Two editions of one app live here. Work inside one edition's folder and read its own AGENTS.md first:

- `r/` — R Shiny edition (`r/AGENTS.md`). The reference for API behaviour and JSON shapes.
- `python/` — Python edition, standard library only (`python/AGENTS.md`).

Rules that span both:

- A change to behaviour, an API reply or `www/` is made in both editions (see CONTRIBUTING.md). `www/` differs only in the edition head lines and bridge scripts that `tools/check_www_parity` allows.
- After an intentional UI change, refresh `r/tools/www_manifest.json` with `Rscript tools/check_www_parity.R --write-manifest` and copy it to `python/tools/www_manifest.json`.
- Goldens in `python/tests/parity/` and `r/tests/parity/` are generated. Never hand-edit them.
- No real SAS in tests, no real study data, no personal paths in fixtures.
- Run the tests for the files you changed first; run each edition's full suite once at the end.
