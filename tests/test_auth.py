# -*- coding: utf-8 -*-
"""访问控制：口令、会话、API 令牌、登录限流，以及 Web 层的分层鉴权。

全部离线：不连模型、不碰真机配置，鉴权文件写在临时 GROWTH_HOME 里。
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import auth, web
from app.store import Store


class Home:
    """临时应用目录：鉴权文件、配置、runtime.json 都落这里。"""

    def __init__(self):
        self.path = tempfile.mkdtemp(prefix="growth-auth-home-")

    @property
    def home(self):
        return self.path

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


class AuthUnitTest(unittest.TestCase):
    """纯函数层：不经过 HTTP。"""

    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)
        self.env = {"GROWTH_HOME": self.box.home, "GROWTH_AUTH_ITERATIONS": "1000"}
        self._patch = self._mock_env(self.env)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    @staticmethod
    def _mock_env(values):
        import unittest.mock as mock
        return mock.patch.dict(os.environ, values)

    def test_password_round_trip(self):
        self.assertFalse(auth.enabled())
        auth.set_password("correct horse battery")
        self.assertTrue(auth.enabled())
        self.assertTrue(auth.verify_password("correct horse battery"))
        self.assertFalse(auth.verify_password("wrong"))
        self.assertFalse(auth.verify_password(None))

    def test_short_password_rejected(self):
        with self.assertRaises(auth.AuthError):
            auth.set_password("short")

    def test_password_not_stored_in_plaintext(self):
        auth.set_password("plaintext-check-123")
        with open(auth.auth_path(), encoding="utf-8") as handle:
            raw = handle.read()
        self.assertNotIn("plaintext-check-123", raw)
        self.assertIn("pbkdf2_sha256", raw)

    def test_session_signature_and_expiry(self):
        auth.set_password("session-check-123")
        token = auth.issue_session(ttl=60, now=1000)
        payload = auth.read_session(token, now=1010)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], "owner")
        self.assertIsNone(auth.read_session(token, now=2000))          # 过期
        self.assertIsNone(auth.read_session(token + "x", now=1010))    # 改签名
        self.assertIsNone(auth.read_session("v1.abc.def", now=1010))
        self.assertIsNone(auth.read_session(None))

    def test_session_invalid_after_password_change(self):
        auth.set_password("first-password-123")
        token = auth.issue_session()
        self.assertIsNotNone(auth.read_session(token))
        auth.set_password("second-password-123")
        self.assertIsNone(auth.read_session(token))

    def test_session_requires_password(self):
        with self.assertRaises(auth.AuthError):
            auth.issue_session()

    def test_api_token_lifecycle(self):
        created = auth.create_token("dsh")
        self.assertTrue(created["token"].startswith(auth.TOKEN_PREFIX))
        verified = auth.verify_token(created["token"])
        self.assertIsNotNone(verified)
        self.assertEqual(verified["name"], "dsh")
        self.assertIsNone(auth.verify_token("gsk_not-a-real-token"))
        self.assertIsNone(auth.verify_token(""))
        self.assertEqual(auth.describe()["token_count"], 1)
        self.assertTrue(auth.revoke_token(created["id"]))
        self.assertIsNone(auth.verify_token(created["token"]))
        self.assertEqual(auth.describe()["token_count"], 0)

    def test_token_plaintext_not_stored(self):
        created = auth.create_token("note")
        with open(auth.auth_path(), encoding="utf-8") as handle:
            raw = handle.read()
        self.assertNotIn(created["token"], raw)
        self.assertIn('"hash"', raw)

    def test_describe_never_leaks_secrets(self):
        auth.set_password("describe-check-123")
        created = auth.create_token("phone")
        described = auth.describe()
        text = json.dumps(described, ensure_ascii=False)
        self.assertNotIn("describe-check-123", text)
        self.assertNotIn(created["token"], text)
        self.assertTrue(described["enabled"])
        self.assertEqual(described["token_count"], 1)

    def test_throttle_locks_after_failures(self):
        clock = {"now": 100.0}
        gate = auth.Throttle(max_failures=3, lock_seconds=30, clock=lambda: clock["now"])
        self.assertEqual(gate.blocked("1.2.3.4"), 0)
        for _ in range(3):
            gate.fail("1.2.3.4")
        self.assertEqual(gate.blocked("1.2.3.4"), 30)
        self.assertEqual(gate.blocked("5.6.7.8"), 0)     # 别的来源不受影响
        clock["now"] += 31
        self.assertEqual(gate.blocked("1.2.3.4"), 0)
        gate.fail("1.2.3.4")
        gate.reset("1.2.3.4")
        self.assertEqual(gate.blocked("1.2.3.4"), 0)


class WebAuthCase(unittest.TestCase):
    """起真服务，验证三层鉴权与登录页。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-webauth-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db = os.path.join(self.tmp, "growth.db")
        Store.init(self.db)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home, exist_ok=True)
        self.dist = os.path.join(self.tmp, "dist")
        os.makedirs(self.dist, exist_ok=True)
        with open(os.path.join(self.dist, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!doctype html><title>t</title></head>")
        self._env = self._patch_env({"GROWTH_HOME": self.home,
                                     "GROWTH_AUTH_ITERATIONS": "1000"})
        self._env.start()
        self.addCleanup(self._env.stop)
        auth.throttle().clear()
        self.server = None
        self.thread = None

    def _patch_env(self, values):
        import unittest.mock as mock
        return mock.patch.dict(os.environ, values)

    def start(self, **kwargs):
        self.server = web.make_server(self.db, 0, "127.0.0.1", self.dist, **kwargs)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def _stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=5)

    # ---- HTTP 小工具 -------------------------------------------------
    def request(self, base, path, method="GET", body=None, headers=None, cookie=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(base + path, data=data, method=method)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        if cookie:
            request.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                return reply.status, reply.read().decode("utf-8"), reply.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8"), exc.headers

    def login(self, base, password, remember=False):
        status, text, headers = self.request(
            base, "/api/auth/login", "POST", {"password": password, "remember": remember},
            headers={"Origin": base})
        cookie = None
        raw = headers.get("Set-Cookie") or ""
        if raw:
            cookie = raw.split(";", 1)[0]
        return status, json.loads(text or "{}"), cookie


class TestNoPasswordKeepsLocalBehaviour(WebAuthCase):
    def test_open_when_no_password_and_no_token(self):
        base = self.start()
        status, text, _ = self.request(base, "/api/health")
        self.assertEqual(status, 200)
        self.assertIn("ok", text)

    def test_status_endpoint_reports_disabled(self):
        base = self.start()
        status, text, _ = self.request(base, "/api/auth/status")
        payload = json.loads(text)
        self.assertEqual(status, 200)
        self.assertFalse(payload["enabled"])
        self.assertTrue(payload["authenticated"])

    def test_login_without_password_configured(self):
        base = self.start()
        status, payload, _ = self.login(base, "anything")
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "no_password")


class TestPasswordMode(WebAuthCase):
    def setUp(self):
        super().setUp()
        auth.set_password("server-password-123")

    def test_api_requires_session(self):
        base = self.start()
        status, text, _ = self.request(base, "/api/health")
        self.assertEqual(status, 401)
        self.assertIn("unauthorized", text)

    def test_login_sets_http_only_cookie(self):
        base = self.start()
        status, payload, cookie = self.login(base, "server-password-123")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(cookie and cookie.startswith(auth.COOKIE_NAME + "="))

    def test_cookie_grants_access(self):
        base = self.start()
        _, _, cookie = self.login(base, "server-password-123")
        status, text, _ = self.request(base, "/api/health", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn('"ok"', text)
        status, payload, _ = self.request(base, "/api/auth/status", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(payload)["authenticated"])

    def test_wrong_password_is_rejected_and_throttled(self):
        base = self.start()
        for _ in range(auth.MAX_FAILURES):
            status, _, _ = self.login(base, "wrong-password")
            self.assertEqual(status, 401)
        status, payload, _ = self.login(base, "server-password-123")
        self.assertEqual(status, 429)
        self.assertEqual(payload["error"], "too_many_attempts")
        auth.throttle().clear()
        status, _, _ = self.login(base, "server-password-123")
        self.assertEqual(status, 200)

    def test_login_rejects_cross_origin(self):
        base = self.start()
        status, payload, _ = self.request(
            base, "/api/auth/login", "POST", {"password": "server-password-123"},
            headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_unauthenticated_page_redirects_to_login(self):
        base = self.start()
        request = urllib.request.Request(base + "/archive")
        opener = urllib.request.build_opener(NoRedirect)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            opener.open(request, timeout=10)
        self.assertEqual(ctx.exception.code, 302)
        self.assertEqual(ctx.exception.headers.get("Location"), "/login")

    def test_login_page_is_served(self):
        base = self.start()
        status, text, _ = self.request(base, "/login")
        self.assertEqual(status, 200)
        self.assertIn("访问口令", text)
        self.assertIn("/api/auth/login", text)

    def test_logout_clears_cookie(self):
        base = self.start()
        status, _, headers = self.request(base, "/api/auth/logout", "POST", {})
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers.get("Set-Cookie") or "")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不让 urllib 自动跟 302，方便断言重定向目标。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TestApiTokenMode(WebAuthCase):
    def setUp(self):
        super().setUp()
        auth.set_password("token-mode-password-123")
        self.created = auth.create_token("mcp")

    def test_bearer_api_token_works_without_cookie(self):
        base = self.start()
        status, text, _ = self.request(
            base, "/api/health",
            headers={"Authorization": "Bearer " + self.created["token"]})
        self.assertEqual(status, 200)
        self.assertIn('"ok"', text)

    def test_bad_bearer_rejected(self):
        base = self.start()
        status, _, _ = self.request(base, "/api/health",
                                    headers={"Authorization": "Bearer gsk_wrong"})
        self.assertEqual(status, 401)

    def test_revoked_token_stops_working(self):
        base = self.start()
        auth.revoke_token(self.created["id"])
        status, _, _ = self.request(
            base, "/api/health",
            headers={"Authorization": "Bearer " + self.created["token"]})
        self.assertEqual(status, 401)

    def test_launch_token_still_wins(self):
        """外壳的一次性 token 与口令并存时，仍然认它。"""
        base = self.start(token="one-shot")
        status, _, _ = self.request(base, "/api/health",
                                    headers={"Authorization": "Bearer one-shot"})
        self.assertEqual(status, 200)


class TestSecurityHeaders(WebAuthCase):
    def test_headers_present_on_api_and_static(self):
        base = self.start()
        _, _, headers = self.request(base, "/api/health")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        _, _, headers = self.request(base, "/")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")


class TestDocumentExtractRoute(WebAuthCase):
    """提取接口的形状：没这个资料时按 404/502 回，不 500。"""

    def test_unknown_document_does_not_crash(self):
        base = self.start()
        status, text, _ = self.request(
            base, "/api/documents/does-not-exist/extract", "POST", {},
            headers={"Origin": base})
        self.assertIn(status, (404, 502))
        self.assertIn("error", text)


if __name__ == "__main__":
    unittest.main()
