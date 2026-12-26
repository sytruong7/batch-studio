#!/usr/bin/env python3
# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Check www/ against Batch Studio's SHA-256 manifest (the R edition's tools/www_manifest.json).

    python3 tools/check_www_parity.py                     compare with tools/www_manifest.json
    python3 tools/check_www_parity.py --ref ../r/www   compare with another www folder
    python3 tools/check_www_parity.py --write-manifest    refresh after an intentional UI change

The Python edition's www/ is the R edition's byte for byte, except:
  * index.html head edits: no Shiny {{ headContent() }}, the edition marker,
    and js/bs-py-bridge.js instead of js/bs-shiny-bridge.js;
  * js/bs-py-bridge.js replaces js/bs-shiny-bridge.js.
Edition lines (the same set the R checker strips) are removed from index.html
before hashing, so both editions hash index.html identically.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WWW = os.path.join(APP, "www")
MANIFEST = os.path.join(APP, "tools", "www_manifest.json")
NEW_FILES = {"js/bs-py-bridge.js", "css/bs-shiny.css", "js/bs-charts.js", "js/vendor/chart.umd.min.js",
             "js/vendor/chart.js.LICENSE"}
REF_ONLY = {"js/bs-shiny-bridge.js"}
EDIT_LINES = {
    "{{ headContent() }}",
    '<script src="js/vendor/chart.umd.min.js"></script>',
    '<script src="js/bs-charts.js"></script>',
    '<script>window.BATCH_STUDIO_EDITION = "r-shiny"; window.BATCH_STUDIO_ENGINE = "{{ engine }}";</script>',
    '<script>window.BATCH_STUDIO_EDITION = "python"; window.BATCH_STUDIO_ENGINE = "python";</script>',
    '<link rel="stylesheet" href="css/bs-shiny.css">',
    '<script src="js/bs-shiny-bridge.js"></script>',
    '<script src="js/bs-py-bridge.js"></script>',
}
REQUIRED_LINES = [
    '<script>window.BATCH_STUDIO_EDITION = "python"; window.BATCH_STUDIO_ENGINE = "python";</script>',
    '<link rel="stylesheet" href="css/bs-shiny.css">',
    '<script src="js/bs-py-bridge.js"></script>',
    '<script src="js/vendor/chart.umd.min.js"></script>',
    '<script src="js/bs-charts.js"></script>',
]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_index_lines(path: str):
    raw = open(path, "rb").read().decode("utf-8")
    css_link = re.compile(r'(<link rel="stylesheet" href="css/bs-shiny\.css)\?v=[0-9]+(">)')
    return [css_link.sub(r"\1\2", line) if css_link.fullmatch(line) else line for line in raw.split("\n")]


def stripped_index(path: str) -> bytes:
    kept = [line for line in read_index_lines(path) if line not in EDIT_LINES]
    text = "\n".join(kept)
    return text.encode("utf-8")


def listing(www: str):
    out = []
    for folder, dirs, files in os.walk(www):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.startswith("."):
                continue
            out.append(os.path.relpath(os.path.join(folder, f), www).replace(os.sep, "/"))
    return sorted(out)


def file_hash(www: str, rel: str) -> str:
    path = os.path.join(www, *rel.split("/"))
    return sha(stripped_index(path)) if rel == "index.html" else sha(open(path, "rb").read())


def main(argv) -> int:
    problems = []
    index_lines = read_index_lines(os.path.join(WWW, "index.html"))
    for line in REQUIRED_LINES:
        if line not in index_lines:
            problems.append(f"index.html is missing the edit: {line}")
    if any("{{" in ln for ln in index_lines):
        problems.append("index.html must not contain Shiny template markers")
    files = listing(WWW)
    for f in NEW_FILES:
        if f not in files:
            problems.append(f"missing new file: {f}")
    if "--write-manifest" in argv:
        if problems:
            print("www parity FAILED\n" + "".join(f"  {p}\n" for p in problems), end="")
            return 1
        hashes = {f: file_hash(WWW, f) for f in files if f not in NEW_FILES}
        with open(MANIFEST, "w", encoding="utf-8") as handle:
            json.dump(hashes, handle, indent=2)
            handle.write("\n")
        print(f"Wrote Batch Studio www manifest: {len(hashes)} files")
        return 0
    if "--ref" in argv:
        ref = argv[argv.index("--ref") + 1]
        print(f"Reference: {os.path.realpath(ref)}")
        expected = {f: file_hash(ref, f) for f in listing(ref) if f not in NEW_FILES and f not in REF_ONLY}
    else:
        print(f"Reference: {MANIFEST}")
        with open(MANIFEST, encoding="utf-8") as handle:
            expected = json.load(handle)
    for f, digest in expected.items():
        if f not in files:
            problems.append(f"missing: {f}")
        elif file_hash(WWW, f) != digest:
            problems.append(f"changed: {f}")
    extra = [f for f in files if f not in expected and f not in NEW_FILES]
    problems += [f"unexpected file: {f}" for f in extra]
    if problems:
        print("www parity FAILED\n" + "".join(f"  {p}\n" for p in problems), end="")
        return 1
    print(f"www parity OK: {len(expected)} files match; Python-edition head edits and required files verified")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
