# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""adae.py - ADaM Adverse Events Analysis Dataset (ADAE)

Input:  adsl.xlsx
Output: adae.xlsx  (read by t_ae.py)

Per the requested flow, ADAE takes only ADSL as input, so the adverse
events are generated here for the ADSL safety population.
"""
import numpy as np
import pandas as pd

rng = np.random.default_rng(104)
adsl = pd.read_excel("adsl.xlsx", dtype={"SUBJID": str, "SITEID": str})
adsl = adsl[adsl["SAFFL"] == "Y"]

terms = pd.DataFrame({
    "AEDECOD": ["Headache", "Nausea", "Fatigue", "Dizziness", "Rash", "Diarrhoea"],
    "AEBODSYS": ["Nervous system disorders", "Gastrointestinal disorders",
                 "General disorders and administration site conditions",
                 "Nervous system disorders", "Skin and subcutaneous tissue disorders",
                 "Gastrointestinal disorders"],
})

rows = []
for subj in adsl.itertuples(index=False):
    k = int(rng.integers(0, 4))
    if k == 0:
        continue
    pick = terms.sample(k, random_state=int(rng.integers(1_000_000)))
    starts = pd.Timestamp(subj.TRTSDT) + pd.to_timedelta(np.sort(rng.choice(np.arange(1, 81), k, replace=False)), unit="D")
    for (_, t), start in zip(pick.iterrows(), starts):
        rows.append({
            "STUDYID": subj.STUDYID, "USUBJID": subj.USUBJID,
            "TRT01A": subj.TRT01A, "TRT01AN": subj.TRT01AN,
            "AGEGR1": subj.AGEGR1, "SEX": subj.SEX, "SAFFL": subj.SAFFL,
            "AEDECOD": t.AEDECOD, "AEBODSYS": t.AEBODSYS,
            "AESEV": rng.choice(["MILD", "MODERATE", "SEVERE"], p=[.6, .3, .1]),
            "ASTDT": start.strftime("%Y-%m-%d"), "TRTSDT": subj.TRTSDT,
        })

adae = pd.DataFrame(rows)
adae["ASTDY"] = (pd.to_datetime(adae["ASTDT"]) - pd.to_datetime(adae["TRTSDT"])).dt.days + 1
adae["TRTEMFL"] = np.where(adae["ASTDY"] >= 1, "Y", "")

# Big N per treatment arm from ADSL, carried so t_ae.py needs only adae.xlsx
adae["BIGN"] = adae["TRT01A"].map(adsl["TRT01A"].value_counts())

adae = adae.sort_values(["USUBJID", "ASTDT"], ignore_index=True)
adae.to_excel("adae.xlsx", index=False, sheet_name="ADAE")
print(f"adae.py: wrote adae.xlsx with {len(adae)} records")
