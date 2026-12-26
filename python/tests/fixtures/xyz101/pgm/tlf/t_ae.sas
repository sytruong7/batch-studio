libname ad "/studies/xyz101/data/adam";
proc freq data=ad.adae;
  tables aedecod / out=work.counts;
run;
proc means data=ad.adsl noprint;
  output out=work.bign n=n;
run;
