# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Dependency engine: test_sasdeps.py case for case.

mk_deps <- function(name, reads = character(0), writes = character(0), path = "") {
  d <- bs_new_deps(name, if (nzchar(path)) path else paste0("/x/pgm/", name))
  for (label in reads) { p <- strsplit(label, ".", fixed = TRUE)[[1]]; bs_deps_add(d, "read", bs_ref(p[1], p[2]), "source", 1L) }
  for (label in writes) { p <- strsplit(label, ".", fixed = TRUE)[[1]]; bs_deps_add(d, "write", bs_ref(p[1], p[2]), "source", 1L) }
  bs_deps_list(d)
}

labels_of <- function(bucket) bs_sort_str(unname(vapply(bucket, `[[`, character(1), "label")))

test_that("log parser: reads, writes, sql, append and libref paths", {
  log <- paste(c(
    "NOTE: Libref ADAM was successfully assigned as follows:",
    "      Engine:        V9",
    "      Physical Name: /S/Data/ADaM",
    "12         set adam.adsl;",
    "NOTE: There were 10 observations read from the data set ADAM.ADSL.",
    "NOTE: There were 4 observations read from the data set WORK.TMP.",
    "NOTE: The data set ADAM.ADAE has 9 observations and 3 variables.",
    "NOTE: Table ADAM.ADCM created, with 2 rows and 5 columns.",
    "NOTE: Appending WORK.NEW to ADAM.ADLOG.",
    "NOTE: Writing RTF Body file: /out/t_ae.rtf"), collapse = "\n")
  d <- bs_new_deps("p.sas", "/x/p.sas")
  bs_parse_log(log, d)
  p <- bs_deps_list(d)
  expect_identical(labels_of(p$reads), "ADAM.ADSL")
  expect_identical(labels_of(p$writes), c("ADAM.ADAE", "ADAM.ADCM", "ADAM.ADLOG", "t_ae.rtf"))
  expect_true("OUTPUT.t_ae.rtf" %in% names(p$writes))
  expect_true("/s/data/adam/adsl" %in% names(p$reads))
  expect_identical(p$ods_outputs, list(list(kind = "rtf", path = "/out/t_ae.rtf")))
})

test_that("source parser: data step, proc sql and options", {
  src <- "
        libname adam '/s/adam';
        /* data adam.commented; set adam.nothing; run; */
        * data adam.alsocommented;
        %let lib = sdtm;
        data adam.adsl(label='x') work.t;
          merge &lib..dm(in=a) sdtm.ex end=eof;
        run;
        proc sort data=sdtm.ae out=adam.ae_sorted; by usubjid; run;
        proc sql;
          create table adam.adae as select * from sdtm.ae a, adam.adsl b
          where a.usubjid=b.usubjid;
        quit;
        "
  d <- bs_new_deps("p.sas", "/x/p.sas")
  bs_parse_source(src, d)
  p <- bs_deps_list(d)
  expect_identical(labels_of(p$writes), c("ADAM.ADAE", "ADAM.ADSL", "ADAM.AE_SORTED"))
  expect_identical(labels_of(p$reads), c("ADAM.ADSL", "SDTM.AE", "SDTM.DM", "SDTM.EX"))
  expect_true("/s/adam/adsl" %in% names(p$writes))
  expect_identical(p$warnings, character(0))
})

test_that("concatenated libref warns", {
  d <- bs_new_deps("p.sas", "/x/p.sas")
  bs_parse_source("libname both (a b);\ndata x.y; set both.z; run;", d)
  expect_true(any(grepl("concatenated libref not resolved: BOTH", d$warnings, fixed = TRUE)))
})

test_that("statements keep their first line, ignore ; in quotes and comments", {
  st <- bs_split_statements("data a;\n  x = 'a;b';\n/* c;\n d; */ y = \"q;\";\n* note; z=1;\nrun")
  expect_identical(st$stmt, c("data a", "x = 'a;b'", "y = \"q;\"", "z=1"))
  expect_identical(st$line, c(1L, 2L, 4L, 5L))
})

test_that("producers first, then waves", {
  programs <- list(
    mk_deps("t_ae.sas", reads = c("ADAM.ADAE", "ADAM.ADSL"), path = "/x/pgm/tlf/t_ae.sas"),
    mk_deps("adae.sas", reads = c("SDTM.AE", "ADAM.ADSL"), writes = "ADAM.ADAE", path = "/x/pgm/adam/adae.sas"),
    mk_deps("adsl.sas", reads = "SDTM.DM", writes = "ADAM.ADSL", path = "/x/pgm/adam/adsl.sas"),
    mk_deps("ae.sas", writes = "SDTM.AE", path = "/x/pgm/sdtm/ae.sas"),
    mk_deps("dm.sas", writes = "SDTM.DM", path = "/x/pgm/sdtm/dm.sas"))
  plan <- bs_plan_run(programs)
  expect_identical(plan$order, c("dm.sas", "ae.sas", "adsl.sas", "adae.sas", "t_ae.sas"))
  expect_identical(plan$waves, list(c("dm.sas", "ae.sas"), "adsl.sas", "adae.sas", "t_ae.sas"))
  expect_identical(plan$cycles, list())
})

