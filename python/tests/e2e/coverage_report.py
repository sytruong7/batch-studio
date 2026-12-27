# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Turns the coverage data of an E2E run into FUNCTION_COVERAGE.md: every Python
function of the app and whether the browser tests reached it.

A function counts as reached when its first statement ran (the `def` line
itself runs at import, so it says nothing).
"""

from __future__ import annotations

import ast
import site
import sys
from pathlib import Path

PTH_NAME = "zz_batchstudio_e2e_coverage.pth"


def install_hook() -> Path:
    """A .pth file so every Python process started with COVERAGE_PROCESS_START
    (the server and its detached run workers) records coverage."""
    target = Path(site.getsitepackages()[0]) / PTH_NAME
    target.write_text("import coverage; coverage.process_startup()\n", encoding="utf-8")
    return target


def remove_hook():
    for d in site.getsitepackages():
        p = Path(d) / PTH_NAME
        if p.exists():
            p.unlink()


def functions(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = child.body
                if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                        and isinstance(body[0].value.value, str) and len(body) > 1:
                    body = body[1:]
                out.append((prefix + child.name, child.lineno, body[0].lineno))
                visit(child, prefix + child.name + ".")
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")
    visit(tree, "")
    return out


def write(out: Path, app: Path):
    import coverage
    cov = coverage.Coverage(data_file=str(out / ".coverage"))
    cov.combine(data_paths=[str(out)], strict=False)
    data = cov.get_data()
    executed = {str(Path(f).resolve()): set(data.lines(f) or []) for f in data.measured_files()}
    files = sorted((app / "batchstudio").glob("*.py")) + [app / "bs_cli.py", app / "run_batch_studio.py", app / "wsgi.py"]
    rows, total, hit = [], 0, 0
    per_module = []
    for f in files:
        fns = functions(f)
        lines = executed.get(str(f.resolve()), set())
        mod_hit = 0
        for name, def_line, first in fns:
            reached = first in lines
            total += 1
            hit += reached
            mod_hit += reached
            rows.append((f.relative_to(app).as_posix(), name, def_line, reached))
        if fns:
            per_module.append((f.relative_to(app).as_posix(), mod_hit, len(fns)))
    md = ["# Function coverage of the end-to-end tests", "",
          f"The browser tests reached **{hit} of {total} functions ({hit * 100 // max(total, 1)}%)** in the server "
          "and its run workers.",
          "",
          "Functions that were not reached are mostly:",
          "",
          "- command-line-only code (`bs_cli.py`), which `tests/test_cli.py` covers;",
          "- Windows-only branches in `procs.py`;",
          "- the scheduler's clock firing, which `tests/test_scheduler.py` covers;",
          "- error paths.",
          "",
          "| Module | Reached | Functions |", "|---|---|---|"]
    md += [f"| `{m}` | {h} | {n} |" for m, h, n in per_module]
    md += ["", "## Every function", "", "| Module | Function | Line | Reached |", "|---|---|---|---|"]
    md += [f"| `{m}` | `{n}` | {ln} | {'yes' if r else '**no**'} |" for m, n, ln, r in rows]
    (out / "FUNCTION_COVERAGE.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"function coverage: {hit}/{total}", file=sys.stderr)
    return hit, total
