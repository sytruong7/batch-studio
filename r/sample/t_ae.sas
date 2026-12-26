/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of t_ae.r and t_ae.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

/* Expand events to the three reporting levels before counting subjects. */
data work._levels;
  set trial.adae(where=(saffl='Y' and trtemfl='Y'));
  level=2;
  output;
  level=1;
  call missing(aedecod);
  output;
  level=0;
  call missing(aebodsys);
  output;
  keep level aebodsys aedecod trt01an usubjid bign;
run;

proc sql noprint;
  select max(case when trt01an=0 then bign else . end),
         max(case when trt01an=1 then bign else . end)
    into :npbo trimmed, :ntrt trimmed from work._levels;
  create table work._counts as
    select level, aebodsys, aedecod,
      count(distinct case when trt01an=0 then usubjid else ' ' end) as pbo_n,
      count(distinct case when trt01an=1 then usubjid else ' ' end) as trt_n
    from work._levels
    group by level, aebodsys, aedecod
    order by aebodsys, level, aedecod;
quit;

data trial.t_ae;
  set work._counts;
  length rowtext $64 placebo treatment $20;
  rownum=_n_;
  if level=0 then rowtext='Any TEAE';
  else if level=1 then rowtext=aebodsys;
  else rowtext='   ' || aedecod;
  pbo_bigN=&npbo;
  trt_bigN=&ntrt;
  if pbo_bigN>0 then do;
    pbo_pct=100*pbo_n/pbo_bigN;
    placebo=catx(' ',pbo_n,cats('(',put(pbo_pct,6.1),'%)'));
  end;
  if trt_bigN>0 then do;
    trt_pct=100*trt_n/trt_bigN;
    treatment=catx(' ',trt_n,cats('(',put(trt_pct,6.1),'%)'));
  end;
  format pbo_pct trt_pct 6.1;
run;

ods rtf file="%sysfunc(pathname(trial))/t_ae.rtf" style=journal;
title1 "Table 14.3.1 Treatment-Emergent Adverse Events by System Organ Class and Preferred Term";
title2 "Safety Population";
footnote1 "n (%) = number (percent) of subjects with at least one event.";
footnote2 "Source: adae.sas7bdat. Program: t_ae.sas. Run: &sysdate9 &systime";
proc report data=trial.t_ae nowd split='|';
  column rownum rowtext placebo treatment;
  define rownum / order noprint;
  define rowtext / display "System Organ Class|   Preferred Term"
    style(column)=[asis=on just=l cellwidth=3in];
  define placebo / display "Placebo|(N=&npbo)" style(column)=[just=c];
  define treatment / display "Treatment A|(N=&ntrt)" style(column)=[just=c];
run;
ods rtf close;
title;
footnote;
%put Created: %sysfunc(pathname(trial))/t_ae.rtf;