test_that("a cycle runs as one block", {
  programs <- list(mk_deps("a.sas", reads = "L.B", writes = "L.A"),
                   mk_deps("b.sas", reads = "L.A", writes = "L.B"),
                   mk_deps("c.sas", reads = "L.B"))
  plan <- bs_plan_run(programs)
  expect_identical(plan$cycles, list(c("a.sas", "b.sas")))
  expect_identical(plan$order, c("a.sas", "b.sas", "c.sas"))
  expect_identical(bs_plan_violations(plan), list())
})

test_that("a 3,000-program chain plans in under 2 s without recursion", {
  programs <- lapply(0:2999, function(i) {
    mk_deps(sprintf("p%04d.sas", i), reads = if (i) sprintf("L.D%d", i - 1L) else character(0), writes = sprintf("L.D%d", i))
  })
  started <- Sys.time()
  plan <- bs_plan_run(programs)
  elapsed <- as.numeric(Sys.time() - started, units = "secs")
  expect_lt(elapsed, 2)
  expect_identical(plan$order[1], "p0000.sas")
  expect_identical(plan$order[3000], "p2999.sas")
  expect_length(plan$waves, 3000L)
})

describe("the xyz101 sample study", {
  setup_study <- function(env = parent.frame()) {
    bs_clear_deps_cache()
    root <- bs_temp_study(env = env)
    programs <- bs_scan_study(root)
    list(root = root, programs = programs, plan = bs_plan_run(programs))
  }

  it("orders, classes and waves", {
    s <- setup_study()
    expect_identical(s$plan$order, BS_ORDER)
    expect_identical(s$plan$waves[[1]], c("ts.sas", "dm.sas", "ex.sas", "ae.sas"))
    expect_identical(s$plan$classes[["t_ae.sas"]], "tlf")
  })

  it("finds the SQL read and the private-libref edges", {
    s <- setup_study()
    edges <- list()
    for (e in s$plan$edges) edges[[paste(e$producer, e$consumer)]] <- e$datasets
    expect_identical(edges[["adsl.sas adae.sas"]], "ADAM.ADSL")
    expect_identical(edges[["adae.sas t_ae.sas"]], "AD.ADAE")
  })

  it("records edge evidence", {
    s <- setup_study()
    ev <- list()
    for (e in s$plan$edges) ev[[paste(e$producer, e$consumer)]] <- e$evidence
    expect_identical(ev[["dm.sas adsl.sas"]], "both")
    expect_identical(ev[["adsl.sas adae.sas"]], "source")
  })

  it("walks downstream and upstream", {
    s <- setup_study()
    expect_identical(bs_downstream(s$plan, "dm.sas"), c("dm.sas", "adsl.sas", "adae.sas", "adtte.sas", "l_ae.sas", "t_ae.sas"))
    expect_identical(bs_upstream(s$plan, "adae.sas"), c("dm.sas", "ex.sas", "ae.sas", "adsl.sas", "adae.sas"))
  })

  it("lists inputs nobody produces", {
    s <- setup_study()
    expect_identical(s$plan$unproduced_inputs[["dm.sas"]], c("RAW.DEMOG", "RAW.RAND"))
  })

  it("reports a consumer before its producer", {
    s <- setup_study()
    expect_identical(bs_plan_violations(s$plan, c("adae.sas", "adsl.sas")), list(c("adae.sas", "adsl.sas")))
    manual <- bs_plan_run(s$programs, mode = "manual", manual_order = c("adae.sas", setdiff(BS_ORDER, "adae.sas")))
    expect_identical(manual$order[1], "adae.sas")
    expect_true(any(vapply(bs_plan_violations(manual), identical, logical(1), c("adae.sas", "adsl.sas"))))
  })

  it("flags ADTTE before ADAE in class mode", {
    s <- setup_study()
    plan <- bs_plan_run(s$programs, mode = "class")
    expect_identical(bs_plan_violations(plan), list(c("adtte.sas", "adae.sas")))
  })

  it("re-uses the parse cache: only setup.sas is parsed again", {
    s <- setup_study()
    before <- .bs_deps_cache$parse_count
    bs_scan_study(s$root)
    expect_identical(.bs_deps_cache$parse_count, before)
  })

  it("lists never-run programs and their consumers as stale", {
    s <- setup_study()
    stale <- bs_stale_programs(s$plan, s$programs)
    expect_true(all(c("dm.sas", "adsl.sas", "ts.sas") %in% stale))
  })
})

