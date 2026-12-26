# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Batch Studio - program class (SDTM / ADaM / TLF / Other) and CDISC domain rank.

Class decides only the tie-break between programs that are ready to run at the
same time. The dependency order is enforced in sasdeps.plan_run.

The domain groups, normalization, ranking and layout grouping are adapted
from DoLoup.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePath
from typing import Dict, Iterable, List, Optional, Tuple

CLASSES = ("sdtm", "adam", "tlf", "other")
CLASS_ORDER = {name: index for index, name in enumerate(CLASSES)}
CLASS_LABELS = {"sdtm": "SDTM", "adam": "ADaM", "tlf": "TLF", "other": "Other"}

STANDARD_GROUPS: Dict[str, List[Tuple[str, List[str]]]] = {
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
SDTM_DOMAINS = {d for _, group in STANDARD_GROUPS["sdtm"] for d in group}

DEFAULT_CLASS_MAP = {"sdtm": "sdtm", "adam": "adam", "tlf": "tlf", "tfl": "tlf", "tables": "tlf"}
DEFAULT_QC_PREFIXES = ("v_", "qc_")
UNKNOWN_GROUP = 99

_SECTION_KEYS = {
    "sdtm": ("sdtm_domains", "sdtmDomains", "sdtm_sequence", "sdtmSequence"),
    "adam": ("adam_datasets", "adamDatasets", "adam_sequence", "adamSequence"),
}
_NAME_KEYS = ("domain", "domainName", "dataset", "datasetName", "name")


# ---------------------------------------------------------------------------
# Class
# ---------------------------------------------------------------------------

def program_stem(path_or_name: str) -> str:
    return PurePath(str(path_or_name).replace("\\", "/")).stem


def classify(path: str, writes_librefs: Iterable[str] = (),
             overrides: Optional[Dict[str, str]] = None,
             class_map: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """Return (class, source). First match wins: override, folder, name,
    output library, default."""
    overrides = {k.lower(): v for k, v in (overrides or {}).items()}
    name = PurePath(str(path).replace("\\", "/")).name
    if name.lower() in overrides and overrides[name.lower()] in CLASSES:
        return overrides[name.lower()], "override"

    folder_map = {k.lower(): v for k, v in (class_map or DEFAULT_CLASS_MAP).items()}
    parts = [p.lower() for p in PurePath(str(path).replace("\\", "/")).parts[:-1]]
    for part in reversed(parts):
        if part in folder_map and folder_map[part] in CLASSES:
            return folder_map[part], "folder"

    stem = strip_qc_prefix(program_stem(name))[0].upper()
    if stem.startswith("AD"):
        return "adam", "name"
    if re.match(r"^[TLFG]_", stem):
        return "tlf", "name"
    if stem in SDTM_DOMAINS or re.match(r"^SUPP[A-Z]{2}$", stem):
        return "sdtm", "name"

    libs = {str(lib).upper() for lib in writes_librefs}
    for lib in ("SDTM", "ADAM"):
        if lib in libs:
            return lib.lower(), "output"
    return "other", "default"


def strip_qc_prefix(stem: str, prefixes: Iterable[str] = DEFAULT_QC_PREFIXES) -> Tuple[str, bool]:
    for prefix in prefixes:
        if stem.lower().startswith(prefix.lower()) and len(stem) > len(prefix):
            return stem[len(prefix):], True
    return stem, False


# ---------------------------------------------------------------------------
# Domain order configuration (DoLoup's domain_order.json shape)
# ---------------------------------------------------------------------------

def _entry_name(entry) -> str:
    if isinstance(entry, str):
        return entry.strip().upper()
    if isinstance(entry, dict):
        for key in _NAME_KEYS:
            if str(entry.get(key) or "").strip():
                return str(entry[key]).strip().upper()
    return ""


def normalize_domain_order(payload: dict) -> Dict[str, List[Dict[str, str]]]:
    """Accept every alias DoLoup accepts and return {sdtm: [...], adam: [...]},
    each entry {name, groupName}."""
    payload = payload if isinstance(payload, dict) else {}
    result: Dict[str, List[Dict[str, str]]] = {"sdtm": [], "adam": []}
    for section, keys in _SECTION_KEYS.items():
        rows = next((payload[k] for k in keys if isinstance(payload.get(k), list)), [])
        seen = set()
        for entry in rows:
            name = _entry_name(entry)
            if not name or name in seen:
                continue
            seen.add(name)
            group = ""
            if isinstance(entry, dict):
                group = str(entry.get("groupName") or entry.get("category") or "").strip()
            result[section].append({"name": name, "groupName": group or standard_group(section, name)[1]})
    result["description"] = str(payload.get("description") or "")
    return result


def standard_domain_order() -> Dict[str, List[Dict[str, str]]]:
    return {section: [{"name": name, "groupName": group}
                      for group, names in groups for name in names]
            for section, groups in STANDARD_GROUPS.items()}


def load_domain_order(study_root: Optional[str] = None,
                      default_path: Optional[str] = None) -> Dict[str, List[Dict[str, str]]]:
    """<study>/.batchstudio/domain_order.json, else config/domain_order.json,
    else the CDISC standard groups."""
    candidates = []
    if study_root:
        candidates.append(Path(study_root) / ".batchstudio" / "domain_order.json")
    if default_path:
        candidates.append(Path(default_path))
    for candidate in candidates:
        if candidate.is_file():
            try:
                order = normalize_domain_order(json.loads(candidate.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            if order["sdtm"] or order["adam"]:
                order["source"] = str(candidate)
                return order
    order = standard_domain_order()
    order["source"] = "standard"
    return order


def standard_group(section: str, name: str) -> Tuple[int, str]:
    for index, (group, names) in enumerate(STANDARD_GROUPS.get(section, [])):
        if name.upper() in names:
            return index, group
    return UNKNOWN_GROUP, ""


def _group_index(section: str, group_name: str) -> int:
    for index, (group, _) in enumerate(STANDARD_GROUPS.get(section, [])):
        if group.lower() == group_name.lower():
            return index
    return UNKNOWN_GROUP - 1     # custom group names: after standard, before unknown


def _base_name(name: str, cls: str) -> Tuple[str, bool]:
    stem, qc = strip_qc_prefix(program_stem(name))
    stem = stem.upper()
    if cls == "sdtm" and re.match(r"^SUPP[A-Z]{2}$", stem):
        return stem[4:], True      # SUPPAE ranks just after AE
    return stem, qc


def domain_rank(name: str, cls: str, order: Optional[Dict] = None) -> Tuple[int, int, int]:
    """(group, position, qc_flag). Unknown names sort after known ones."""
    if cls not in ("sdtm", "adam"):
        return UNKNOWN_GROUP, 0, 0
    stem, qc = _base_name(name, cls)
    rows = (order or standard_domain_order()).get(cls) or []
    for position, row in enumerate(rows):
        if row["name"] == stem:
            group = _group_index(cls, row.get("groupName") or "")
            if group >= UNKNOWN_GROUP - 1:
                group = standard_group(cls, stem)[0]
            return group, position, int(qc)
    group, _ = standard_group(cls, stem)
    return group, 999, int(qc)


def group_label(name: str, cls: str, order: Optional[Dict] = None) -> str:
    if cls not in ("sdtm", "adam"):
        return CLASS_LABELS.get(cls, "Program")
    stem, _ = _base_name(name, cls)
    for row in (order or standard_domain_order()).get(cls) or []:
        if row["name"] == stem and row.get("groupName"):
            return row["groupName"].split(" - ")[0]
    label = standard_group(cls, stem)[1]
    return label.split(" - ")[0] if label else CLASS_LABELS[cls]
