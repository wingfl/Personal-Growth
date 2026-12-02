# -*- coding: utf-8 -*-
"""WP0 运行时握手：随机端口、访问令牌、runtime.json 生命周期。

运行：python -m unittest tests.test_runtime -v
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import runtime, web
from app.store import Store


class ServerCase(unittest.TestCase):
    """起一个真的 HTTP 服务（port=0），用完关掉。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-runtime-")
        self.db = os.path.join(self.tmp, "growth.db")
        Store.init(self.db)
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, token="test-token", dist=None):
        self.server = web.make_server(self.db, port=0, token=token, dist=dist or os.path.join(self.tmp, "dist"))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        return self.server.server_address[1]

    def fetch(self, port, path="/api/health", token=None, header="Authorization"):
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
        if token is not None:
            if header == "Authorization":
                request.add_header("Authorization", "Bearer " + token)
            else:
                request.add_header("X-Growth-Token", token)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")


class TestPortAndToken(ServerCase):
    def test_port_zero_allocates_free_port(self):
        port = self.start()
        self.assertGreater(port, 0)
        self.assertNotEqual(port, 8765)

    def test_request_without_token_is_rejected(self):
        port = self.start("secret")
        code, body = self.fetch(port)
        self.assertEqual(code, 401)
        self.assertIn("unauthorized", body)

    def test_request_with_bearer_token_passes(self):
        port = self.start("secret")
        code, body = self.fetch(port, token="secret")
        self.assertEqual(code, 200)
        self.assertIn("ok", body)

    def test_request_with_short_header_passes(self):
        port = self.start("secret")
        code, _ = self.fetch(port, token="secret", header="X-Growth-Token")
        self.assertEqual(code, 200)

    def test_wrong_token_is_rejected(self):
        port = self.start("secret")
        code, _ = self.fetch(port, token="guess")
        self.assertEqual(code, 401)

    def test_no_token_keeps_local_development_behaviour(self):
        port = self.start(token=None)
        code, _ = self.fetch(port)
        self.assertEqual(code, 200)

    def test_write_endpoint_is_also_protected(self):
        port = self.start("secret")
        code, _ = self.fetch(port, path="/api/profile", token=None)
        self.assertEqual(code, 401)

    def test_index_html_carries_token(self):
        dist = os.path.join(self.tmp, "dist")
        os.makedirs(dist, exist_ok=True)
        with open(os.path.join(dist, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!doctype html><html><head><title>t</title></head><body></body></html>")
        port = self.start("injected-token", dist=dist)
        code, body = self.fetch(port, path="/")
        self.assertEqual(code, 200)
        self.assertIn("__GROWTH_TOKEN__", body)
        self.assertIn("injected-token", body)

    def test_index_html_without_token_is_untouched(self):
        dist = os.path.join(self.tmp, "dist")
        os.makedirs(dist, exist_ok=True)
        with open(os.path.join(dist, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!doctype html><html><head></head><body></body></html>")
        port = self.start(token=None, dist=dist)
        _, body = self.fetch(port, path="/")
        self.assertNotIn("__GROWTH_TOKEN__", body)


class TestRuntimeFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-runtime-file-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name="runtime.json"):
        return os.path.join(self.tmp, name)

    def test_write_then_read(self):
        runtime.write_runtime(self.path(), {"port": 54321, "token": "abc"})
        data = runtime.read_runtime(self.path())
        self.assertEqual(data["port"], 54321)
        self.assertEqual(data["token"], "abc")
        self.assertEqual(data["pid"], os.getpid())
        self.assertIn("started_at", data)

    def test_write_creates_parent_directory(self):
        nested = os.path.join(self.tmp, "a", "b", "runtime.json")
        runtime.write_runtime(nested, {"port": 1})
        self.assertTrue(os.path.exists(nested))

    def test_missing_file_reads_as_none(self):
        self.assertIsNone(runtime.read_runtime(self.path("nope.json")))

    def test_broken_file_reads_as_none(self):
        with open(self.path(), "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertIsNone(runtime.read_runtime(self.path()))

    def test_clear_removes_own_file(self):
        runtime.write_runtime(self.path(), {"port": 1})
        self.assertTrue(runtime.clear_runtime(self.path(), pid=os.getpid()))
        self.assertIsNone(runtime.read_runtime(self.path()))

    def test_clear_keeps_file_of_another_process(self):
        runtime.write_runtime(self.path(), {"port": 1, "pid": -1})
        self.assertFalse(runtime.clear_runtime(self.path(), pid=os.getpid()))
        self.assertIsNotNone(runtime.read_runtime(self.path()))

    def test_stale_pid_is_filtered_by_alive_only(self):
        runtime.write_runtime(self.path(), {"port": 1, "pid": -1})
        self.assertIsNotNone(runtime.read_runtime(self.path()))
        self.assertIsNone(runtime.read_runtime(self.path(), alive_only=True))

    def test_current_pid_survives_alive_only(self):
        runtime.write_runtime(self.path(), {"port": 1})
        self.assertIsNotNone(runtime.read_runtime(self.path(), alive_only=True))

    def test_token_is_long_and_unique(self):
        first, second = runtime.new_token(), runtime.new_token()
        self.assertGreaterEqual(len(first), 32)
        self.assertNotEqual(first, second)


class TestAppDirs(unittest.TestCase):
    def test_env_override_wins(self):
        old = os.environ.get("GROWTH_HOME")
        try:
            os.environ["GROWTH_HOME"] = os.path.join(tempfile.gettempdir(), "growth-home-test")
            dirs = runtime.app_dirs()
            self.assertEqual(dirs["home"], os.path.abspath(os.environ["GROWTH_HOME"]))
            self.assertTrue(dirs["db"].endswith("growth.db"))
            self.assertTrue(dirs["runtime"].endswith("runtime.json"))
        finally:
            if old is None:
                os.environ.pop("GROWTH_HOME", None)
            else:
                os.environ["GROWTH_HOME"] = old

    def test_default_home_contains_app_name(self):
        old = os.environ.pop("GROWTH_HOME", None)
        try:
            self.assertIn(runtime.APP_NAME, runtime.default_home())
        finally:
            if old is not None:
                os.environ["GROWTH_HOME"] = old


if __name__ == "__main__":
    unittest.main()
