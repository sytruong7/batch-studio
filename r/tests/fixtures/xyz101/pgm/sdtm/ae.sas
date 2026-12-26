%let src = raw;
data sdtm.ae;
  set &src..adverse;
run;
proc sort data=sdtm.ae; by usubjid aestdtc; run;