test_that("file dataset extensions prevent false links and preserve separate writes", {
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "w.R"), 'saveRDS(lk, "lookup.rds")')
  bs_write_text(file.path(root, "r.R"), 'x <- read.csv("raw/lookup.csv")')
  plan <- bs_plan_run(bs_scan_study(root, language = "r"))
  expect_length(plan$edges, 0L)
  expect_identical(plan$unproduced_inputs[["r.R"]], "lookup.csv")
  bs_write_text(file.path(root, "w.R"), "write_outputs()")
  bs_write_text(file.path(root, "w.log"), paste0("Created: ", root, "/x.csv\nCreated: ", root, "/x.xlsx\n"))
  programs <- bs_scan_study(root, language = "r")
  w <- programs[[which(vapply(programs, function(p) p$name == "w.R", logical(1)))]]
  expect_identical(labels_of(w$writes), c("x.csv", "x.xlsx"))
  bs_write_text(file.path(root, "w.R"), 'saveRDS(x, "AE.rds")')
  bs_write_text(file.path(root, "w.log"), paste0("Created: ", root, "/ae.rds\n"))
  programs <- bs_scan_study(root, language = "r")
  w <- programs[[which(vapply(programs, function(p) p$name == "w.R", logical(1)))]]
  expect_length(w$writes, 1L)
  expect_identical(bs_ev_source(w$writes[[1]]), "both")
})

test_that("language scans filter programs and infer file dataset dependencies", {
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "a.R"), 'saveRDS(x, "data/adsl.rds")\n# saveRDS(x, "z.rds")\n')
  bs_write_text(file.path(root, "b.r"), 'adsl <- readRDS("data/ADSL.rds"); write_xpt(t, "out/t1.xpt")\n')
  bs_write_text(file.path(root, "c.sas"), "data work.x; run;\n")
  bs_write_text(file.path(root, "d.py"), 'pd.read_parquet("data/adsl.parquet")\n')
  r <- bs_scan_study(root, language = "r")
  expect_identical(vapply(r, `[[`, character(1), "name"), c("a.R", "b.r"))
  expect_identical(names(r[[1]]$writes), "FILE.adsl.rds")
  expect_identical(names(r[[2]]$reads), "FILE.adsl.rds")
  expect_identical(names(r[[2]]$writes), "FILE.t1.xpt")
  expect_identical(bs_plan_run(rev(r))$order, c("a.R", "b.r"))
  py <- bs_scan_study(root, language = "python")
  expect_identical(vapply(py, `[[`, character(1), "name"), "d.py")
  expect_identical(names(py[[1]]$reads), "FILE.adsl.parquet")
  expect_identical(vapply(bs_scan_study(root), `[[`, character(1), "name"), "c.sas")
  bs_write_text(file.path(root, "a.log"), "NOTE: The data set ADAM.UNRELATED has 1 observations and 1 variables.\n")
  expect_identical(names(bs_scan_study(root, language = "r")[[1]]$writes), "FILE.adsl.rds")
})

test_that("source IO patterns cover the dataset trace function lists", {
  captures <- function(pattern, text) {
    hits <- regmatches(text, gregexpr(pattern, text, perl = TRUE))[[1]]
    lapply(hits, function(hit) regmatches(hit, regexec(pattern, hit, perl = TRUE))[[1]][-1L])
  }
  check <- function(language, name, kind) {
    if (name %in% c("writeLines", "cat")) return(invisible())
    pattern <- BS_CODE_IO_FUNCTIONS[[language]][[if (kind == "Read") "read" else "write"]]
    expect_true(grepl(paste0("^(?:", pattern, ")$"), name, perl = TRUE), info = paste(language, kind, name))
  }
  r_trace <- bs_read_text(file.path(bs_test_app_dir, "trace", "batchstudio-trace.R"))
  for (entry in captures('c\\("([^"]+)", "(Read|Created)"', r_trace)) check("r", entry[1], entry[2])
  py_trace <- bs_read_text(file.path(bs_test_app_dir, "trace", "sitecustomize.py"))
  loops <- captures('(?s)for name(, key)? in (.*?):\\n\\s+_wrap\\(([^,]+), name, "(Read|Created)"', py_trace)
  expect_length(loops, 4L)
  for (entry in loops) {
    pandas <- entry[3] %in% c("df", "pd")
    names <- captures(if (pandas) '\\("([^"]+)",' else '"([^"]+)"', entry[2])
    for (name in names) check("python", paste0(if (pandas) "" else "pyreadstat.", name[1]), entry[4])
  }
})

test_that("fresh source IO links DTA, Excel and Feather producers before consumers", {
  cases <- list(
    list(language = "r", writer = "mh.R", reader = "adsl.R", file = "mh.dta",
      write = 'haven::write_dta(d, "mh.dta")', read = 'haven::read_dta("mh.dta")'),
    list(language = "python", writer = "lb.py", reader = "adlb.py", file = "lb.xlsx",
      write = 'df.to_excel("lb.xlsx")', read = 'pd.read_excel("lb.xlsx")'),
    list(language = "python", writer = "qs.py", reader = "adsl.py", file = "qs.feather",
      write = 'df.to_feather("qs.feather")', read = 'pd.read_feather("qs.feather")'))
  for (case in cases) {
    root <- bs_tmpdir()
    bs_write_text(file.path(root, case$writer), case$write)
    bs_write_text(file.path(root, case$reader), case$read)
    plan <- bs_plan_run(bs_scan_study(root, language = case$language))
    expect_length(plan$edges, 1L)
    if (length(plan$edges)) {
      expect_identical(plan$edges[[1]]$producer, case$writer)
      expect_identical(plan$edges[[1]]$consumer, case$reader)
      expect_identical(plan$edges[[1]]$datasets, case$file)
    }
    expect_equal(plan$wave_of[[case$reader]], 1L)
  }
  d <- bs_new_deps("p.py", "p.py")
  bs_parse_code_io('df.to_excel(writer, sheet_name="AE")', d, "python")
  expect_length(d$writes, 0L)
})

