# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
A synthetic study, XYZ-101, used by test_sasdeps.py and by the walkthrough in
01-dependency-engine.md. Synthetic only: no real study data.

    python sample_study.py /tmp/xyz101     # write it to a folder

Layout:
    pgm/setup.sas                LIBNAME SDTM, ADAM, RAW (shared by everything)
    pgm/sdtm/ts.sas dm.sas ex.sas ae.sas
    pgm/adam/adsl.sas adae.sas adtte.sas
    pgm/tlf/t_ae.sas l_ae.sas
    pgm/adam/adsl.log adae.log   logs from a previous run (the rest never ran)

Things it exercises on purpose:
    * adae.sas reads SDTM.AE and ADAM.ADSL through PROC SQL. SAS does not log
      SQL reads, so the ADSL -> ADAE edge comes from the source parser.
    * t_ae.sas points its own libref AD at the ADaM folder. Keyed by physical
      folder, AD.ADAE is the same dataset as ADAM.ADAE.
    * adsl.log was written before ex.sas existed in its current form, so it
      shows a read of SDTM.EX the source also declares.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = "/studies/xyz101"

FILES = {
    "pgm/setup.sas": f"""
/* Study setup: shared librefs */
libname raw  "{ROOT}/data/raw" access=readonly;
libname sdtm "{ROOT}/data/sdtm";
libname adam "{ROOT}/data/adam";
""",
    "pgm/sdtm/ts.sas": """
data sdtm.ts;
  set raw.protocol;
run;
""",
    "pgm/sdtm/dm.sas": """
* Demographics;
proc sort data=raw.demog out=work.demog; by usubjid; run;
data sdtm.dm(label="Demographics");
  merge work.demog(in=a) raw.rand;
  by usubjid;
  if a;
run;
""",
    "pgm/sdtm/ex.sas": """
data sdtm.ex;
  set raw.dosing end=eof;
run;
""",
    "pgm/sdtm/ae.sas": """
%let src = raw;
data sdtm.ae;
  set &src..adverse;
run;
proc sort data=sdtm.ae; by usubjid aestdtc; run;
""",
    "pgm/adam/adsl.sas": """
data adam.adsl;
  merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);
  by usubjid;
  if a;
run;
""",
    "pgm/adam/adae.sas": """
proc sql;
  create table adam.adae as
  select a.*, b.trt01a
  from sdtm.ae as a
  left join adam.adsl as b
  on a.usubjid = b.usubjid;
quit;
""",
    "pgm/adam/adtte.sas": """
proc sql;
  create table work.first_ae as
  select usubjid, min(astdt) as adt from adam.adae group by usubjid;
quit;
data adam.adtte;
  merge adam.adsl work.first_ae;
  by usubjid;
run;
""",
    "pgm/tlf/t_ae.sas": f"""
libname ad "{ROOT}/data/adam";
proc freq data=ad.adae;
  tables aedecod / out=work.counts;
run;
proc means data=ad.adsl noprint;
  output out=work.bign n=n;
run;
""",
    "pgm/tlf/l_ae.sas": """
proc print data=adam.adae; run;
""",
    "pgm/adam/adsl.log": f"""
1          The SAS System
NOTE: Libref SDTM was successfully assigned as follows:
      Engine:        V9
      Physical Name: {ROOT}/data/sdtm
NOTE: Libref ADAM was successfully assigned as follows:
      Engine:        V9
      Physical Name: {ROOT}/data/adam
5          data adam.adsl;
6            merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);
NOTE: There were 120 observations read from the data set SDTM.DM.
NOTE: There were 118 observations read from the data set SDTM.EX.
NOTE: The data set ADAM.ADSL has 120 observations and 58 variables.
NOTE: DATA statement used (Total process time):
      real time           0.04 seconds
""",
    "pgm/adam/adae.log": f"""
NOTE: Libref SDTM was successfully assigned as follows:
      Engine:        V9
      Physical Name: {ROOT}/data/sdtm
NOTE: Libref ADAM was successfully assigned as follows:
      Engine:        V9
      Physical Name: {ROOT}/data/adam
NOTE: Table ADAM.ADAE created, with 431 rows and 64 columns.
NOTE: PROCEDURE SQL used (Total process time):
      real time           0.02 seconds
""",
}


def build(target: os.PathLike) -> Path:
    """Write the study under target and return target. Logs are touched after
    their programs so they read as current."""
    target = Path(target)
    for rel, text in FILES.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.lstrip("\n"), encoding="utf-8")
    for rel in FILES:
        if rel.endswith(".log"):
            log = target / rel
            program = log.with_suffix(".sas")
            stamp = program.stat().st_mtime + 5
            os.utime(log, (stamp, stamp))
    return target


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else "xyz101"))
