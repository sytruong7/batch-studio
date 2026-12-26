# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
# Class and domain rank: test_classify.py case for case.

test_that("folder, name, output, override", {
  expect_identical(bs_classify("/s/pgm/sdtm/dm.sas"), c("sdtm", "folder"))
  expect_identical(bs_classify("/s/misc/adsl.sas"), c("adam", "name"))
  expect_identical(bs_classify("/s/misc/x.sas", "ADAM"), c("adam", "output"))
  expect_identical(bs_classify("/s/pgm/sdtm/dm.sas", overrides = list(dm.sas = "other")), c("other", "override"))
  expect_identical(bs_classify("/s/misc/g_km.sas"), c("tlf", "name"))
  expect_identical(bs_classify("/s/misc/suppae.sas"), c("sdtm", "name"))
  expect_identical(bs_classify("/s/misc/util.sas"), c("other", "default"))
})

test_that("DoLoup alias payload loads", {
  tmp <- bs_tmpdir()
  dir.create(file.path(tmp, ".batchstudio"))
  bs_write_text(file.path(tmp, ".batchstudio", "domain_order.json"),
                "{\"sdtmSequence\": [{\"domainName\": \"DM\"}, {\"domainName\": \"AE\"}], \"adam_datasets\": [{\"dataset\": \"ADSL\"}]}")
  order <- bs_load_domain_order(tmp)
  expect_identical(vapply(order$sdtm, `[[`, character(1), "name"), c("DM", "AE"))
  expect_identical(order$sdtm[[2]]$groupName, "Events")
})

rank_less <- function(a, b) {
  for (i in seq_along(a)) if (a[i] != b[i]) return(a[i] < b[i])
  FALSE
}

test_that("domain ranks", {
  std <- bs_standard_domain_order()
  expect_true(rank_less(bs_domain_rank("ex.sas", "sdtm", std), bs_domain_rank("ae.sas", "sdtm", std)))
  adsl <- bs_domain_rank("adsl.sas", "adam", std)
  v_adsl <- bs_domain_rank("v_adsl.sas", "adam", std)
  adlb <- bs_domain_rank("adlb.sas", "adam", std)
  expect_true(rank_less(adsl, v_adsl))
  expect_true(rank_less(v_adsl, adlb))
  expect_identical(bs_group_label("adae.sas", "adam", std), "OCCDS-AE")
  expect_identical(bs_group_label("dm.sas", "sdtm", std), "Special-Purpose")
})

test_that("default config file matches the standard", {
  order <- bs_load_domain_order(NULL, file.path(bs_test_app_dir, "config", "domain_order.json"))
  expect_identical(order$sdtm[[1]]$name, "TA")
  expect_identical(order$adam[[1]]$name, "ADSL")
})

test_that("xyz101 class, group and rank equal the Python golden", {
  golden <- jsonlite::fromJSON(file.path(BS_PARITY, "xyz101.json"), simplifyVector = FALSE)
  scan <- Filter(function(s) identical(s$name, "POST /api/scan") && identical(s$status, 200L), golden$steps)[[1]]$json
  std <- bs_load_domain_order(NULL, file.path(bs_test_app_dir, "config", "domain_order.json"))
  for (p in scan$programs) {
    cls <- bs_classify(sub("<root>", "/r", p$path, fixed = TRUE))
    expect_identical(cls[1], p$class, info = p$name)
    expect_identical(bs_group_label(p$name, cls[1], std), p$domainGroup, info = p$name)
    expect_identical(bs_domain_rank(p$name, cls[1], std), unlist(p$domainRank), info = p$name)
  }
})
