# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Persistence and configuration (R: test-store.R, test-config.R)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from unittest import mock

from helpers import APP, AppTest

from batchstudio import config, store, util


def _next(replies):
    reply = replies.pop(0)
    if isinstance(reply, Exception):
        raise reply
    return reply


class StoreTest(AppTest):
    def test_a_busy_json_file_is_read_again_and_never_set_aside(self):
        path = os.path.join(store.data_dir(), "busy.json")
        store.write_json(path, {"a": 1})
        read = store.jsonio.read_text
        replies = [PermissionError("busy"), '{"a"']
        with mock.patch.object(store.jsonio, "read_text", side_effect=lambda p: _next(replies) if replies else read(p)):
            self.assertEqual(store.read_json(path, None), {"a": 1})
        with mock.patch.object(store.jsonio, "read_text", side_effect=PermissionError("busy")), \
                mock.patch.object(store.time, "sleep"):
            self.assertEqual(store.read_json(path, "default"), "default")
        self.assertTrue(os.path.isfile(path))

    def test_a_corrupt_json_file_is_set_aside_and_the_default_returned(self):
        path = os.path.join(store.data_dir(), "settings.json")
        with open(path, "w") as handle:
            handle.write("{not json")
        self.assertEqual(store.read_json(path, {"d": 1}), {"d": 1})
        self.assertFalse(os.path.exists(path))
        self.assertTrue(any(f.startswith("settings.json.corrupt-") for f in os.listdir(store.data_dir())))

    def test_atomic_writes_leave_no_temp_files_and_replace_in_place(self):
        path = os.path.join(self.tmp, "x", "a.json")
        store.write_json(path, {"a": 1})
        store.write_json(path, {"a": [1, 2], "b": {}, "c": 1.0, "d": "é"})
        self.assertEqual(os.listdir(os.path.dirname(path)), ["a.json"])
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '{\n  "a": [\n    1,\n    2\n  ],\n  "b": {},\n  "c": 1.0,\n  "d": "é"\n}')

    def test_settings_keep_known_keys_only_and_clamp_max_workers(self):
        saved = store.save_settings({"maxWorkers": 99, "bogus": 1, "sasExecutable": "/opt/sas"})
        self.assertEqual(saved["maxWorkers"], 16)
        self.assertNotIn("bogus", saved)
        self.assertEqual(store.save_settings({"maxWorkers": "0"})["maxWorkers"], 1)
        with self.assertRaises(ValueError):
            store.save_settings({"maxWorkers": "x"})
        with self.assertRaises(ValueError):
            store.save_settings({"maxWorkers": None})
        self.assertEqual(list(store.load_settings())[:4], ["sasExecutable", "sasOptions", "rExecutable", "rOptions"])

    def test_settings_reject_invalid_values_without_writing(self):
        store.save_settings({"timeoutMinutes": 2})
        path = os.path.join(store.data_dir(), "settings.json")
        with open(path, "rb") as handle:
            before = handle.read()
        for value in ("soon", -1, True):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "Timeout must be 0 or more minutes"):
                    store.save_settings({"maxWorkers": 4, "timeoutMinutes": value})
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), before)
        with self.assertRaisesRegex(ValueError, "sasExecutable must be text"):
            store.save_settings({"sasExecutable": 4})
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)
        self.assertEqual(store.save_settings({"timeoutMinutes": "5"})["timeoutMinutes"], 5)
        self.assertEqual(store.read_json(path, {})["timeoutMinutes"], 5)

    def test_environment_commands_override_settings(self):
        os.environ["BATCH_STUDIO_SAS_CMD"] = "fake sas"
        os.environ["BATCH_STUDIO_R_CMD"] = "/r/Rscript"
        os.environ["BATCH_STUDIO_PYTHON_CMD"] = "/py/python"
        s = store.load_settings()
        self.assertEqual((s["sasExecutable"], s["rExecutable"], s["pythonExecutable"]),
                         ("fake sas", "/r/Rscript", "/py/python"))

    def test_blank_options_use_version_defaults_and_are_stored_as_null(self):
        saved = store.save_settings({"rOptions": "  ", "pythonOptions": None})
        with open(os.path.join(store.data_dir(), "settings.json")) as handle:
            raw = json.load(handle)
        self.assertIsNone(raw["rOptions"])
        self.assertIsNone(raw["pythonOptions"])
        self.assertTrue(saved["rOptions"] is None or isinstance(saved["rOptions"], str))
        self.assertIn(store.load_settings()["rOptions"], ("--verbose --no-echo", "--verbose --slave"))

    def test_version_tiers(self):
        self.assertEqual(config.default_python_options(""), "-u -W always -X tracemalloc=25")
        self.assertEqual(config.default_python_options("3.11.2"), "-u -X dev -W always -X tracemalloc=25")
        self.assertEqual(config.default_python_options("3.5"), "-u -W always -X tracemalloc=25")
        self.assertEqual(config.default_python_options("2.7"), "-u -W always")
        self.assertEqual(config.default_r_options("4.3.3"), "--verbose --no-echo")
        self.assertEqual(config.default_r_options("3.6"), "--verbose --slave")
        self.assertEqual(config.default_r_options(""), "--verbose --slave")

    def test_detected_interpreter_info_is_returned_by_get_but_never_saved(self):
        status, body = self.call("GET", "/api/config/settings")
        self.assertIn("rInfo", body)
        self.assertIn("pyInfo", body)
        store.save_settings({"maxWorkers": 3})
        with open(os.path.join(store.data_dir(), "settings.json")) as handle:
            raw = json.load(handle)
        self.assertNotIn("rInfo", raw)
        self.assertNotIn("pyInfo", raw)

    def test_recent_studies_are_deduplicated_newest_first_capped_at_20(self):
        for i in range(25):
            store.remember_study(f"/s/{i}")
        store.remember_study("/s/3", "  Batch\tThree ")
        rows = store.recent_studies()
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0], {"root": "/s/3", "name": "Batch Three", "lastOpened": rows[0]["lastOpened"]})
        store.remember_study("/s/3")
        self.assertEqual(store.recent_studies()[0]["name"], "Batch Three")

    def test_a_study_can_be_taken_off_the_recent_list(self):
        store.remember_study("/a")
        store.remember_study("/b")
        self.assertEqual([r["root"] for r in store.forget_study("/a")], ["/b"])
        self.assertEqual([r["root"] for r in store.recent_studies()], ["/b"])
        self.assertEqual(len(store.forget_study("/none")), 1)

    def test_batch_names_are_cleaned(self):
        self.assertEqual(util.clean_batch_name(" a\x01b\n "), "a b")
        self.assertEqual(util.clean_batch_name(5), "")
        self.assertEqual(len(util.clean_batch_name("x" * 200)), 80)

    def test_study_maps_lower_case_their_keys(self):
        root = os.path.join(self.tmp, "s")
        store.write_json(store.study_file(root, "classes.json"), {"ADSL.sas": "adam", "x.sas": 3})
        self.assertEqual(store.load_study_map(root, "classes.json"), {"adsl.sas": "adam", "x.sas": "3"})

    def test_study_language_defaults_safely_and_validates(self):
        root = os.path.join(self.tmp, "s")
        self.assertEqual(store.study_language(root), "sas")
        store.write_json(store.study_file(root, "language.json"), {"language": "cobol"})
        self.assertEqual(store.study_language(root), "sas")
        store.save_study_language(root, "python")
        self.assertEqual(store.study_language(root), "python")
        with self.assertRaises(ValueError):
            store.save_study_language(root, "r ")

    def test_path_helpers(self):
        self.assertEqual(util.with_suffix("/a/b/prog.sas", ".log", windows=False), "/a/b/prog.log")
        self.assertEqual(util.with_suffix("C:\\a\\prog.sas", ".log", windows=True), "C:\\a\\prog.log")
        self.assertEqual(util.path_parent("/a/b/../c/x.sas", windows=False), "/a/c")
        self.assertEqual(util.path_parent("C:\\x.sas", windows=True), "C:\\")
        self.assertEqual(util.path_name("C:", windows=True), "")
        self.assertEqual(util.path_stem(".hidden"), ".hidden")
        self.assertEqual(util.file_ext("a.r~"), "")
        self.assertEqual(util.file_ext("a.sas7bdat"), "sas7bdat")
        self.assertTrue(util.within("/a/b/c", "/a/b", windows=False))
        self.assertFalse(util.within("/a/bc", "/a/b", windows=False))


