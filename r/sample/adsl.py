# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""adsl.py - ADaM Subject-Level Analysis Dataset (ADSL)

Input:  dm.xlsx
Output: adsl.xlsx  (read by adae.py)
"""
import numpy as np
import pandas as pd

dm = pd.read_excel("dm.xlsx", dtype={"SUBJID": str, "SITEID": str})

adsl = dm[["STUDYID", "USUBJID", "SUBJID", "SITEID", "AGE", "AGEU", "SEX", "ARM", "RFSTDTC", "RFENDTC"]].copy()
adsl["TRT01P"] = dm["ARM"]
adsl["TRT01PN"] = np.where(dm["ARMCD"] == "PBO", 0, 1)
adsl["TRT01A"] = adsl["TRT01P"]
adsl["TRT01AN"] = adsl["TRT01PN"]
adsl["TRTSDT"] = adsl["RFSTDTC"]
adsl["TRTEDT"] = adsl["RFENDTC"]
adsl["AGEGR1"] = np.where(adsl["AGE"] < 65, "<65", ">=65")
adsl["SAFFL"] = "Y"
adsl["ITTFL"] = "Y"

adsl.to_excel("adsl.xlsx", index=False, sheet_name="ADSL")
print(f"adsl.py: wrote adsl.xlsx with {len(adsl)} subjects")
