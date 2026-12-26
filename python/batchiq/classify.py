# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - program class and CDISC domain rank.

R: R/classify.R (adapted from DoLoup's program classification and domain order).
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import jsonio, util

CLASSES = ("sdtm", "adam", "tlf", "other")
CLASS_ORDER = {"sdtm": 0, "adam": 1, "tlf": 2, "other": 3}
CLASS_LABELS = {"sdtm": "SDTM", "adam": "ADaM", "tlf": "TLF", "other": "Other"}

STANDARD_GROUPS = {
    "sdtm": [
        ("Trial Design", ["TA", "TD", "TE", "TI", "TM", "TS", "TV"]),
        ("Special-Purpose", ["DM", "CO", "SE", "SV"]),
        ("Interventions", ["CM", "AG", "EC", "EX", "ML", "PR", "SU"]),
        ("Events", ["AE", "BE", "CE", "DS", "DV", "HO", "MH"]),
        ("Findings", ["BS", "CP", "CV", "DA", "DD", "EG", "FT", "GF", "IE", "IS", "LB", "MB",
                      "MI", "MK", "MS", "NV", "OE", "PC", "PE", "PP", "RE", "RP", "RS", "SC",
                      "SS", "TR", "TU", "UR", "VS"]),
        ("Findings About", ["FA", "SR"]),
    ],
    "adam": [
        ("ADSL - Subject-Level Analysis Dataset", ["ADSL"]),
        ("BDS - Basic Data Structure", ["ADLB", "ADVS", "ADEG", "ADPE", "ADQS", "ADEFF", "ADRESP",
                                        "ADRS", "ADTR", "ADTU", "ADPC", "ADPP", "ADPD", "ADPRO",
                                        "ADSUMMARY", "ADPOOL", "ADTLF", "ADAM_BDS"]),
        ("BDS-TTE - Basic Data Structure - Time-to-Event", ["ADTTE", "ADAM_TTE"]),
        ("BDS-NCA - Basic Data Structure - Non-Compartmental Analysis", ["ADNCA"]),
        ("BDS-POPPK - Basic Data Structure - Population PK", ["ADPPK", "ADPOPPK"]),
        ("OCCDS - Occurrences Data Structure", ["ADCM", "ADMH", "ADPR", "ADSU", "ADDS", "ADEX",
                                                "ADEC", "ADAM_OCCDS"]),
        ("OCCDS-AE - Occurrences Data Structure - Adverse Events", ["ADAE"]),
        ("ADaM Other - Other sponsor-defined ADaM datasets", ["ADAM_CUSTOM"]),
    ],
}
SDTM_DOMAINS = {name for _, names in STANDARD_GROUPS["sdtm"] for name in names}
DEFAULT_CLASS_MAP = {"sdtm": "sdtm", "adam": "adam", "tlf": "tlf", "tfl": "tlf", "tables": "tlf"}
DEFAULT_QC_PREFIXES = ("v_", "qc_")
UNKNOWN_GROUP = 99
SECTION_KEYS = {
    "sdtm": ("sdtm_domains", "sdtmDomains", "sdtm_sequence", "sdtmSequence"),
    "adam": ("adam_datasets", "adamDatasets", "adam_sequence", "adamSequence"),
}
NAME_KEYS = ("domain", "domainName", "dataset", "datasetName", "name")

_SUPP = re.compile(r"^SUPP[A-Z]{2}$")
_TLF = re.compile(r"^[TLFG]_")


# ---------------------------------------------------------------------------
# Class
# ---------------------------------------------------------------------------

def program_stem(path_or_name: str) -> str:
    return util.path_stem(util.path_name(str(path_or_name).replace("\\", "/"), windows=False))


def _path_dirs(path: str) -> List[str]:
    p = str(path).replace("\\", "/")
    parts = [x for x in p.split("/") if x and x != "."]
    if p.startswith("/"):
        parts = ["/"] + parts
    if len(parts) <= 1:
        return []
    return parts[:-1]


def strip_qc_prefix(stem: str, prefixes: Iterable[str] = DEFAULT_QC_PREFIXES) -> Tuple[str, bool]:
    for prefix in prefixes:
        if stem.lower().startswith(prefix.lower()) and len(stem) > len(prefix):
            return stem[len(prefix):], True
    return stem, False


def classify(path: str, writes_librefs: Iterable[str] = (), overrides: Optional[Dict[str, Any]] = None,
             class_map: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """(class, source). First match wins: override, folder, name, output library, default."""
    ov = {str(k).lower(): v for k, v in (overrides or {}).items()}
    name = util.path_name(path.replace("\\", "/"), windows=False)
    lname = name.lower()
    if lname in ov and util.py_str(ov[lname]) in CLASSES:
        return util.py_str(ov[lname]), "override"
    cmap = class_map if class_map else DEFAULT_CLASS_MAP
    fmap = {str(k).lower(): v for k, v in cmap.items()}
    for part in reversed([p.lower() for p in _path_dirs(path)]):
        if part in fmap:
            value = util.py_str(fmap[part])
            if value in CLASSES:
                return value, "folder"
    stem = strip_qc_prefix(program_stem(name))[0].upper()
    if stem.startswith("AD"):
        return "adam", "name"
    if _TLF.match(stem):
        return "tlf", "name"
    if stem in SDTM_DOMAINS or _SUPP.match(stem):
        return "sdtm", "name"
    libs = {str(x).upper() for x in writes_librefs}
    for lib in ("SDTM", "ADAM"):
        if lib in libs:
            return lib.lower(), "output"
    return "other", "default"


# ---------------------------------------------------------------------------
# Domain order configuration (DoLoup's domain_order.json shape)
# ---------------------------------------------------------------------------

def _entry_name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip().upper()
    if isinstance(entry, dict):
        for key in NAME_KEYS:
            v = entry.get(key)
            if v is not None and v and util.py_str(v).strip():
                return util.py_str(v).strip().upper()
    return ""


def normalize_domain_order(payload: Any) -> Dict[str, Any]:
    """Accept every alias DoLoup accepts; return {sdtm: [...], adam: [...], description}."""
    if not isinstance(payload, dict):
        payload = {}
    result: Dict[str, Any] = {"sdtm": [], "adam": []}
    for section in ("sdtm", "adam"):
        rows: list = []
        for k in SECTION_KEYS[section]:
            v = payload.get(k)
            if isinstance(v, list):
                rows = v
                break
        seen = set()
        out = []
        for entry in rows:
            name = _entry_name(entry)
            if not name or name in seen:
                continue
            seen.add(name)
            group = ""
            if isinstance(entry, dict):
                group = util.py_str(entry.get("groupName") or entry.get("category") or "").strip()
            if not group:
                group = standard_group(section, name)[1]
            out.append({"name": name, "groupName": group})
        result[section] = out
    result["description"] = util.py_str(payload.get("description") or "")
    return result


def standard_domain_order() -> Dict[str, List[Dict[str, str]]]:
    return {section: [{"name": name, "groupName": label} for label, names in groups for name in names]
            for section, groups in STANDARD_GROUPS.items()}


def load_domain_order(study_root: Optional[str] = None, default_path: Optional[str] = None) -> Dict[str, Any]:
    """<study>/.batchstudio/domain_order.json, else config/domain_order.json, else the CDISC standard."""
    candidates = []
    if study_root:
        candidates.append(os.path.join(study_root, ".batchstudio", "domain_order.json"))
    if default_path:
        candidates.append(default_path)
    for candidate in candidates:
        if os.path.isfile(candidate):
            try:
                parsed = jsonio.from_json(jsonio.read_text(candidate))
            except (OSError, ValueError):
                continue
            order = normalize_domain_order(parsed)
            if order["sdtm"] or order["adam"]:
                order["source"] = candidate
                return order
    order: Dict[str, Any] = standard_domain_order()
    order["source"] = "standard"
    return order


def standard_group(section: str, name: str) -> Tuple[int, str]:
    for i, (label, names) in enumerate(STANDARD_GROUPS[section]):
        if name.upper() in names:
            return i, label
    return UNKNOWN_GROUP, ""


def _group_index(section: str, group_name: str) -> int:
    for i, (label, _) in enumerate(STANDARD_GROUPS[section]):
        if label.lower() == group_name.lower():
            return i
    return UNKNOWN_GROUP - 1


def _base_name(name: str, cls: str) -> Tuple[str, bool]:
    stem, qc = strip_qc_prefix(program_stem(name))
    stem = stem.upper()
    if cls == "sdtm" and _SUPP.match(stem):
        return stem[4:], True
    return stem, qc


def domain_rank(name: str, cls: str, order: Optional[Dict[str, Any]] = None) -> List[int]:
    """[group, position, qc_flag]."""
    if cls not in ("sdtm", "adam"):
        return [UNKNOWN_GROUP, 0, 0]
    stem, qc = _base_name(name, cls)
    rows = (order if order is not None else standard_domain_order())[cls]
    for position, row in enumerate(rows):
        if row.get("name") == stem:
            group = _group_index(cls, row.get("groupName") or "")
            if group >= UNKNOWN_GROUP - 1:
                group = standard_group(cls, stem)[0]
            return [int(group), position, int(qc)]
    return [standard_group(cls, stem)[0], 999, int(qc)]


def group_label(name: str, cls: str, order: Optional[Dict[str, Any]] = None) -> str:
    if cls not in ("sdtm", "adam"):
        return CLASS_LABELS.get(cls, "Program")
    stem, _ = _base_name(name, cls)
    rows = (order if order is not None else standard_domain_order())[cls]
    for row in rows:
        if row.get("name") == stem and row.get("groupName"):
            return row["groupName"].split(" - ")[0]
    label = standard_group(cls, stem)[1]
    return label.split(" - ")[0] if label else CLASS_LABELS[cls]
