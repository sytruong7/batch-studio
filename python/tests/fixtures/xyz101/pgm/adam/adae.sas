proc sql;
  create table adam.adae as
  select a.*, b.trt01a
  from sdtm.ae as a
  left join adam.adsl as b
  on a.usubjid = b.usubjid;
quit;
