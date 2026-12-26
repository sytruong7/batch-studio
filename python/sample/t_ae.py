# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""t_ae.py - Table: Treatment-Emergent Adverse Events by SOC and Preferred Term

Input:  adae.xlsx
Output: t_ae.rtf
"""
import os
import sys
from datetime import datetime

import pandas as pd

adae = pd.read_excel("adae.xlsx")
adae = adae[(adae["SAFFL"] == "Y") & (adae["TRTEMFL"] == "Y")]

arms = (adae[["TRT01A", "TRT01AN", "BIGN"]].drop_duplicates()
        .sort_values("TRT01AN").reset_index(drop=True))


def cells(rows):
    """n (%) of subjects with at least one event, per arm."""
    out = []
    for arm in arms.itertuples(index=False):
        n = rows.loc[rows["TRT01A"] == arm.TRT01A, "USUBJID"].nunique()
        out.append(f"{n} ({100 * n / arm.BIGN:.1f}%)")
    return out


body = [["Any TEAE", *cells(adae)]]
for soc in sorted(adae["AEBODSYS"].unique()):
    s = adae[adae["AEBODSYS"] == soc]
    body.append([soc, *cells(s)])
    for pt in sorted(s["AEDECOD"].unique()):
        body.append([f"\\li360 {pt}", *cells(s[s["AEDECOD"] == pt])])


def rtf_row(values, bold=False):
    widths = [5000, 7500, 10000][:len(values)]
    defs = "".join(f"\\clbrdrb\\brdrs\\cellx{w}" for w in widths)
    b0, b1 = ("\\b ", "\\b0") if bold else ("", "")
    align = ["\\ql "] + ["\\qc "] * (len(values) - 1)
    txt = "".join(f"\\pard\\intbl{a}{b0}{v}{b1}\\cell" for a, v in zip(align, values))
    return f"\\trowd\\trgaph108{defs}{txt}\\row"


header = ["System Organ Class\\line   Preferred Term",
          *[f"{a.TRT01A}\\line (N={a.BIGN})" for a in arms.itertuples(index=False)]]
rtf = [
    "{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Courier New;}}\\fs18",
    "\\pard\\qc\\b Table 14.3.1 Treatment-Emergent Adverse Events by System Organ Class and Preferred Term\\b0\\par",
    "\\pard\\qc Safety Population\\par\\par",
    rtf_row(header, bold=True),
    *[rtf_row(r) for r in body],
    "\\pard\\par\\ql n (%) = number (percent) of subjects with at least one event.\\par",
    f"\\ql Source: adae.xlsx. Program: t_ae.py. Run: {datetime.now():%Y-%m-%d %H:%M}\\par",
    "}",
]
with open("t_ae.rtf", "w", encoding="ascii") as f:
    f.write("\n".join(rtf) + "\n")

# Batch Studio picks up RTF outputs from a "Created:" log line. Its Python trace
# writes that line itself; print it only when the trace is turned off.
if not hasattr(sys.modules.get("sitecustomize"), "_say"):
    print(f"Created: {os.path.abspath('t_ae.rtf').replace(os.sep, '/')}", flush=True)
print(f"t_ae.py: wrote t_ae.rtf with {len(body)} rows")
