/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of lb.r and lb.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

data trial.lb;
  length studyid $6 domain $2 usubjid $10 lbseq 8 lbtestcd $4 lbtest $32
         lborres 8 lborresu $5 lbornrlo lbornrhi 8 lbnrind $6 visit $8 lbdtc $10;
  set trial.dm(keep=studyid usubjid rfstdtc);
  if _n_=1 then call streaminit(103);
  format lborres 8.1;
  /* Alphabetic test order, then chronological visit order within subject. */
  array codes[4] $4 _temporary_ ('ALT' 'AST' 'GLUC' 'HGB');
  array names[4] $32 _temporary_ ('Alanine Aminotransferase'
    'Aspartate Aminotransferase' 'Glucose' 'Hemoglobin');
  array units[4] $5 _temporary_ ('U/L' 'U/L' 'mg/dL' 'g/dL');
  array mu[4] _temporary_ (25 24 95 14);
  array sd[4] _temporary_ (8 7 12 1.5);
  array low[4] _temporary_ (7 10 70 12);
  array high[4] _temporary_ (56 40 110 17.5);
  array visits[3] $8 _temporary_ ('BASELINE' 'WEEK 4' 'WEEK 12');
  array offsets[3] _temporary_ (0 28 84);
  domain='LB';
  do t=1 to 4;
    lbtestcd=codes[t];
    lbtest=names[t];
    lborresu=units[t];
    lbornrlo=low[t];
    lbornrhi=high[t];
    do v=1 to 3;
      lbseq=3*(t-1)+v;
      visit=visits[v];
      lbdtc=put(input(rfstdtc,yymmdd10.)+offsets[v],yymmdd10.);
      lborres=round(rand('normal',mu[t],sd[t]),0.1);
      if lborres<lbornrlo then lbnrind='LOW';
      else if lborres>lbornrhi then lbnrind='HIGH';
      else lbnrind='NORMAL';
      output;
    end;
  end;
  drop t v rfstdtc;
run;
