proc sql;
  create table work.first_ae as
  select usubjid, min(astdt) as adt from adam.adae group by usubjid;
quit;
data adam.adtte;
  merge adam.adsl work.first_ae;
  by usubjid;
run;
