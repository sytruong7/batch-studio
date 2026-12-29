# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The HTTP layer (R: the Shiny bridge and app.R): static files, /api replies,
identity headers, access denied, scan progress, exit and text downloads."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request

from helpers import AppTest

from batchstudio import web


class WebTest(AppTest):
    def serve(self, **overrides):
        ctx = self.make_ctx(**overrides) if overrides else self.ctx
        ctx.cfg["exit_stops_server"] = True
        server = web.create_server(ctx, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        return ctx, server, thread

    def http(self, method, path, body=None, headers=None):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
        headers = dict(headers or {})
        if data is not None and not any(key.lower() == "content-type" for key in headers):
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_a_request_with_a_body_must_use_the_json_media_type(self):
        self.serve()
        path = "/api/config/settings"
        status, _, body = self.http("POST", path, {"maxWorkers": 3}, headers={"Content-Type": "text/plain"})
        self.assertEqual((status, json.loads(body)),
                         (415, {"ok": False, "error": "send JSON (Content-Type: application/json)"}))
        status, _, body = self.http("POST", path, {"maxWorkers": 3},
                                    headers={"Content-Type": "Application/JSON; charset=utf-8"})
        self.assertEqual((status, json.loads(body)["maxWorkers"]), (200, 3))
        self.assertEqual(self.http("POST", "/api/exit")[0], 200)

    def test_responses_carry_security_headers_with_optional_frame_restriction(self):
        ctx, _, _ = self.serve(guard="local")
        for guard in ("local", ""):
            ctx.cfg["guard"] = guard
            for path in ("/", "/api/version"):
                with self.subTest(path=path, guard=guard):
                    status, headers, _ = self.http("GET", path)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(headers.get("Referrer-Policy"), "same-origin")
                    self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN" if guard else None)

    def test_request_guard_checks_origin_and_host(self):
        self.serve(guard="local", allowed_hosts="batch.example.org")
        cases = [
            ({"Origin": "https://other.example"}, 403),
            ({"Origin": "null"}, 403),
            ({"Origin": "http://127.0.0.1:1"}, 403),
            ({"Host": "other.example"}, 403),
            ({"Origin": self.base}, 200),
            ({}, 200),
            ({"Host": "batch.example.org", "Origin": "https://batch.example.org"}, 200),
            ({"Origin": "https://batch.example.org"}, 200),
            ({"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site"}, 403),
            ({"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin"}, 200),
            ({"Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "cross-site"}, 200),
        ]
        for headers, expected in cases:
            with self.subTest(headers=headers):
                self.assertEqual(self.http("GET", "/api/version", headers=headers)[0], expected)

    def test_hosted_wsgi_can_leave_request_guard_unset(self):
        self.serve(guard="")
        headers = {"Host": "internal.example", "Origin": "https://app.example",
                   "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.http("GET", "/api/version", headers=headers)[0], 200)

    def test_static_files_are_served_uncached_and_traversal_is_refused(self):
        self.serve()
        status, headers, body = self.http("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store, must-revalidate")
        self.assertIn(b'window.BATCH_STUDIO_EDITION = "python"', body)
        status, headers, _ = self.http("GET", "/js/bs-app.js")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/javascript"))
        self.assertEqual(self.http("GET", "/../batchstudio/config.py")[0], 404)
        self.assertEqual(self.http("GET", "/%2e%2e/batchstudio/config.py")[0], 404)
        self.assertEqual(self.http("GET", "/nope.js")[0], 404)
        status, _, body = self.http("HEAD", "/index.html")
        self.assertEqual((status, body), (200, b""))

    def test_log_and_program_endpoints_only_open_their_file_types(self):
        self.serve()
        root = self.study()
        for name, content in [("notes.txt", "Sample notes"), ("dm.log", "NOTE: sample log"),
                              ("dm.LOG", "NOTE: sample log"), ("dm.sas", "data work.dm; run;")]:
            with open(os.path.join(root, name), "w", encoding="utf-8") as handle:
                handle.write(content)
        self.assertEqual(self.http("POST", "/api/scan", {"root": root})[0], 200)

        def get_file(route, name):
            path = urllib.parse.quote(os.path.join(root, name), safe="")
            status, _, body = self.http("GET", f"/api/{route}?path={path}")
            return status, json.loads(body)

        for route in ("log", "program"):
            with self.subTest(route=route):
                status, reply = get_file(route, "notes.txt")
                self.assertEqual((status, reply.get("error")), (403, f"not a {route} file"))
        for name in ("dm.log", "dm.LOG"):
            self.assertEqual(get_file("log", name)[0], 200)
        self.assertEqual(get_file("program", "dm.sas")[0], 200)
        status, reply = get_file("log", "missing.log")
        self.assertEqual(status, 200)
        self.assertIs(reply["found"], False)

    @unittest.skipIf(os.name == "nt", "creating a symlink may require extra privileges on Windows")
    def test_log_endpoint_checks_the_symlink_target_file_type(self):
        self.serve()
        root = self.study()
        notes = os.path.join(root, "notes.txt")
        with open(notes, "w", encoding="utf-8") as handle:
            handle.write("Sample notes")
        link = os.path.join(root, "x.log")
        os.symlink(notes, link)
        self.assertEqual(self.http("POST", "/api/scan", {"root": root})[0], 200)
        status, _, body = self.http("GET", "/api/log?path=" + urllib.parse.quote(link, safe=""))
        self.assertEqual((status, json.loads(body).get("error")), (403, "not a log file"))

    def test_scanning_a_relative_path_requires_a_full_path(self):
        self.serve()
        status, _, body = self.http("POST", "/api/scan", {"root": "."})
        self.assertEqual((status, json.loads(body).get("error")), (400, "Give the full path of the study folder"))

    def test_browse_detects_programs_other_than_sas(self):
        self.serve()
        folder = os.path.join(self.tmp, "r-study")
        os.mkdir(folder)
        with open(os.path.join(folder, "a.R"), "w", encoding="utf-8") as handle:
            handle.write("1 + 1\n")
        status, _, body = self.http("GET", "/api/browse?path=" + urllib.parse.quote(folder, safe=""))
        self.assertEqual(status, 200)
        reply = json.loads(body)
        self.assertIs(reply["hasPrograms"], True)
        self.assertIs(reply["hasSas"], False)

    def test_version_offers_the_bundled_sample_study_unless_server_roots_exclude_it(self):
        from helpers import APP
        from batchstudio import util
        sample = os.path.join(APP, "sample")
        self.assertTrue(os.path.isdir(sample))
        status, body = self.call("GET", "/api/version")
        self.assertEqual((status, body["sampleRoot"]), (200, util.norm_root(sample)))
        other = os.path.join(self.tmp, "server-root")
        os.makedirs(other)
        status, body = self.call("GET", "/api/version", ctx=self.make_ctx(server_roots=other))
        self.assertEqual((status, body["sampleRoot"]), (200, ""))

    def test_api_replies_are_json_with_the_r_status_codes(self):
        self.serve()
        status, headers, body = self.http("GET", "/api/version")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        version = json.loads(body)
        self.assertEqual((version["edition"], version["engine"], version["displayVersion"]), ("python", "python", "Beta 0.3.1"))
        self.assertEqual(self.http("GET", "/api/nothing")[0], 404)
        status, _, body = self.http("POST", "/api/plan", b"{bad")
        self.assertEqual(status, 400)
        self.assertTrue(json.loads(body)["error"].startswith("Invalid JSON: "))
        self.assertEqual(self.http("POST", "/api/plan", b"\xff\xfe")[0], 400)
        status, headers, body = self.http("GET", "/api/release-notes")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/markdown; charset=utf-8"))
        self.assertTrue(body.startswith(b"# Batch Studio release notes"))

    def test_a_text_download_carries_its_file_name(self):
        self.serve()
        root = self.study()
        self.http("POST", "/api/scan", {"root": root})
        status, headers, body = self.http("POST", "/api/export/script", {"root": root, "order": ["ts.sas"], "os": "windows"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="batchsubmit.bat"')
        self.assertTrue(body.startswith(b"@echo off"))

    def test_identity_comes_from_a_configured_header_only(self):
        ctx, _, _ = self.serve(user_header="X-Remote-User")
        status, _, body = self.http("GET", "/api/whoami", headers={"X-Remote-User": "jdoe"})
        self.assertEqual(json.loads(body)["id"], "jdoe")
        self.assertEqual(json.loads(body)["source"], "session")
        self.assertIs(json.loads(body)["isAdmin"], True)
        ctx.cfg["admins"] = ["boss"]
        status, _, body = self.http("GET", "/api/whoami", headers={"X-Remote-User": "jdoe"})
        self.assertIs(json.loads(body)["isAdmin"], False)
        status, _, body = self.http("GET", "/api/whoami", headers={"X-Other": "jdoe"})
        self.assertEqual(json.loads(body)["source"], "os")

    def test_saved_missing_sas_command_reports_that_it_was_not_found(self):
        self.serve()
        command = os.path.join(self.tmp, "missing-sas")
        status, _, body = self.http("POST", "/api/config/settings", {"sasExecutable": command})
        self.assertEqual(status, 200)
        self.assertIs(json.loads(body)["sasInfo"]["found"], False)
        self.assertNotIn("sasInfo", json.loads(self.http("GET", "/api/config/settings")[2]))

    def test_an_unconfigured_header_is_ignored(self):
        self.serve()
        status, _, body = self.http("GET", "/api/whoami", headers={"X-Remote-User": "jdoe",
                                                                   "RStudio-Connect-Credentials": '{"user": "x"}'})
        self.assertEqual(json.loads(body)["source"], "os")

    def test_posit_connect_credentials_are_used_on_connect(self):
        os.environ["RSTUDIO_PRODUCT"] = "CONNECT"
        self.addCleanup(os.environ.pop, "RSTUDIO_PRODUCT", None)
        self.serve()
        status, _, body = self.http("GET", "/api/whoami", headers={"RStudio-Connect-Credentials": '{"user": "asmith"}'})
        self.assertEqual(json.loads(body)["id"], "asmith")

    def test_users_outside_the_allowlist_are_denied_every_api_call(self):
        self.serve(user_header="X-Remote-User", users="alice", admins="alice")
        status, _, body = self.http("GET", "/api/whoami", headers={"X-Remote-User": "bob"})
        reply = json.loads(body)
        self.assertEqual(status, 403)
        self.assertTrue(reply["accessDenied"])
        self.assertEqual(reply["title"], "Access denied")
        self.assertEqual(reply["message"], "bob is not allowed to use Batch Studio on this server. Ask an administrator to add you.")
        self.assertEqual(self.http("GET", "/api/studies", headers={"X-Remote-User": "bob"})[0], 403)
        self.assertEqual(self.http("GET", "/api/studies", headers={"X-Remote-User": "alice"})[0], 200)
        self.assertEqual(self.http("GET", "/")[0], 200)

    def test_scan_progress_is_recorded_for_the_scan_token(self):
        ctx, _, _ = self.serve()
        root = self.study()
        status, _, _ = self.http("POST", "/api/scan", {"root": root}, headers={"X-BS-Scan-Id": "tok-1"})
        self.assertEqual(status, 200)
        status, _, body = self.http("GET", "/api/scan-progress?id=tok-1")
        progress = json.loads(body)
        self.assertEqual(progress["done"], progress["total"])
        self.assertEqual((progress["logsDone"], progress["logsTotal"]), (2, 2))
        self.assertEqual(json.loads(self.http("GET", "/api/scan-progress?id=other")[2]), {})

    def test_progress_polling_answers_while_a_scan_holds_the_lock(self):
        ctx, _, _ = self.serve()
        ctx.lock.acquire()
        try:
            started = time.time()
            status, _, _ = self.http("GET", "/api/scan-progress?id=x")
            self.assertEqual(status, 200)
            self.assertLess(time.time() - started, 5)
        finally:
            ctx.lock.release()

    def test_exit_replies_first_then_stops_a_local_server(self):
        _, server, thread = self.serve()
        status, _, body = self.http("POST", "/api/exit")
        self.assertEqual((status, json.loads(body)), (200, {"stopped": True}))
        thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_a_hosted_exit_only_ends_the_page(self):
        ctx, _, thread = self.serve()
        ctx.cfg["exit_stops_server"] = False
        status, _, body = self.http("POST", "/api/exit")
        self.assertEqual(json.loads(body), {"stopped": False})
        time.sleep(0.6)
        self.assertTrue(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
