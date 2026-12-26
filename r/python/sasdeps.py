# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - SAS dependency engine.

Reads SAS programs and their logs, records which permanent datasets each
program reads and writes, and turns that into a safe re-run order.

Evidence comes from two places and is merged per program:

  * LOG    what the program did the last time it ran. NOTE patterns from
           DoLoup's Data Flow patterns with
           PROC APPEND's real wording added, plus libref -> Physical Name.
  * SOURCE what the program says it will do: never-run programs and PROC SQL
           reads, which SAS does not log.

Ordering follows DoLoup's dependency ordering:
producer -> consumer edges, Tarjan components so a cycle runs as one block,
then Kahn with a stable tie-break - here (class, domain group, domain position,
QC flag, name). Waves group programs whose producers have all finished.

Standard library only.
"""

from __future__ import annotations

import hashlib
import heapq
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

import classify as cls_mod

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

SYSTEM_LIBREFS = {"WORK", "SASHELP", "SASUSER", "MAPS", "MAPSGFK", "MAPSSAS", "WEBWORK"}
LINE_NUMBER_PREFIX = re.compile(r"^\d+\s+")
DS_NAME = r"[A-Za-z_][A-Za-z0-9_]{0,31}"
DS_REF = rf"{DS_NAME}(?:\.{DS_NAME})?"
TWO_LEVEL = rf"({DS_NAME})\.({DS_NAME})"
DEFAULT_SETUP_NAMES = frozenset({"setup.sas", "autoexec.sas"})
SKIP_DIRS = {"debug", ".batchstudio", "_to_delete", "__pycache__", ".git"}


def strip_line_number(line: str) -> str:
    """SAS echoes source with a leading line number; DoLoup strips it the same way."""
    return LINE_NUMBER_PREFIX.sub("", line, count=1) if line[:1].isdigit() else line


def norm_path(raw: str) -> str:
    """Comparable form of a folder path: forward slashes, no trailing slash, lower-case."""
    text = str(raw or "").strip().strip("'\"").replace("\\", "/")
    if not text:
        return ""
    unc = text.startswith("//")
    text = os.path.normpath(text).replace("\\", "/")
    if unc and not text.startswith("//"):
        text = "/" + text
    return text.rstrip("/").lower()


@dataclass(frozen=True)
class DatasetRef:
    libref: str          # upper case; "WORK" for one-level names
    member: str          # upper case
    physical: str = ""   # normalised folder path when the libref is known

    @property
    def key(self) -> str:
        """A physical folder beats a libref: two programs may point different
        librefs at one folder, and a LIBREF.MEMBER key misses that edge."""
        if self.physical:
            return f"{self.physical}/{self.member.lower()}"
        return f"{self.libref}.{self.member}"

    @property
    def label(self) -> str:
        return f"{self.libref}.{self.member}"

    @property
    def is_temporary(self) -> bool:
        return self.libref in SYSTEM_LIBREFS


@dataclass
class Evidence:
    ref: DatasetRef
    sources: Set[str]    # {"log"}, {"source"} or both
    line: int            # first line seen (source line when the source declares it)

    @property
    def source(self) -> str:
        return "both" if len(self.sources) > 1 else next(iter(self.sources))


@dataclass
class ProgramDeps:
    name: str
    path: str
    reads: Dict[str, Evidence] = field(default_factory=dict)
    writes: Dict[str, Evidence] = field(default_factory=dict)
    io: List[Tuple[int, str, DatasetRef]] = field(default_factory=list)   # every source occurrence
    log_path: str = ""
    log_used: bool = False
    log_state: str = "none"                                                # current | stale | none
    warnings: List[str] = field(default_factory=list)
    ods_outputs: List[Dict[str, str]] = field(default_factory=list)

    def add(self, kind: str, ref: DatasetRef, source: str, line: int) -> None:
        if ref.is_temporary or not ref.member:
            return
        if source == "source":
            self.io.append((line, kind, ref))
        bucket = self.reads if kind == "read" else self.writes
        existing = bucket.get(ref.key)
        if existing is None:
            bucket[ref.key] = Evidence(ref, {source}, line)
        else:
            existing.sources.add(source)

    def writes_librefs(self) -> Set[str]:
        return {ev.ref.libref for ev in self.writes.values()}


# ---------------------------------------------------------------------------
# 1. Log evidence
# ---------------------------------------------------------------------------

LOG_PATTERNS = {
    "read": re.compile(rf"^NOTE: There (?:were|was) \d+ observations? read from the data set {TWO_LEVEL}", re.I),
    "write": re.compile(rf"^NOTE: The data set {TWO_LEVEL} has \d+ observations? and \d+ variables?", re.I),
    "sql": re.compile(rf"^NOTE: Table {TWO_LEVEL} created, with \d+ rows? and \d+ columns?", re.I),
    # PROC APPEND logs "Appending A to B." then "N observations added." DoLoup's
    # "were appended to" pattern does not match that wording.
    "append": re.compile(rf"^NOTE: Appending {TWO_LEVEL} to {TWO_LEVEL}\.", re.I),
    "copy": re.compile(rf"^NOTE: Copying {TWO_LEVEL} to {TWO_LEVEL}", re.I),
    "libref": re.compile(rf"^NOTE: Libref ({DS_NAME}) was successfully assigned as follows:", re.I),
    "physical": re.compile(r"^\s*Physical Name:\s*(.+?)\s*$", re.I),
    # ODS outputs - Output Status column, never program edges (DoLoup).
    "rtf": re.compile(r"^NOTE: Writing (?:TAGSETS\.)?RTF Body file:\s*(.*)$", re.I),
    "pdf": re.compile(r"^NOTE: Writing ODS PDF output to DISK:\s+(.+)$", re.I),
}


def parse_log(log_text: str, deps: ProgramDeps) -> None:
    """Add LOG evidence. Librefs resolve to the latest assignment above the
    NOTE - DoLoup's _find_libref_physical_path walks upward; a running map
    gives the same answer in one pass."""
    librefs: Dict[str, str] = {}
    pending_libref = ""
    lines = log_text.splitlines()
    for number, raw in enumerate(lines, start=1):
        line = strip_line_number(raw).strip()
        if not line:
            continue
        match = LOG_PATTERNS["libref"].match(line)
        if match:
            pending_libref = match.group(1).upper()
            continue
        if pending_libref:
            match = LOG_PATTERNS["physical"].match(line)
            if match:
                librefs[pending_libref] = norm_path(match.group(1))
                pending_libref = ""
                continue

        def ref(lib: str, mem: str) -> DatasetRef:
            lib = lib.upper()
            return DatasetRef(lib, mem.upper(), librefs.get(lib, ""))

        matched = False
        for kind in ("read", "write", "sql"):
            match = LOG_PATTERNS[kind].match(line)
            if match:
                deps.add("read" if kind == "read" else "write", ref(*match.groups()), "log", number)
                matched = True
                break
        if matched:
            continue
        for kind in ("append", "copy"):
            match = LOG_PATTERNS[kind].match(line)
            if match:
                src_lib, src_mem, dst_lib, dst_mem = match.groups()
                deps.add("read", ref(src_lib, src_mem), "log", number)
                deps.add("write", ref(dst_lib, dst_mem), "log", number)
                matched = True
                break
        if matched:
            continue
        for kind in ("rtf", "pdf"):
            match = LOG_PATTERNS[kind].match(line)
            if match:
                path = match.group(1).strip()
                if not path and number < len(lines):        # path wrapped to next line
                    path = strip_line_number(lines[number]).strip()
                path = path.rstrip(").").strip()
                if path:
                    deps.ods_outputs.append({"kind": kind, "path": path})
                break


# ---------------------------------------------------------------------------
# 2. Source evidence
# ---------------------------------------------------------------------------

BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
STATEMENT_COMMENT = re.compile(r"(^|;)(\s*%?\*[^;]*;)", re.M)
STEP_END = re.compile(r"^(run|quit)(\s+cancel)?$", re.I)
DATASET_TOKEN = re.compile(rf"(?<![\w.&]){DS_REF}(?![\w.])")
OPTION_KEYWORDS = {"END", "NOBS", "POINT", "KEY", "INDSNAME", "CUROBS", "OPEN", "_NULL_",
                   "_LAST_", "_DATA_", "VIEW", "PGM"}


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def split_statements(source: str) -> List[Tuple[int, str]]:
    """Split SAS source into (line, statement) pairs on semicolons outside quotes."""
    text = BLOCK_COMMENT.sub(_blank, source)
    text = STATEMENT_COMMENT.sub(lambda m: m.group(1) + re.sub(r"[^\n]", " ", m.group(2)), text)
    out: List[Tuple[int, str]] = []
    buf: List[str] = []
    quote = ""
    line = start = 1
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
        elif ch == ";":
            statement = "".join(buf).strip()
            if statement:
                out.append((start, " ".join(statement.split())))
            buf = []
        elif buf or not ch.isspace():
            if not buf:
                start = line
            if ch in "'\"":
                quote = ch
            buf.append(ch)
        if ch == "\n":
            line += 1
    return out


def strip_dataset_options(text: str) -> str:
    """Remove (keep=...) style option lists so only dataset names remain."""
    depth = 0
    out = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def dataset_names(text: str) -> List[str]:
    """Dataset names in a DATA/SET/MERGE list, skipping END= style options."""
    text = re.sub(r"\b\w+\s*=\s*\S+", " ", strip_dataset_options(text))
    return [tok for tok in DATASET_TOKEN.findall(text) if tok.upper() not in OPTION_KEYWORDS]


def resolve_macro_vars(text: str, macro_vars: Dict[str, str]) -> str:
    """Resolve &name and &name. from simple %let statements; leave the rest."""
    def repl(match: re.Match) -> str:
        return macro_vars.get(match.group(1).upper(), match.group(0))
    return re.sub(r"&(\w+)\.?", repl, text)


def parse_source(source: str, deps: ProgramDeps,
                 shared_librefs: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Add SOURCE evidence to deps and return the libref map the program defines.

    shared_librefs carries assignments made in setup.sas / autoexec.sas.
    """
    librefs = dict(shared_librefs or {})
    macro_vars: Dict[str, str] = {}
    step = ""                 # "data", "sql", "proc:<name>" or ""

    def ref(token: str) -> DatasetRef:
        lib, _, mem = token.rpartition(".")
        lib = (lib or "WORK").upper()
        return DatasetRef(lib, mem.upper(), librefs.get(lib, ""))

    for line, raw in split_statements(source):
        stmt = resolve_macro_vars(raw, macro_vars)
        head = stmt.split(" ", 1)[0].lower()
        rest = stmt[len(head):].strip()

        if head == "%let":
            match = re.match(r"(\w+)\s*=\s*(.*)$", rest)
            if match:
                macro_vars[match.group(1).upper()] = match.group(2).strip().strip("'\"")
            continue
        if head == "libname":
            match = re.match(rf"({DS_NAME})\s+(?:\w+\s+)?(['\"])(.+?)\2", rest)
            if match:
                librefs[match.group(1).upper()] = norm_path(match.group(3))
            elif re.match(rf"{DS_NAME}\s+(?:\w+\s+)?\(", rest):
                deps.warnings.append(f"line {line}: concatenated libref not resolved: {rest.split()[0].upper()}")
            continue
        if "&" in stmt and head in {"data", "set", "merge", "update", "modify", "proc", "create",
                                    "insert", "output", "select", "from"}:
            deps.warnings.append(f"line {line}: unresolved macro reference, not parsed: {stmt[:80]}")
            continue

        if STEP_END.match(stmt):
            step = ""
            continue

        if head == "data" and step != "sql":
            step = "data"
            for name in dataset_names(rest):
                deps.add("write", ref(name), "source", line)
            continue
        if head == "proc":
            proc_name = rest.split(" ", 1)[0].lower()
            step = "sql" if proc_name == "sql" else f"proc:{proc_name}"
            options = rest[len(proc_name):]
            data_in = re.search(rf"\bdata\s*=\s*({DS_REF})", options, re.I)
            data_out = re.search(rf"\bout\s*=\s*({DS_REF})", options, re.I)
            base = re.search(rf"\bbase\s*=\s*({DS_REF})", options, re.I)
            if data_in:
                deps.add("read", ref(data_in.group(1)), "source", line)
            if base:      # PROC APPEND reads and rewrites BASE=
                deps.add("read", ref(base.group(1)), "source", line)
                deps.add("write", ref(base.group(1)), "source", line)
            if data_out:
                deps.add("write", ref(data_out.group(1)), "source", line)
            elif proc_name == "sort" and data_in:   # in-place sort rewrites DATA=
                deps.add("write", ref(data_in.group(1)), "source", line)
            continue

        if step == "data" and head in {"set", "merge", "update", "modify"}:
            for name in dataset_names(rest):
                deps.add("read", ref(name), "source", line)
            continue
        if step.startswith("proc") and head == "output":
            match = re.search(rf"\bout\s*=\s*({DS_REF})", rest, re.I)
            if match:
                deps.add("write", ref(match.group(1)), "source", line)
            continue
        if step.startswith("proc") and head in {"tables", "table"}:
            match = re.search(rf"\bout\s*=\s*({DS_REF})", rest, re.I)
            if match:
                deps.add("write", ref(match.group(1)), "source", line)
            continue
        if step == "sql":
            target = re.match(rf"(?:create\s+table|insert\s+into)\s+({DS_REF})", stmt, re.I)
            if target:
                deps.add("write", ref(target.group(1)), "source", line)
            for match in re.finditer(
                    rf"\b(?:from|join)\s+({DS_REF})(?:\s*\([^)]*\))?(?:\s+(?:as\s+)?\w+)?"
                    rf"((?:\s*,\s*{DS_REF}(?:\s*\([^)]*\))?(?:\s+(?:as\s+)?\w+)?)*)", stmt, re.I):
                names = [match.group(1)] + re.findall(rf",\s*({DS_REF})", match.group(2) or "")
                for name in names:
                    if name.lower() not in {"select", "where", "connection"}:
                        deps.add("read", ref(name), "source", line)
    return librefs


