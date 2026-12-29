# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Fake SAS for tests and demos. Never needs a SAS licence.

    python fake_sas.py -sysin prog.sas -log prog.log [-print prog.lst] [other options ignored]

Reads an optional header in the program:
    /* fake: sleep=0.3 exit=0 error=0 warn=2 */
then writes a SAS-like log:
  * NOTE: Libref blocks for LIBNAME statements in the program and in any
    setup.sas found in a parent folder,
  * the program echoed with line numbers,
  * NOTE lines for each permanent dataset read and written (DATA, SET/MERGE,
    PROC SQL CREATE TABLE / FROM / JOIN), so log evidence works after a run,
  * an ERROR line when error=1, WARNING lines when warn > 0, and a real time line.
It writes the first half of the log, sleeps, then the rest, so tailing can be
seen. Exits with exit=<n> (default 0, or 2 when error=1).
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

DS = r"[A-Za-z_]\w*\.[A-Za-z_]\w*"


def arg(argv, name, default=""):
    lowered = [a.lower() for a in argv]
    if name in lowered:
        index = lowered.index(name)
        if index + 1 < len(argv):
            return argv[index + 1]
    return default


def header(text):
    match = re.search(r"/\*\s*fake:([^*]*)\*/", text)
    values = {}
    if match:
        for part in match.group(1).split():
            if "=" in part:
                key, value = part.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def librefs(program: Path, text: str):
    found = {}
    for parent in [program.parent, *program.parents]:
        setup = parent / "setup.sas"
        if setup.is_file():
            for lib, path in re.findall(r"libname\s+(\w+)\s+[\"']([^\"']+)[\"']", setup.read_text(), re.I):
                found.setdefault(lib.upper(), path)
            break
    for lib, path in re.findall(r"libname\s+(\w+)\s+[\"']([^\"']+)[\"']", text, re.I):
        found[lib.upper()] = path
    return found


def main(argv):
    program = Path(arg(argv, "-sysin"))
    log = Path(arg(argv, "-log", str(program.with_suffix(".log"))))
    listing = arg(argv, "-print")
    text = program.read_text(encoding="utf-8", errors="replace")
    opts = header(text)
    sleep = float(opts.get("sleep", "0") or 0)
    error = opts.get("error", "0") == "1"
    code = int(opts.get("exit", "2" if error else "0"))
    body = re.sub(r"/\*.*?\*/", "", text, flags=re.S)

    first = ["1                                    The SAS System",
             "", "NOTE: Fake SAS 9.4 for Batch Studio tests.", ""]
    for lib, path in librefs(program, text).items():
        first += [f"NOTE: Libref {lib} was successfully assigned as follows:",
                  "      Engine:        V9", f"      Physical Name: {path}"]
    for number, line in enumerate(text.splitlines(), start=1):
        first.append(f"{number:<10} {line}")
    log.write_text("\n".join(first) + "\n", encoding="utf-8")
    time.sleep(sleep)

    rest = []
    for ds in re.findall(rf"\b(?:set|merge|from|join|data\s*=)\s*({DS})", body, re.I):
        rest.append(f"NOTE: There were 10 observations read from the data set {ds.upper()}.")
    for ds in re.findall(rf"^\s*data\s+({DS})", body, re.I | re.M):
        rest.append(f"NOTE: The data set {ds.upper()} has 10 observations and 5 variables.")
    for ds in re.findall(rf"create\s+table\s+({DS})", body, re.I):
        rest.append(f"NOTE: Table {ds.upper()} created, with 10 rows and 5 columns.")
    if error:
        rest += ["ERROR: Fake failure requested by the program header.",
                 "NOTE: The SAS System stopped processing this step because of errors."]
    for i in range(int(opts.get("warn", "0"))):
        rest.append(f"WARNING: Fake warning {i + 1} requested by the program header.")
    rest += ["NOTE: DATA statement used (Total process time):",
             f"      real time           {sleep:.2f} seconds",
             "      cpu time            0.01 seconds"]
    with open(log, "a", encoding="utf-8") as handle:
        handle.write("\n".join(rest) + "\n")
    if listing:
        Path(listing).write_text(f"Fake listing for {program.name}\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
