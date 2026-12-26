/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of adsl.r and adsl.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

data trial.adsl;
  set trial.dm(drop=domain);
  length trt01p $11 trt01pn 8 trt01a $11 trt01an 8
         trtsdt trtedt 8 agegr1 $4 saffl ittfl $1;
  format trtsdt trtedt yymmdd10.;
  trt01p=arm;
  trt01pn=(armcd ne 'PBO');
  trt01a=trt01p;
  trt01an=trt01pn;
  trtsdt=input(rfstdtc,yymmdd10.);
  trtedt=input(rfendtc,yymmdd10.);
  agegr1=ifc(age<65,'<65','>=65');
  saffl='Y';
  ittfl='Y';
  drop armcd;
run;