# ---------------------------------------------------------------------------
# 3. Study scan, with a parse cache (02 · B7)
# ---------------------------------------------------------------------------

_CACHE_MAX = 512
_CACHE: "OrderedDict[str, ProgramDeps]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _stat_sig(path: Optional[Path]) -> Tuple[str, int, int]:
    if path is None:
        return ("", 0, 0)
    try:
        st = path.stat()
        return (str(path), st.st_size, st.st_mtime_ns)
    except OSError:
        return (str(path), 0, 0)


def find_log(program: Path) -> Optional[Path]:
    """<base>.log beside the program, then debug/<base>.log - DoLoup's two tiers."""
    for candidate in (program.with_suffix(".log"), program.parent / "debug" / f"{program.stem}.log"):
        if candidate.is_file():
            return candidate
    return None


def iter_programs(root: Path) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith("."))
        for filename in sorted(filenames, key=str.lower):
            if filename.lower().endswith(".sas"):
                yield Path(dirpath) / filename


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def scan_study(root, use_logs: bool = True,
               setup_names: Iterable[str] = DEFAULT_SETUP_NAMES) -> List[ProgramDeps]:
    """Collect deps for every .sas program under root; setup files are
    scanned first for shared librefs and are not themselves programs."""
    root = Path(root)
    setup_names = {n.lower() for n in setup_names}
    all_paths = list(iter_programs(root))
    shared: Dict[str, str] = {}
    setup_sigs = []
    for path in all_paths:
        if path.name.lower() in setup_names:
            shared.update(parse_source(_read(path), ProgramDeps(path.name, str(path)), shared))
            setup_sigs.append(_stat_sig(path))
    shared_sig = hashlib.sha1(repr(sorted(shared.items())).encode()).hexdigest()

    programs: List[ProgramDeps] = []
    seen_names: Dict[str, int] = {}
    for path in all_paths:
        if path.name.lower() in setup_names or "autoexec" in path.name.lower():
            continue
        log = find_log(path) if use_logs else None
        key = repr((_stat_sig(path), _stat_sig(log), shared_sig, use_logs))
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
            if cached is not None:
                _CACHE.move_to_end(key)
        if cached is None:
            cached = _parse_program(path, log, shared)
            with _CACHE_LOCK:
                _CACHE[key] = cached
                while len(_CACHE) > _CACHE_MAX:
                    _CACHE.popitem(last=False)
        deps = _clone(cached)
        count = seen_names.get(deps.name.lower(), 0)
        seen_names[deps.name.lower()] = count + 1
        if count:
            deps.warnings.append(f"duplicate program name in {path.parent}; keyed as {deps.name}")
        programs.append(deps)
    _disambiguate(programs)
    return programs