test_that("R Excel source IO links readxl writexl and openxlsx programs", {
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "x_specs.R"), 'writexl::write_xlsx(d, "specs.xlsx")')
  bs_write_text(file.path(root, "x_use.R"), 'readxl::read_excel("specs.xlsx")')
  bs_write_text(file.path(root, "y.R"), 'openxlsx::write.xlsx(d, "o.xlsx")')
  bs_write_text(file.path(root, "z.R"), 'openxlsx::read.xlsx("o.xlsx")')
  plan <- bs_plan_run(bs_scan_study(root, language = "r"))
  expect_length(plan$edges, 2L)
  edges <- vapply(plan$edges, function(e) paste(e$producer, e$consumer, e$datasets), character(1))
  expect_setequal(edges, c("x_specs.R x_use.R specs.xlsx", "y.R z.R o.xlsx"))
  expect_equal(plan$wave_of[["x_use.R"]], 1L)
})

test_that("source IO covers the supported R and Python readers and writers", {
  reads <- c("readRDS", "read_sas", "read_xpt", "read_parquet", "read.csv", "read_csv", "load", "fread")
  writes <- c("saveRDS", "write_sas", "write_xpt", "write_parquet", "write.csv", "write_csv", "save", "fwrite")
  for (lang in c("r", "python")) {
    if (lang == "python") {
      reads <- c("pd.read_sas", "pd.read_xport", "pd.read_parquet", "pd.read_csv", "pd.read_pickle", "pyreadstat.read_dta")
      writes <- c("df.to_parquet", "df.to_csv", "df.to_pickle", "pyreadstat.write_sav")
    }
    for (fn in reads) {
      d <- bs_new_deps("p", "p")
      bs_parse_code_io(paste0(fn, '("dir/ADSL.rds")'), d, lang)
      expect_identical(names(d$reads), "FILE.adsl.rds", info = fn)
    }
    for (fn in writes) {
      d <- bs_new_deps("p", "p")
      bs_parse_code_io(paste0(fn, '(x, "dir/ADSL.rds")'), d, lang)
      expect_identical(names(d$writes), "FILE.adsl.rds", info = fn)
    }
  }
})

test_that("multiline R and Python IO and literal variables create filename-labelled edges", {
  for (language in c("r", "python")) {
    root <- bs_tmpdir()
    ext <- if (language == "r") "r" else "py"
    label <- if (language == "r") "ae.rds" else "ae.parquet"
    writer <- if (language == "r") 'saveRDS(ae,\n  "data/ae.rds")\n' else 'df.to_parquet(\n "out/ae.parquet")\n'
    reader <- if (language == "r") 'f <- "data/ae.rds"\nx <- readRDS(f)\n' else 'p = "out/ae.parquet"; pd.read_parquet(p)\n'
    bs_write_text(file.path(root, paste0("ae.", ext)), writer)
    bs_write_text(file.path(root, paste0("dm.", ext)), reader)
    programs <- bs_scan_study(root, language = language)
    expect_identical(names(programs[[1]]$writes), paste0("FILE.", label))
    expect_identical(programs[[1]]$writes[[paste0("FILE.", label)]]$label, label)
    expect_identical(programs[[1]]$writes[[paste0("FILE.", label)]]$line, 1L)
    expect_identical(names(programs[[2]]$reads), paste0("FILE.", label))
    expect_identical(programs[[2]]$reads[[paste0("FILE.", label)]]$label, label)
    expect_identical(programs[[2]]$reads[[paste0("FILE.", label)]]$line, if (language == "r") 2L else 1L)
    plan <- bs_plan_run(rev(programs))
    expect_identical(plan$order, paste0(c("ae.", "dm."), ext))
    expect_length(plan$edges, 1L)
    expect_identical(plan$edges[[1]]$producer, paste0("ae.", ext))
    expect_identical(plan$edges[[1]]$consumer, paste0("dm.", ext))
    expect_identical(plan$edges[[1]]$datasets, label)
  }
})

test_that("multiline IO strips comments while preserving source lines and quoted hashes", {
  d <- bs_new_deps("p.r", "p.r")
  bs_parse_code_io(paste0('# saveRDS(x, "ignored.rds")\n',
    'out <- "data/a#b.rds"\n', 'saveRDS(\n x, # a comment\n out\n)\n',
    'other = "other.rds"; saveRDS(x, other)\n'), d, "r")
  expect_identical(labels_of(d$writes), c("a#b.rds", "other.rds"))
  expect_identical(d$writes[["FILE.a#b.rds"]]$line, 3L)
})