class ConfigTest(unittest.TestCase):
    def test_windows_python_skips_store_placeholder_and_uses_the_launcher(self):
        placeholder = r"C:\Users\sample\AppData\Local\Microsoft\WINDOWSAPPS\python3.EXE"
        launcher = r"C:\Windows\py.exe"
        executable = r"C:\Installed Python\python.exe"
        which = {"python3": placeholder, "python": placeholder, "py": launcher}.get
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=f"{executable}\n"))
        self.assertEqual(config.detect_python(windows=True, which=which, run=run), f'"{executable}"')
        self.assertEqual(run.call_args.args[0], [launcher, "-3", "-c", "import sys; print(sys.executable)"])
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_windows_rscript_chooses_the_newest_system_or_user_install(self):
        system = r"C:\Program Files\R\R-4.9.3\bin\Rscript.exe"
        user = r"C:\User Data\Programs\R\R-4.10.0\bin\Rscript.exe"
        found = {r"C:\Program Files\R\R-*\bin\Rscript.exe": [system],
                 r"C:\User Data\Programs\R\R-*\bin\Rscript.exe": [user]}
        self.assertEqual(config.detect_rscript(windows=True, which=lambda name: None,
                                             glob_paths=lambda pattern: found[pattern],
                                             env={"LOCALAPPDATA": r"C:\User Data"}), f'"{user}"')

    def test_default_executable_lookup_on_other_platforms(self):
        lookup = {"python3": "/usr/bin/python3", "python": "/opt/python", "Rscript": "/opt/R home/Rscript"}.get
        self.assertEqual(config.detect_python(windows=False, which=lookup), "/usr/bin/python3")
        self.assertEqual(config.detect_python(windows=False, which=lambda name: None), "python3")
        self.assertEqual(config.detect_rscript(windows=False, which=lookup), '"/opt/R home/Rscript"')

    def test_default_data_dir_per_os(self):
        self.assertEqual(store.default_data_dir("win32", {"LOCALAPPDATA": "C:\\Profiles\\x\\AppData\\Local"}, "/h"),
                         os.path.join("C:\\Profiles\\x\\AppData\\Local", "Batch Studio"))
        self.assertEqual(store.default_data_dir("darwin", {}, "/h").replace("\\", "/"), "/h/Library/Application Support/Batch Studio")
        self.assertEqual(store.default_data_dir("linux", {"XDG_DATA_HOME": "/x"}, "/h").replace("\\", "/"), "/x/Batch Studio")
        self.assertEqual(store.default_data_dir("linux", {"XDG_DATA_HOME": "rel"}, "/h").replace("\\", "/"), "/h/.local/share/Batch Studio")

    def test_a_flag_beats_the_environment_which_beats_the_default(self):
        os.environ["BATCH_STUDIO_ADMINS"] = "a, b"
        try:
            self.assertEqual(config.load_config({}, app_dir=APP)["admins"], ["a", "b"])
            self.assertEqual(config.load_config({"admins": "c"}, app_dir=APP)["admins"], ["c"])
        finally:
            del os.environ["BATCH_STUDIO_ADMINS"]
        self.assertEqual(config.load_config({}, app_dir=APP)["admins"], [])

    def test_server_roots_drop_folders_that_do_not_exist(self):
        cfg = config.load_config({"server_roots": f"/nope{os.pathsep}{APP}"}, app_dir=APP)
        self.assertEqual(cfg["server_roots"], [APP])
        self.assertEqual(cfg["dropped_roots"], ["/nope"])

    def test_flags_and_lists_parse(self):
        self.assertTrue(config.flag("yes"))
        self.assertFalse(config.flag("FALSE"))
        self.assertTrue(config.flag("maybe", True))
        self.assertEqual(config.split_list(" a ,, b"), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