def _parse_program(path: Path, log: Optional[Path], shared: Dict[str, str]) -> ProgramDeps:
    deps = ProgramDeps(path.name, str(path))
    parse_source(_read(path), deps, shared)
    if log is not None:
        deps.log_path = str(log)
        deps.log_used = True
        deps.log_state = "current"
        if log.stat().st_mtime < path.stat().st_mtime:
            deps.log_state = "stale"
            deps.warnings.append("log is older than the program; log evidence may be stale")
        parse_log(_read(log), deps)
    return deps


def _clone(deps: ProgramDeps) -> ProgramDeps:
    return ProgramDeps(
        deps.name, deps.path,
        {k: Evidence(v.ref, set(v.sources), v.line) for k, v in deps.reads.items()},
        {k: Evidence(v.ref, set(v.sources), v.line) for k, v in deps.writes.items()},
        list(deps.io), deps.log_path, deps.log_used, deps.log_state, list(deps.warnings),
        [dict(o) for o in deps.ods_outputs])


def _disambiguate(programs: List[ProgramDeps]) -> None:
    """Two programs with one file name in different folders get folder-qualified names."""
    counts: Dict[str, int] = {}
    for p in programs:
        counts[p.name.lower()] = counts.get(p.name.lower(), 0) + 1
    for p in programs:
        if counts[p.name.lower()] > 1:
            p.name = f"{Path(p.path).parent.name}/{p.name}"