test_that("literal path bindings respect source order and ignore non-literal expressions", {
  for (language in c("r", "python")) {
    d <- bs_new_deps("p", "p")
    text <- if (language == "r") {
      'readRDS(future)\nfuture <- "late.rds"\np <- "old.rds"\np <- make_path()\nreadRDS(p)\n'
    } else {
      'pd.read_parquet(future)\nfuture = "late.parquet"\np = "old.parquet"\np = make_path()\npd.read_parquet(p)\n'
    }
    bs_parse_code_io(text, d, language)
    expect_length(d$reads, 0L)
  }
  d <- bs_new_deps("p", "p")
  bs_parse_code_io('saveRDS(readRDS("input.rds"), file = "output.rds")\n', d, "r")
  expect_identical(labels_of(d$reads), "input.rds")
  expect_identical(labels_of(d$writes), "output.rds")
})

test_that("Python log datasets link dynamic paths and retain distinct dataset formats", {
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "dm.py"), "write(path)\n")
  bs_write_text(file.path(root, "ae.py"), "read(path); write(other)\n")
  bs_write_text(file.path(root, "dm.log"), paste0("header\nCreated: ", root, "/DM.csv (10 rows, 12 variables)\n"))
  bs_write_text(file.path(root, "ae.log"), paste0("Read: ", root, "/DM.csv\nCreated: ", root,
    "/AE.csv (13 rows, 10 variables)\nCreated: ", root, "/ae.xpt\nCreated: ", root, "/notes.png\n"))
  programs <- bs_scan_study(root, language = "python")
  names(programs) <- vapply(programs, `[[`, character(1), "name")
  dm <- programs[["dm.py"]]; ae <- programs[["ae.py"]]
  expect_identical(names(dm$writes), "FILE.dm.csv")
  expect_identical(dm$writes[["FILE.dm.csv"]]$label, "DM.csv")
  expect_identical(dm$writes[["FILE.dm.csv"]]$sources, "log")
  expect_identical(dm$writes[["FILE.dm.csv"]]$line, 2L)
  expect_identical(names(ae$reads), "FILE.dm.csv")
  expect_identical(names(ae$writes), c("FILE.ae.csv", "FILE.ae.xpt"))
  expect_identical(ae$writes[["FILE.ae.csv"]]$label, "AE.csv")
  plan <- bs_plan_run(programs)
  expect_identical(plan$order, c("dm.py", "ae.py"))
  expect_length(plan$edges, 1L)
  expect_identical(plan$edges[[1]]$evidence, "log")
})

test_that("R source and stale log evidence merge while preserving the first label", {
  root <- bs_tmpdir()
  path <- file.path(root, "ae.R"); log <- file.path(root, "ae.log")
  bs_write_text(path, 'saveRDS(x, "AE.rds")\n')
  bs_write_text(log, paste0("Created: ", root, "/ae.rds\n"))
  Sys.setFileTime(log, Sys.time() - 60)
  program <- bs_scan_study(root, language = "r")[[1]]
  expect_identical(names(program$writes), "FILE.ae.rds")
  expect_identical(bs_ev_source(program$writes[["FILE.ae.rds"]]), "both")
  expect_identical(program$writes[["FILE.ae.rds"]]$label, "AE.rds")
  expect_identical(program$log_state, "stale")
  expect_match(program$warnings, "log is older", fixed = TRUE)
})

test_that("code log datasets accept Windows paths, dimensions and the allowed extensions", {
  d <- bs_new_deps("io.py", "io.py")
  extensions <- c("csv", "tsv", "rds", "rda", "rdata", "xpt", "sas7bdat", "parquet", "feather", "pkl", "pickle", "dta", "sav", "por", "xlsx", "xls", "json")
  lines <- paste0("  Read: C:\\study folder\\d", seq_along(extensions), ".", toupper(extensions), " (1 row, 1 variable)  ")
  bs_parse_code_log(paste(c(lines, "Created: /data/notes.txt", "Created: /data/run.log"), collapse = "\n"), d)
  expect_identical(names(d$reads), paste0("FILE.d", seq_along(extensions), ".", extensions))
  expect_identical(d$reads[["FILE.d1.csv"]]$label, "d1.CSV")
  expect_identical(d$reads[["FILE.d17.json"]]$line, 17L)
  expect_length(d$writes, 0L)
})

test_that("code logs exclude R package metadata from reads and writes", {
  d <- bs_new_deps("dm.R", "dm.R")
  bs_parse_code_log(paste(c("Read: /usr/lib/R/site-library/haven/Meta/package.rds",
    "Read: /s/dm.rds", "Created: C:\\R\\library\\haven\\META\\PACKAGE.RDS (1 row, 1 variable)"),
    collapse = "\n"), d)
  expect_identical(vapply(d$reads, function(ref) ref$label, character(1), USE.NAMES = FALSE), "dm.rds")
  expect_identical(d$reads[["FILE.dm.rds"]]$line, 2L)
  expect_length(d$writes, 0L)
})

