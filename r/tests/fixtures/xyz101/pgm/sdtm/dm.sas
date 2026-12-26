* Demographics;
proc sort data=raw.demog out=work.demog; by usubjid; run;
data sdtm.dm(label="Demographics");
  merge work.demog(in=a) raw.rand;
  by usubjid;
  if a;
run;