# ---------------------------------------------------------------------------
# 4. Graph and plan
# ---------------------------------------------------------------------------

@dataclass
class Edge:
    producer: str
    consumer: str
    datasets: List[str]
    evidence: str          # log | source | both
    crosses_class: bool

    def as_dict(self) -> dict:
        return {"producer": self.producer, "consumer": self.consumer, "datasets": self.datasets,
                "evidence": self.evidence, "crossesClass": self.crosses_class}


@dataclass
class RunPlan:
    order: List[str]
    waves: List[List[str]]
    edges: List[Edge]
    cycles: List[List[str]]
    unproduced_inputs: Dict[str, List[str]]
    classes: Dict[str, str]
    class_sources: Dict[str, str]
    groups: Dict[str, str]
    wave_of: Dict[str, int]
    mode: str = "dependency"

    @property
    def edge_evidence(self) -> Dict[Tuple[str, str], str]:
        return {(e.producer, e.consumer): e.evidence for e in self.edges}

    def violations(self, manual_order: Optional[List[str]] = None) -> List[Tuple[str, str]]:
        """(consumer, producer) for each edge whose consumer comes first."""
        order = manual_order if manual_order is not None else self.order
        position = {name: i for i, name in enumerate(order)}
        found = []
        for edge in self.edges:
            if edge.producer in position and edge.consumer in position \
                    and position[edge.consumer] < position[edge.producer] \
                    and not _same_cycle(self.cycles, edge.producer, edge.consumer):
                found.append((edge.consumer, edge.producer))
        found.sort(key=lambda pair: position[pair[0]])
        return found

    def as_dict(self) -> dict:
        return {
            "mode": self.mode, "order": self.order, "waves": self.waves,
            "edges": [e.as_dict() for e in self.edges], "cycles": self.cycles,
            "externalInputs": self.unproduced_inputs, "classes": self.classes,
            "classSources": self.class_sources, "groups": self.groups, "waveOf": self.wave_of,
            "violations": [{"consumer": c, "producer": p} for c, p in self.violations()],
        }