test_that("code logs record created RTF outputs separately from datasets", {
  d <- bs_new_deps("mh.R", "mh.R")
  line <- "Created: /home/analyst/R/study/mh.rtf "
  bs_parse_code_log(paste(c(line, line, "Read: /home/analyst/R/study/input.rtf"), collapse = "\n"), d)
  expect_identical(names(d$writes), "OUTPUT.mh.rtf")
  expect_identical(d$writes[["OUTPUT.mh.rtf"]]$label, "mh.rtf")
  expect_identical(d$writes[["OUTPUT.mh.rtf"]]$sources, "log")
  expect_identical(d$writes[["OUTPUT.mh.rtf"]]$line, 1L)
  expect_identical(d$ods_outputs, list(list(kind = "rtf", path = "/home/analyst/R/study/mh.rtf")))
  expect_length(d$reads, 0L)
  win <- bs_new_deps("mh.py", "mh.py")
  bs_parse_code_log("Created: C:\\out\\T_MH.RTF", win)
  expect_identical(names(win$writes), "OUTPUT.t_mh.rtf")
  expect_identical(win$writes[["OUTPUT.t_mh.rtf"]]$label, "T_MH.RTF")
  expect_identical(win$ods_outputs, list(list(kind = "rtf", path = "C:/out/T_MH.RTF")))
})

test_that("RTF outputs cannot collide with dataset dependency keys", {
  root <- bs_tmpdir()
  bs_write_text(file.path(root, "mh.R"), "create_outputs()\n")
  bs_write_text(file.path(root, "adae.R"), "read_input()\n")
  bs_write_text(file.path(root, "mh.log"), paste0("Created: ", root, "/mh.rds\nCreated: ", root, "/mh.rtf\n"))
  bs_write_text(file.path(root, "adae.log"), paste0("Read: ", root, "/mh.rds\nRead: ", root, "/mh.rtf\n"))
  programs <- bs_scan_study(root, language = "r")
  mh <- programs[[which(vapply(programs, function(p) p$name == "mh.R", logical(1)))]]
  expect_identical(names(mh$writes), c("FILE.mh.rds", "OUTPUT.mh.rtf"))
  plan <- bs_plan_run(programs)
  expect_length(plan$edges, 1L)
  expect_identical(plan$edges[[1]]$producer, "mh.R")
  expect_identical(plan$edges[[1]]$consumer, "adae.R")
  expect_identical(plan$edges[[1]]$datasets, "mh.rds")
})

test_that("scan progress reports every path including setup files", {
  root <- bs_temp_study()
  seen <- list()
  paths <- bs_iter_programs(root)
  bs_scan_study(root, progress = function(done, total) { seen[[length(seen) + 1L]] <<- c(done, total) })
  expect_identical(vapply(seen, `[[`, integer(1), 1L), seq_along(paths))
  expect_true(all(vapply(seen, `[[`, integer(1), 2L) == length(paths)))
})

test_that("scan log progress counts non-setup programs with a log", {
  root <- bs_temp_study()
  paths <- bs_iter_programs(root)
  names <- tolower(bs_path_name(paths))
  setup <- names %in% tolower(BS_DEFAULT_SETUP_NAMES) | grepl("autoexec", names, fixed = TRUE)
  expected <- sum(vapply(paths[!setup], function(p) !is.null(bs_find_log(p)), logical(1)))
  expect_gt(expected, 0L)
  seen <- list()
  logs <- list()
  bs_scan_study(root, progress = function(done, total) { seen[[length(seen) + 1L]] <<- c(done, total) },
                log_progress = function(done, total) { logs[[length(logs) + 1L]] <<- c(done, total) })
  expect_identical(vapply(seen, `[[`, integer(1), 1L), seq_along(paths))
  expect_identical(as.integer(vapply(logs, `[[`, numeric(1), 1L)), 0:expected)
  expect_true(all(vapply(logs, `[[`, numeric(1), 2L) == expected))
  none <- list()
  bs_scan_study(root, use_logs = FALSE, log_progress = function(done, total) { none[[length(none) + 1L]] <<- c(done, total) })
  expect_identical(none, list(c(0L, 0L)))
})

test_that("program walks stop at directory loops even when link detection misses them", {
  root <- bs_tmpdir()
  dir.create(file.path(root, "a", "b"), recursive = TRUE)
  path <- file.path(root, "a", "b", "x.sas")
  bs_write_text(path, "data test; run;\n")
  made <- file.symlink(file.path(root, "a"), file.path(root, "a", "b", "up"))
  if (.Platform$OS.type == "windows" && !made) skip("Windows cannot create the test symlink")
  expect_true(made)
  # The app functions are sourced, so bind in their environment rather than a package namespace.
  env <- environment(bs_iter_programs)
  original <- env$bs_is_link
  withr::defer(assign("bs_is_link", original, envir = env))
  assign("bs_is_link", function(path) FALSE, envir = env)
  expect_identical(bs_same_path(bs_iter_programs(root)), bs_same_path(path))
})

