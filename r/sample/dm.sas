/* Copyright (c) 2026 Meta-Xceed, Inc.
   SPDX-License-Identifier: Apache-2.0
   SAS equivalent of dm.r and dm.py */
/* For standalone runs, assign TRIAL first or use the current directory. */
%macro trial_default;
  %if %sysfunc(libref(trial)) ne 0 %then %do;
    libname trial ".";
  %end;
%mend;
%trial_default;

data trial.dm;
  length studyid $6 domain $2 usubjid $10 subjid siteid $3 age 8
         ageu $5 sex $1 armcd $4 arm $11 rfstdtc rfendtc $10;
  call streaminit(101);
  studyid='XYZ101';
  domain='DM';
  ageu='YEARS';
  do i=1 to 30;
    subjid=put(i,z3.);
    usubjid=catx('-',studyid,subjid);
    siteid=put(101+floor(3*rand('uniform')),3.);
    age=25+floor(51*rand('uniform'));
    sex=ifc(rand('uniform')<0.5,'M','F');
    armcd=ifc(mod(i,2)=1,'PBO','TRTA');
    arm=ifc(armcd='PBO','Placebo','Treatment A');
    startdt='05JAN2026'd+floor(61*rand('uniform'));
    rfstdtc=put(startdt,yymmdd10.);
    rfendtc=put(startdt+84,yymmdd10.);
    output;
  end;
  drop i startdt;
run;
