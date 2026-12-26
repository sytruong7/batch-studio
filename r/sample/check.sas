/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   Checks the outputs of the SAS sample programs */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

%macro verify;
  %local nd ns nl na bad ne n0 n1 matched;
  proc sql noprint;
    select count(*) into :nd from trial.dm;
    select count(distinct usubjid) into :ns from trial.adsl where saffl='Y';
    select count(*) into :nl from trial.lb;
    select count(*) into :na from trial.ae where aeseq not between 1 and 3;
    select count(*) into :bad from trial.adae
      where bign ne 15 or astdy not between 2 and 81 or trtemfl ne 'Y';
    select count(*) into :ne from trial.adae;
    select count(distinct usubjid) into :n0 from trial.adae where trt01an=0;
    select count(distinct usubjid) into :n1 from trial.adae where trt01an=1;
    select count(*) into :matched from trial.t_ae
      where level=0 and pbo_n=&n0 and trt_n=&n1 and pbo_bign=15 and trt_bign=15;
  quit;
  %if &sqlrc ne 0 or &syscc > 4 %then %put ERROR: Review preceding SAS errors.;
  %else %if &nd ne 30 or &ns ne 30 or &nl ne 360 or &na ne 0 or &bad ne 0
    or &ne=0 or &matched ne 1 %then %do;
    %put ERROR: Sample checks failed. &=nd &=ns &=nl &=na &=bad &=ne &=matched;
    %let syscc=8;
  %end;
  %else %put NOTE: Sample checks passed. DM=&nd ADSL=&ns LB=&nl ADAE=&ne;
%mend;
%verify;
