# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""dm.py - SDTM Demographics (DM)

Output: dm.xlsx  (read by ae.py, lb.py, adsl.py)
"""
import numpy as np
import pandas as pd

rng = np.random.default_rng(101)
n = 30
ids = [f"{i:03d}" for i in range(1, n + 1)]
rfst = pd.Timestamp("2026-01-05") + pd.to_timedelta(rng.integers(0, 61, n), unit="D")

dm = pd.DataFrame({
    "STUDYID": "XYZ101",
    "DOMAIN": "DM",
    "USUBJID": [f"XYZ101-{s}" for s in ids],
    "SUBJID": ids,
    "SITEID": rng.choice(["101", "102", "103"], n),
    "AGE": rng.integers(25, 76, n),
    "AGEU": "YEARS",
    "SEX": rng.choice(["M", "F"], n),
    "ARMCD": ["PBO", "TRTA"] * (n // 2),
    "ARM": ["Placebo", "Treatment A"] * (n // 2),
    "RFSTDTC": rfst.strftime("%Y-%m-%d"),
    "RFENDTC": (rfst + pd.Timedelta(days=84)).strftime("%Y-%m-%d"),
})

dm.to_excel("dm.xlsx", index=False, sheet_name="DM")
print(f"dm.py: wrote dm.xlsx with {len(dm)} subjects")