def _same_cycle(cycles: List[List[str]], a: str, b: str) -> bool:
    return any(a in c and b in c for c in cycles)


def build_edges(programs: List[ProgramDeps]) -> Dict[Tuple[str, str], Dict[str, Set[str]]]:
    """{(producer, consumer): {dataset label: evidence sources}}."""
    producers: Dict[str, Set[str]] = {}
    for prog in programs:
        for key in prog.writes:
            producers.setdefault(key, set()).add(prog.name)
    edges: Dict[Tuple[str, str], Dict[str, Set[str]]] = {}
    for prog in programs:
        for key, ev in prog.reads.items():
            for producer in producers.get(key, ()):
                if producer != prog.name:        # update-in-place is not a dependency
                    bucket = edges.setdefault((producer, prog.name), {})
                    bucket.setdefault(ev.ref.label, set()).update(ev.sources)
    return edges


def strongly_connected(nodes: List[str], adj: Dict[str, Set[str]]) -> List[List[str]]:
    """Iterative Tarjan; DoLoup's recursive version can hit Python's recursion
    limit on a long chain."""
    pos = {n: i for i, n in enumerate(nodes)}
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    result: List[List[str]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(adj.get(root, ()), key=pos.__getitem__)))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(adj.get(child, ()), key=pos.__getitem__))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                result.append(sorted(component, key=pos.__getitem__))
    return result