test_that("dependency cache retains large studies", {
  expect_gte(BS_DEPS_CACHE_MAX, 8192L)
})

test_that("program walks stop beyond 64 directory levels", {
  root <- bs_tmpdir()
  deep <- file.path(root, paste(rep("d", 65), collapse = "/"))
  dir.create(deep, recursive = TRUE)
  bs_write_text(file.path(deep, "too-deep.sas"), "data test; run;\n")
  expect_message(paths <- bs_iter_programs(root), "Skipped folder beyond scan depth 64:", fixed = TRUE)
  expect_length(paths, 0L)
})

test_that("program listing filters output folders and keeps language order", {
  root <- bs_tmpdir()
  for (folder in c("out.rtf", "sub", "debug", ".h")) dir.create(file.path(root, folder))
  files <- c("dm.sas", "AE.SAS", "dm.R", "ae.r", "x.py", "x.pyc", "x.Rmd", "n.rds",
             "out.rtf/hidden.sas", "sub/y.sas", "debug/z.sas", ".h/w.sas")
  for (file in files) bs_write_text(file.path(root, file), "test\n")
  expect_identical(bs_same_path(bs_iter_programs(root, "sas")), bs_same_path(file.path(root, c("AE.SAS", "dm.sas", "sub/y.sas"))))
  expect_identical(bs_same_path(bs_iter_programs(root, "r")), bs_same_path(file.path(root, c("ae.r", "dm.R"))))
  expect_identical(bs_same_path(bs_iter_programs(root, "python")), bs_same_path(file.path(root, "x.py")))
  expect_identical(bs_dir_candidates(c("a.log", "b.LST", "pgm", "v1.2", "x.sas", ".git", "debug")), c("pgm", "v1.2", "x.sas"))
})

test_that("hash parse cache reuses warm entries and reparses after clearing", {
  root <- bs_temp_study()
  bs_clear_deps_cache()
  programs <- bs_scan_study(root)
  before <- .bs_deps_cache$parse_count
  expect_true(is.environment(.bs_deps_cache$entries))
  expect_identical(bs_scan_study(root), programs)
  expect_identical(.bs_deps_cache$parse_count, before)
  bs_clear_deps_cache()
  expect_length(.bs_deps_cache$order, 0L)
  expect_identical(bs_scan_study(root), programs)
  expect_identical(.bs_deps_cache$parse_count, before + length(programs))
})

test_that("hash parse cache evicts in insertion order", {
  root <- bs_tmpdir()
  env <- environment(bs_scan_study)
  original <- env$BS_DEPS_CACHE_MAX
  withr::defer({ assign("BS_DEPS_CACHE_MAX", original, envir = env); bs_clear_deps_cache() })
  assign("BS_DEPS_CACHE_MAX", 2L, envir = env)
  bs_clear_deps_cache()
  for (name in c("a.R", "b.R", "c.R")) bs_write_text(file.path(root, name), "message('test')\n")
  bs_scan_study(root, language = "r")
  expect_length(.bs_deps_cache$entries, 2L)
  expect_length(.bs_deps_cache$order, 2L)
  expect_true(all(vapply(.bs_deps_cache$order, exists, logical(1), envir = .bs_deps_cache$entries, inherits = FALSE)))
  expect_match(.bs_deps_cache$order[1], "b.R|", fixed = TRUE)
  expect_match(.bs_deps_cache$order[2], "c.R|", fixed = TRUE)
})


test_that("SAS RTF writes handle Windows paths, wrapping and duplicate output lines", {
  d <- bs_new_deps("t_ae_pt_002.sas", "/x/t_ae_pt_002.sas")
  log <- paste(c(
    "NOTE: Writing RTF Body file: C:\\Studies\\XYZ101\\results\\t-9-10-02-51.rtf   ",
    "NOTE: Writing RTF Body file: C:\\out\\t-9-10-02-51.rtf",
    "NOTE: Writing ODS PDF output to DISK: /out/t.pdf."), collapse = "\n")
  bs_parse_log(log, d)
  expect_identical(names(d$writes), "OUTPUT.t-9-10-02-51.rtf")
  expect_identical(d$writes[[1]]$label, "t-9-10-02-51.rtf")
  expect_identical(d$writes[[1]]$sources, "log")
  expect_identical(d$writes[[1]]$line, 1L)
  expect_length(d$ods_outputs, 3L)
  expect_identical(d$ods_outputs[[3]], list(kind = "pdf", path = "/out/t.pdf"))
  wrapped <- bs_new_deps("wrapped.sas", "/x/wrapped.sas")
  bs_parse_log("NOTE: Writing RTF Body file: C:\\out\\t-9-10-02-\n      51.rtf", wrapped)
  expect_identical(wrapped$writes[[1]]$label, "t-9-10-02-51.rtf")
  upper <- bs_new_deps("upper.sas", "/x/upper.sas")
  bs_parse_log("NOTE: Writing TAGSETS.RTF Body file: /out/T_AE.RTF", upper)
  expect_identical(names(upper$writes), "OUTPUT.t_ae.rtf")
  expect_identical(upper$writes[[1]]$label, "T_AE.RTF")
})

