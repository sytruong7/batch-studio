/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of ae.r and ae.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

data trial.ae;
  length studyid $6 domain $2 usubjid $10 aeterm aedecod $12 aebodsys $60
         aesev $8 aeser $1 aestdtc $10 aeseq 8;
  set trial.dm(keep=studyid usubjid rfstdtc);
  if _n_=1 then call streaminit(102);
  domain='AE';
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
    aeterm=upcase(aedecod);
    aeser=ifc(rand('uniform')<0.1,'Y','N');
    aestdtc=put(input(rfstdtc,yymmdd10.)+offset,yymmdd10.);
    aeseq=i;
    output;
  end;
  keep studyid domain usubjid aeterm aedecod aebodsys aesev aeser aestdtc aeseq;
run;
