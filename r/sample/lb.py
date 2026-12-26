# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""lb.py - SDTM Laboratory (LB)

Input:  dm.xlsx
Output: lb.xlsx
"""
import numpy as np
import pandas as pd

rng = np.random.default_rng(103)
dm = pd.read_excel("dm.xlsx", dtype={"SUBJID": str, "SITEID": str})

tests = pd.DataFrame({
    "LBTESTCD": ["ALT", "AST", "HGB", "GLUC"],
    "LBTEST": ["Alanine Aminotransferase", "Aspartate Aminotransferase", "Hemoglobin", "Glucose"],
    "LBORRESU": ["U/L", "U/L", "g/dL", "mg/dL"],
    "MEAN": [25, 24, 14, 95], "SD": [8, 7, 1.5, 12],
    "LBORNRLO": [7, 10, 12, 70], "LBORNRHI": [56, 40, 17.5, 110],
})
visits = pd.DataFrame({"VISIT": ["BASELINE", "WEEK 4", "WEEK 12"], "DAY": [1, 29, 85]})

lb = (dm[["STUDYID", "USUBJID", "RFSTDTC"]]
      .merge(visits, how="cross")
      .merge(tests, how="cross"))
lb["DOMAIN"] = "LB"
lb["LBORRES"] = rng.normal(lb["MEAN"], lb["SD"]).round(1)
lb["LBDTC"] = (pd.to_datetime(lb["RFSTDTC"]) + pd.to_timedelta(lb["DAY"] - 1, unit="D")).dt.strftime("%Y-%m-%d")
lb["LBNRIND"] = np.select([lb["LBORRES"] < lb["LBORNRLO"], lb["LBORRES"] > lb["LBORNRHI"]],
                          ["LOW", "HIGH"], default="NORMAL")
lb = lb.sort_values(["USUBJID", "LBTESTCD", "LBDTC"], ignore_index=True)
lb["LBSEQ"] = lb.groupby("USUBJID").cumcount() + 1

lb = lb[["STUDYID", "DOMAIN", "USUBJID", "LBSEQ", "LBTESTCD", "LBTEST", "LBORRES", "LBORRESU",
         "LBORNRLO", "LBORNRHI", "LBNRIND", "VISIT", "LBDTC"]]
lb.to_excel("lb.xlsx", index=False, sheet_name="LB")
print(f"lb.py: wrote lb.xlsx with {len(lb)} records")