def plan_run(programs: List[ProgramDeps], selected: Optional[Iterable[str]] = None,
             mode: str = "dependency", manual_order: Optional[List[str]] = None,
             domain_order: Optional[dict] = None, overrides: Optional[Dict[str, str]] = None,
             class_map: Optional[Dict[str, str]] = None) -> RunPlan:
    """Order the selected programs (default: all).

    dependency: producers first; ties by (class, domain group, domain
                position, QC flag, name).
    class:      the tie-break key alone (DoLoup's Batch Submit behaviour).
    manual:     manual_order as given.
    Waves always come from the dependency graph.
    """
    by_name = {p.name: p for p in programs}
    names = sorted((n for n in (selected if selected is not None else by_name) if n in by_name),
                   key=str.lower)
    order_cfg = domain_order or cls_mod.standard_domain_order()
    classes: Dict[str, str] = {}
    class_sources: Dict[str, str] = {}
    groups: Dict[str, str] = {}
    rank: Dict[str, tuple] = {}
    for i, n in enumerate(names):
        prog = by_name[n]
        c, src = cls_mod.classify(prog.path, prog.writes_librefs(), overrides, class_map)
        classes[n], class_sources[n] = c, src
        groups[n] = cls_mod.group_label(n.split("/")[-1], c, order_cfg)
        rank[n] = (cls_mod.CLASS_ORDER[c], *cls_mod.domain_rank(n.split("/")[-1], c, order_cfg), i)

    raw_edges = build_edges(programs)
    edges = {k: v for k, v in raw_edges.items() if k[0] in rank and k[1] in rank}
    adj: Dict[str, Set[str]] = {n: set() for n in names}
    for producer, consumer in edges:
        adj[producer].add(consumer)

    components = strongly_connected(names, adj)
    comp_of = {member: i for i, comp in enumerate(components) for member in comp}
    comp_rank = {i: min(rank[m] for m in comp) for i, comp in enumerate(components)}
    comp_adj: Dict[int, Set[int]] = {i: set() for i in range(len(components))}
    indegree = {i: 0 for i in range(len(components))}
    for producer, consumer in edges:
        a, b = comp_of[producer], comp_of[consumer]
        if a != b and b not in comp_adj[a]:
            comp_adj[a].add(b)
            indegree[b] += 1

    level = {i: 0 for i in comp_adj}
    ready = [(comp_rank[i], i) for i, d in indegree.items() if d == 0]
    heapq.heapify(ready)
    dep_order: List[str] = []
    while ready:
        _, comp = heapq.heappop(ready)
        dep_order.extend(sorted(components[comp], key=rank.__getitem__))
        for nxt in comp_adj[comp]:
            level[nxt] = max(level[nxt], level[comp] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(ready, (comp_rank[nxt], nxt))

    wave_of = {name: level[comp_of[name]] for name in names}
    waves_map: Dict[int, List[str]] = {}
    for name in dep_order:
        waves_map.setdefault(wave_of[name], []).append(name)

    if mode == "class":
        order = sorted(names, key=rank.__getitem__)
    elif mode == "manual" and manual_order:
        order = [n for n in manual_order if n in rank]
        order += [n for n in dep_order if n not in set(order)]
    else:
        mode = "dependency"
        order = dep_order

    produced = {key for p in programs for key in p.writes}
    unproduced = {n: sorted({ev.ref.label for key, ev in by_name[n].reads.items() if key not in produced})
                  for n in names}
    edge_list = []
    for (a, b), datasets in sorted(edges.items(), key=lambda e: (rank[e[0][0]], rank[e[0][1]])):
        sources = set().union(*datasets.values())
        evidence = "both" if len(sources) > 1 else next(iter(sources))
        edge_list.append(Edge(a, b, sorted(datasets), evidence,
                              cls_mod.CLASS_ORDER[classes[a]] > cls_mod.CLASS_ORDER[classes[b]]))
    return RunPlan(
        order=order,
        waves=[waves_map[k] for k in sorted(waves_map)],
        edges=edge_list,
        cycles=[c for c in components if len(c) > 1],
        unproduced_inputs={k: v for k, v in unproduced.items() if v},
        classes=classes, class_sources=class_sources, groups=groups, wave_of=wave_of, mode=mode,
    )


def downstream(plan: RunPlan, start: str) -> List[str]:
    """start plus everything that consumes its outputs, in plan order."""
    adj: Dict[str, Set[str]] = {}
    for edge in plan.edges:
        adj.setdefault(edge.producer, set()).add(edge.consumer)
    return [n for n in plan.order if n in _reach(adj, start)]


def upstream(plan: RunPlan, start: str) -> List[str]:
    """start plus everything it depends on, in plan order."""
    adj: Dict[str, Set[str]] = {}
    for edge in plan.edges:
        adj.setdefault(edge.consumer, set()).add(edge.producer)
    return [n for n in plan.order if n in _reach(adj, start)]


def _reach(adj: Dict[str, Set[str]], start: str) -> Set[str]:
    seen, stack = set(), [start]
    while stack:
        node = stack.pop()
        if node not in seen:
            seen.add(node)
            stack.extend(adj.get(node, ()))
    return seen


def stale_programs(plan: RunPlan, programs: List[ProgramDeps]) -> List[str]:
    """Programs to re-run: no log, program newer than its log, an upstream log
    newer than theirs, or an upstream program that is itself stale."""
    by_name = {p.name: p for p in programs}

    def stamp(p: ProgramDeps) -> float:
        try:
            return os.path.getmtime(p.log_path) if p.log_path else 0.0
        except OSError:
            return 0.0

    stale: Set[str] = set()
    for name in plan.order:
        prog = by_name[name]
        if not prog.log_path or prog.log_state == "stale":
            stale.add(name)
    for edge in plan.edges:
        if stamp(by_name[edge.producer]) > stamp(by_name[edge.consumer]):
            stale.add(edge.consumer)
    changed = True
    while changed:
        changed = False
        for edge in plan.edges:
            if edge.producer in stale and edge.consumer not in stale:
                stale.add(edge.consumer)
                changed = True
    return [n for n in plan.order if n in stale]