test_that("study listing collects ordered programs, logs and metadata", {
  root <- bs_tmpdir()
  for (folder in c("debug", ".h", "d.log", "x.sas")) dir.create(file.path(root, folder))
  for (file in c("a.sas", "a.log", "b.sas", "debug/b.log", "c.sas", "d.sas",
                 "x.sas/y.sas", "E.SAS", "E.log", "debug/z.sas", ".h/w.sas")) {
    bs_write_text(file.path(root, file), "data test; run;\n")
  }
  listing <- bs_list_study(root)
  expect_identical(names(listing), c("path", "size", "mtime", "log", "log_size", "log_mtime"))
  expect_identical(bs_same_path(listing$path),
                   bs_same_path(file.path(root, c("a.sas", "b.sas", "c.sas", "d.sas", "E.SAS", "x.sas/y.sas"))))
  expected_logs <- vapply(listing$path, function(path) bs_or(bs_find_log(path), NA_character_), character(1))
  expect_identical(listing$log, unname(expected_logs))
  expect_equal(listing$size, file.info(listing$path)$size)
  expect_equal(listing$mtime, as.numeric(file.info(listing$path)$mtime))
  has_log <- !is.na(listing$log)
  expect_equal(listing$log_size[has_log], file.info(listing$log[has_log])$size)
  expect_equal(listing$log_mtime[has_log], as.numeric(file.info(listing$log[has_log])$mtime))
  expect_true(all(is.na(listing$log_size[!has_log])))
  expect_true(all(is.na(listing$log_mtime[!has_log])))
  for (i in seq_len(nrow(listing))) {
    expect_identical(bs_sig(listing$path[i], listing$size[i], listing$mtime[i]), bs_stat_sig(listing$path[i]))
  }
  bs_write_text(file.path(root, "debug", "d.log"), "NOTE: fallback\n")
  fallback <- bs_list_study(root)
  expect_identical(bs_same_path(fallback$log[match("d.sas", basename(fallback$path))]),
                   bs_same_path(bs_find_log(file.path(root, "d.sas"))))
})

test_that("log name matching follows platform case rules", {
  expect_identical(bs_match_names(c("ADSL.log", "x.log"), "adsl.LOG", windows = TRUE), c(1L, NA_integer_))
  expect_identical(bs_match_names(c("ADSL.log", "x.log"), "adsl.LOG", windows = FALSE), c(NA_integer_, NA_integer_))
})

test_that("warm study scan uses listing metadata without individual lookups", {
  root <- bs_temp_study()
  programs <- bs_scan_study(root)
  paths <- bs_iter_programs(root)
  expect_identical(bs_scan_study(root, paths = paths), programs)
  expect_identical(bs_scan_study(root, use_logs = FALSE), bs_scan_study(root, use_logs = FALSE, paths = paths))
  env <- environment(bs_scan_study)
  bindings <- c("bs_find_log", "bs_stat_sig", "bs_is_file")
  originals <- mget(bindings, envir = env)
  withr::defer(list2env(originals, envir = env))
  for (name in bindings) assign(name, function(...) stop("individual filesystem lookup"), envir = env)
  expect_identical(bs_scan_study(root), programs)
})

test_that("DICTIONARY.TABLES and DICTIONARY.COLUMNS are administrative and never add dependency evidence", {
  d <- bs_new_deps("p.sas", "/x/p.sas")
  bs_parse_source("proc sql; select * from dictionary.tables; select * from adam.adsl; quit;", d, character(0))
  bs_parse_log("NOTE: There were 2 observations read from the data set DICTIONARY.TABLES.\nNOTE: The data set DICTIONARY.TABLES has 2 observations and 1 variables.", d)
  expect_identical(labels_of(d$reads), "ADAM.ADSL")
  expect_length(d$writes, 0L)
  expect_false("DICTIONARY.TABLES" %in% d$io_label)
  bs_deps_add(d, "read", bs_ref("dictionary", "tables", "/metadata"), "source", 1L)
  expect_identical(labels_of(d$reads), "ADAM.ADSL")
  bs_deps_add(d, "read", bs_ref("DICTIONARY", "COLUMNS"), "source", 2L)
  expect_false("DICTIONARY.COLUMNS" %in% labels_of(d$reads))
  bs_parse_source("select name from dictionary.columns where libname='ADAM';", d, character(0))
  bs_parse_log("NOTE: There were 9 observations read from the data set DICTIONARY.COLUMNS.", d)
  bs_deps_add(d, "write", bs_ref("dictionary", "columns"), "source", 3L)
  expect_identical(labels_of(d$reads), "ADAM.ADSL")
  expect_length(d$writes, 0L)
  expect_false("DICTIONARY.COLUMNS" %in% toupper(d$io_label))
  bs_deps_add(d, "read", bs_ref("DICTIONARY", "MEMBERS"), "source", 4L)
  expect_true("DICTIONARY.MEMBERS" %in% labels_of(d$reads))
})
