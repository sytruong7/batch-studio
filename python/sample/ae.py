# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""ae.py - SDTM Adverse Events (AE)

Input:  dm.xlsx
Output: ae.xlsx
"""
import numpy as np
import pandas as pd

rng = np.random.default_rng(102)
dm = pd.read_excel("dm.xlsx", dtype={"SUBJID": str, "SITEID": str})

terms = pd.DataFrame({
    "AEDECOD": ["Headache", "Nausea", "Fatigue", "Dizziness", "Rash", "Diarrhoea"],
    "AEBODSYS": ["Nervous system disorders", "Gastrointestinal disorders",
                 "General disorders and administration site conditions",
                 "Nervous system disorders", "Skin and subcutaneous tissue disorders",
                 "Gastrointestinal disorders"],
})

rows = []
for subj in dm.itertuples(index=False):
    k = int(rng.integers(0, 4))
    if k == 0:
        continue
    pick = terms.sample(k, random_state=int(rng.integers(1_000_000)))
    starts = pd.Timestamp(subj.RFSTDTC) + pd.to_timedelta(np.sort(rng.choice(np.arange(1, 81), k, replace=False)), unit="D")
    for (_, t), start in zip(pick.iterrows(), starts):
        rows.append({
            "STUDYID": subj.STUDYID, "DOMAIN": "AE", "USUBJID": subj.USUBJID,
            "AETERM": t.AEDECOD.upper(), "AEDECOD": t.AEDECOD, "AEBODSYS": t.AEBODSYS,
            "AESEV": rng.choice(["MILD", "MODERATE", "SEVERE"], p=[.6, .3, .1]),
            "AESER": rng.choice(["N", "Y"], p=[.9, .1]),
            "AESTDTC": start.strftime("%Y-%m-%d"),
        })

ae = pd.DataFrame(rows).sort_values(["USUBJID", "AESTDTC"], ignore_index=True)
ae["AESEQ"] = ae.groupby("USUBJID").cumcount() + 1

ae.to_excel("ae.xlsx", index=False, sheet_name="AE")
print(f"ae.py: wrote ae.xlsx with {len(ae)} records")
