data adam.adsl;
  merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);
  by usubjid;
  if a;
run;
