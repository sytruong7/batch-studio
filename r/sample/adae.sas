/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of adae.r and adae.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

/* Include safety subjects without events in each denominator. */
proc sql;
  create table work._safety as
  select a.*, b.bign from trial.adsl as a inner join
    (select trt01a, count(*) as bign from trial.adsl
     where saffl='Y' group by trt01a) as b
  on a.trt01a=b.trt01a
  where a.saffl='Y' order by a.usubjid;
quit;

data trial.adae;
  length studyid $6 usubjid $10 trt01a $11 trt01an 8 agegr1 $4 sex saffl $1
         aedecod $12 aebodsys $60 aesev $8 astdt trtsdt astdy 8 trtemfl $1 bign 8;
  set work._safety;
  format astdt trtsdt yymmdd10.;
  if _n_=1 then call streaminit(104);
  array terms[6] $12 _temporary_
    ('Headache' 'Nausea' 'Fatigue' 'Dizziness' 'Rash' 'Diarrhoea');
  array soc[6] $60 _temporary_
    ('Nervous system disorders' 'Gastrointestinal disorders'
     'General disorders and administration site conditions'
     'Nervous system disorders' 'Skin and subcutaneous tissue disorders'
     'Gastrointestinal disorders');
  array picks[3] p1-p3;
  array days[3] d1-d3;
  call missing(of picks[*], of days[*]);
  k=floor(4*rand('uniform'));
  /* Draw distinct terms and days independently, then sort the days. */
  do i=1 to k;
    do until(whichn(candidate,of picks[*])=0);
      candidate=1+floor(6*rand('uniform'));
    end;
    picks[i]=candidate;
    do until(whichn(candidate,of days[*])=0);
      candidate=1+floor(80*rand('uniform'));
    end;
    days[i]=candidate;
  end;
  call sortn(of days[*]);
  do i=1 to k;
    offset=days[3-k+i]; /* Missing values sort first. */
    aedecod=terms[picks[i]];
    aebodsys=soc[picks[i]];
    u=rand('uniform');
    if u<0.6 then aesev='MILD';
    else if u<0.9 then aesev='MODERATE';
    else aesev='SEVERE';
    astdt=trtsdt+offset;
    astdy=astdt-trtsdt+1;
    trtemfl=ifc(astdy>=1,'Y',' ');
    output;
  end;
  keep studyid usubjid trt01a trt01an agegr1 sex saffl aedecod aebodsys
       aesev astdt trtsdt astdy trtemfl bign;
run;
