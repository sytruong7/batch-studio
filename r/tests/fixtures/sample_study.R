# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# A synthetic study, XYZ-101 (the R twin of sample_study.py). Synthetic only: no real study data.
#
#   Rscript sample_study.R /tmp/xyz101     # write it to a folder
#
# Layout: pgm/setup.sas; pgm/sdtm/{ts,dm,ex,ae}.sas; pgm/adam/{adsl,adae,adtte}.sas;
# pgm/tlf/{t_ae,l_ae}.sas; pgm/adam/{adsl,adae}.log from a previous run. See
# sample_study.py for what each file exercises.

XYZ101_FILES <- list(
  "pgm/setup.sas" = "/* Study setup: shared librefs */\nlibname raw  \"/studies/xyz101/data/raw\" access=readonly;\nlibname sdtm \"/studies/xyz101/data/sdtm\";\nlibname adam \"/studies/xyz101/data/adam\";\n",
  "pgm/sdtm/ts.sas" = "data sdtm.ts;\n  set raw.protocol;\nrun;\n",
  "pgm/sdtm/dm.sas" = "* Demographics;\nproc sort data=raw.demog out=work.demog; by usubjid; run;\ndata sdtm.dm(label=\"Demographics\");\n  merge work.demog(in=a) raw.rand;\n  by usubjid;\n  if a;\nrun;\n",
  "pgm/sdtm/ex.sas" = "data sdtm.ex;\n  set raw.dosing end=eof;\nrun;\n",
  "pgm/sdtm/ae.sas" = "%let src = raw;\ndata sdtm.ae;\n  set &src..adverse;\nrun;\nproc sort data=sdtm.ae; by usubjid aestdtc; run;\n",
  "pgm/adam/adsl.sas" = "data adam.adsl;\n  merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);\n  by usubjid;\n  if a;\nrun;\n",
  "pgm/adam/adae.sas" = "proc sql;\n  create table adam.adae as\n  select a.*, b.trt01a\n  from sdtm.ae as a\n  left join adam.adsl as b\n  on a.usubjid = b.usubjid;\nquit;\n",
  "pgm/adam/adtte.sas" = "proc sql;\n  create table work.first_ae as\n  select usubjid, min(astdt) as adt from adam.adae group by usubjid;\nquit;\ndata adam.adtte;\n  merge adam.adsl work.first_ae;\n  by usubjid;\nrun;\n",
  "pgm/tlf/t_ae.sas" = "libname ad \"/studies/xyz101/data/adam\";\nproc freq data=ad.adae;\n  tables aedecod / out=work.counts;\nrun;\nproc means data=ad.adsl noprint;\n  output out=work.bign n=n;\nrun;\n",
  "pgm/tlf/l_ae.sas" = "proc print data=adam.adae; run;\n",
  "pgm/adam/adsl.log" = "1          The SAS System\nNOTE: Libref SDTM was successfully assigned as follows:\n      Engine:        V9\n      Physical Name: /studies/xyz101/data/sdtm\nNOTE: Libref ADAM was successfully assigned as follows:\n      Engine:        V9\n      Physical Name: /studies/xyz101/data/adam\n5          data adam.adsl;\n6            merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);\nNOTE: There were 120 observations read from the data set SDTM.DM.\nNOTE: There were 118 observations read from the data set SDTM.EX.\nNOTE: The data set ADAM.ADSL has 120 observations and 58 variables.\nNOTE: DATA statement used (Total process time):\n      real time           0.04 seconds\n",
  "pgm/adam/adae.log" = "NOTE: Libref SDTM was successfully assigned as follows:\n      Engine:        V9\n      Physical Name: /studies/xyz101/data/sdtm\nNOTE: Libref ADAM was successfully assigned as follows:\n      Engine:        V9\n      Physical Name: /studies/xyz101/data/adam\nNOTE: Table ADAM.ADAE created, with 431 rows and 64 columns.\nNOTE: PROCEDURE SQL used (Total process time):\n      real time           0.02 seconds\n"
)

# Write the study under target and return target. Logs are touched after their
# programs so they read as current. fake, when given, is prepended to every
# program except setup.sas as a fake-SAS header, e.g. "sleep=0.3 exit=0".
xyz101_build <- function(target, fake = "") {
  dir.create(target, recursive = TRUE, showWarnings = FALSE)
  for (rel in names(XYZ101_FILES)) {
    path <- file.path(target, rel)
    dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
    text <- XYZ101_FILES[[rel]]
    if (nzchar(fake) && endsWith(rel, ".sas") && !endsWith(rel, "setup.sas")) text <- paste0("/* fake: ", fake, " */\n", text)
    con <- file(path, open = "wb")
    writeBin(charToRaw(enc2utf8(text)), con)
    close(con)
  }
  for (rel in names(XYZ101_FILES)) {
    if (endsWith(rel, ".log")) {
      log <- file.path(target, rel)
      program <- sub("\\.log$", ".sas", log)
      Sys.setFileTime(log, file.info(program)$mtime + 5)
    }
  }
  target
}

# Replace the fake header of one program (helpers.set_fake).
xyz101_set_fake <- function(root, program, header) {
  path <- list.files(root, pattern = paste0("^", gsub(".", "[.]", program, fixed = TRUE), "$"),
                     recursive = TRUE, full.names = TRUE)[1]
  lines <- strsplit(paste(readLines(path, warn = FALSE), collapse = "\n"), "\n", fixed = TRUE)[[1]]
  if (length(lines) && startsWith(lines[1], "/* fake:")) lines <- lines[-1]
  con <- file(path, open = "wb")
  writeBin(charToRaw(enc2utf8(paste0("/* fake: ", header, " */\n", paste(lines, collapse = "\n"), "\n"))), con)
  close(con)
  invisible(path)
}

if (sys.nframe() == 0L) {
  args <- commandArgs(TRUE)
  cat(xyz101_build(if (length(args)) args[1] else "xyz101"), "\n")
}
