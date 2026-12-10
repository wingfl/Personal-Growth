# -*- coding: utf-8 -*-
"""连接 agent（WP7）：探测、片段、写入。

写入的目标目录全部在临时 home 里，不碰真实配置。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from app import agent_link


class Home:
    """一个临时 home，`agents(home)` 会把它当作用户目录。"""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = self._tmp.name

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def write(self, rel, text):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def read(self, rel):
        with open(self.path(rel), encoding="utf-8") as handle:
            return handle.read()

    def cleanup(self):
        self._tmp.cleanup()


def facts(rows):
    return {row["id"]: row for row in rows}


class DetectTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_empty_home_reports_nothing_installed(self):
        rows = facts(agent_link.detect(self.box.home))
        self.assertEqual(set(rows), {"claude", "codex", "cursor", "dsh"})
        self.assertFalse(any(row["exists"] for row in rows.values()))
        self.assertFalse(any(row["linked"] for row in rows.values()))
        # dsh 没装 profile 时也给出 desktop 兜底路径（新建用），四个都可以写
        self.assertTrue(rows["dsh"]["path"].endswith("cordis.patch.yml"))
        for key in ("claude", "codex", "cursor", "dsh"):
            self.assertTrue(rows[key]["writable"], key)

    def test_existing_config_is_found(self):
        self.box.write(".cursor/mcp.json", "{}")
        rows = facts(agent_link.detect(self.box.home))
        self.assertTrue(rows["cursor"]["exists"])
        self.assertFalse(rows["cursor"]["linked"])

    def test_linked_flag_reads_the_file(self):
        self.box.write(".cursor/mcp.json", json.dumps(
            {"mcpServers": {"growth": {"command": "python"}}}))
        rows = facts(agent_link.detect(self.box.home))
        self.assertTrue(rows["cursor"]["linked"])

    def test_dsh_profiles_are_globbed(self):
        self.box.write(".dsh/profiles/desktop/cordis.patch.yml", "- id: web\n")
        rows = facts(agent_link.detect(self.box.home))
        self.assertTrue(rows["dsh"]["exists"])
        self.assertTrue(rows["dsh"]["path"].endswith("cordis.patch.yml"))


class SnippetTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_json_snippet_has_command_and_args(self):
        body = json.loads(agent_link.snippet("claude", self.box.home))
        entry = body["mcpServers"]["growth"]
        self.assertTrue(entry["command"])
        self.assertEqual(entry["args"], ["-m", "app.mcp"])
        self.assertIn("GROWTH_RUNTIME", entry["env"])

    def test_toml_snippet_has_sections(self):
        text = agent_link.snippet("codex", self.box.home)
        self.assertIn("[mcp_servers.growth]", text)
        self.assertIn("[mcp_servers.growth.env]", text)

    def test_yaml_snippet_is_marked(self):
        text = agent_link.snippet("dsh", self.box.home)
        self.assertTrue(text.startswith(agent_link.MARK_BEGIN))
        self.assertTrue(text.rstrip().endswith(agent_link.MARK_END))
        self.assertIn("serverName: growth", text)

    def test_unknown_agent_is_rejected(self):
        with self.assertRaises(agent_link.AgentLinkError):
            agent_link.snippet("nobody", self.box.home)


class InstallJsonTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_creates_entry_in_new_file(self):
        result = agent_link.install("cursor", self.box.home)
        self.assertEqual(result["state"], "added")
        body = json.loads(self.box.read(".cursor/mcp.json"))
        self.assertIn("growth", body["mcpServers"])

    def test_keeps_other_entries(self):
        self.box.write(".cursor/mcp.json", json.dumps(
            {"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
        agent_link.install("cursor", self.box.home)
        body = json.loads(self.box.read(".cursor/mcp.json"))
        self.assertEqual(body["theme"], "dark")
        self.assertIn("other", body["mcpServers"])
        self.assertIn("growth", body["mcpServers"])

    def test_second_install_is_a_no_op(self):
        agent_link.install("cursor", self.box.home)
        again = agent_link.install("cursor", self.box.home)
        self.assertEqual(again["state"], "already")
        body = json.loads(self.box.read(".cursor/mcp.json"))
        self.assertEqual(list(body["mcpServers"]), ["growth"])

    def test_backup_is_written_when_file_existed(self):
        self.box.write(".cursor/mcp.json", "{}")
        result = agent_link.install("cursor", self.box.home)
        self.assertTrue(result["backup"])
        self.assertTrue(os.path.exists(result["backup"]))

    def test_broken_json_is_not_overwritten(self):
        path = self.box.write(".cursor/mcp.json", "{ 不是 JSON")
        with self.assertRaises(agent_link.AgentLinkError):
            agent_link.install("cursor", self.box.home)
        self.assertEqual(self.box.read(".cursor/mcp.json"), "{ 不是 JSON")
        self.assertTrue(os.path.exists(path))

    def test_dry_run_does_not_touch_disk(self):
        result = agent_link.install("cursor", self.box.home, dry_run=True)
        self.assertEqual(result["state"], "dry_run")
        self.assertFalse(os.path.exists(self.box.path(".cursor/mcp.json")))


class RemoteSnippetTest(unittest.TestCase):
    """服务器模式：agent 在用户电脑上，只给可复制的片段，不写入、不探测本机。"""

    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_remote_connection_points_at_server(self):
        conn = agent_link.remote_connection("http://110.42.250.139/")
        self.assertEqual(conn["env"]["GROWTH_BASE_URL"], "http://110.42.250.139")
        self.assertIn("GROWTH_TOKEN", conn["env"])
        self.assertEqual(conn["args"], ["-m", "app.mcp"])

    def test_remote_snippet_has_no_runtime(self):
        conn = agent_link.remote_connection("https://growth.example.com")
        text = agent_link.snippet("dsh", self.box.home, conn=conn)
        self.assertIn("GROWTH_BASE_URL: 'https://growth.example.com'", text)
        self.assertNotIn("GROWTH_RUNTIME", text)

    def test_remote_snippet_json_shape(self):
        conn = agent_link.remote_connection("http://1.2.3.4")
        body = json.loads(agent_link.snippet("cursor", self.box.home, conn=conn))
        entry = body["mcpServers"]["growth"]
        self.assertEqual(entry["env"]["GROWTH_BASE_URL"], "http://1.2.3.4")

    def test_status_in_remote_mode_skips_local_probe(self):
        status = agent_link.status(base_url="http://1.2.3.4", token_count=2)
        self.assertEqual(status["mode"], "remote")
        self.assertTrue(status["remote"])
        self.assertEqual(status["backend"], "http://1.2.3.4")
        self.assertEqual(status["token_count"], 2)
        self.assertFalse(any(agent["writable"] for agent in status["agents"]))
        self.assertEqual(set(status["snippets"]), {"claude", "codex", "cursor", "dsh"})

    def test_remote_connection_requires_url(self):
        with self.assertRaises(agent_link.AgentLinkError):
            agent_link.remote_connection("")

    def test_local_status_still_probes(self):
        status = agent_link.status(home=self.box.home)
        self.assertEqual(status["mode"], "local")
        self.assertEqual(len(status["agents"]), 4)


class InstallTomlTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_adds_section_after_existing_content(self):
        self.box.write(".codex/config.toml", 'model = "x"\n')
        agent_link.install("codex", self.box.home)
        text = self.box.read(".codex/config.toml")
        self.assertTrue(text.startswith('model = "x"'))
        self.assertIn("[mcp_servers.growth]", text)

    def test_reinstall_replaces_instead_of_duplicating(self):
        self.box.write(".codex/config.toml", 'model = "x"\n')
        agent_link.install("codex", self.box.home)
        again = agent_link.install("codex", self.box.home)
        self.assertEqual(again["state"], "updated")
        text = self.box.read(".codex/config.toml")
        self.assertEqual(text.count("[mcp_servers.growth]"), 1)
        self.assertEqual(text.count('model = "x"'), 1)


class InstallYamlTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_appends_marked_block(self):
        self.box.write(".dsh/profiles/desktop/cordis.patch.yml", "- id: web\n")
        agent_link.install("dsh", self.box.home)
        text = self.box.read(".dsh/profiles/desktop/cordis.patch.yml")
        self.assertTrue(text.startswith("- id: web"))
        self.assertEqual(text.count(agent_link.MARK_BEGIN), 1)

    def test_reinstall_replaces_the_block(self):
        path = self.box.write(".dsh/profiles/desktop/cordis.patch.yml", "- id: web\n")
        agent_link.install("dsh", self.box.home)
        again = agent_link.install("dsh", self.box.home)
        self.assertEqual(again["state"], "updated")
        text = self.box.read(".dsh/profiles/desktop/cordis.patch.yml")
        self.assertEqual(text.count(agent_link.MARK_BEGIN), 1)
        self.assertEqual(text.count("- id: growth-mcp-bridge"), 1)
        self.assertTrue(os.path.exists(path))

    def test_content_after_the_block_survives(self):
        self.box.write(".dsh/profiles/desktop/cordis.patch.yml",
                       "- id: web\n\n" + agent_link.MARK_BEGIN + "\n- id: old\n"
                       + agent_link.MARK_END + "\n\n- id: tail\n")
        agent_link.install("dsh", self.box.home)
        text = self.box.read(".dsh/profiles/desktop/cordis.patch.yml")
        self.assertIn("- id: tail", text)
        self.assertNotIn("- id: old", text)


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.box = Home()
        self.addCleanup(self.box.cleanup)

    def test_status_lists_installed_and_linked(self):
        agent_link.install("cursor", self.box.home)
        payload = agent_link.status(self.box.home)
        self.assertTrue(payload["ok"])
        self.assertIn("cursor", payload["installed"])
        self.assertIn("cursor", payload["linked"])
        self.assertEqual(payload["primary"], "claude")  # 本机没装 dsh
        self.assertFalse(payload["running"])
        self.assertTrue(payload["snippet"])

    def test_status_prefers_dsh_when_present(self):
        self.box.write(".dsh/profiles/desktop/cordis.patch.yml", "- id: web\n")
        payload = agent_link.status(self.box.home)
        self.assertEqual(payload["primary"], "dsh")
        self.assertIn("growth-mcp-bridge", payload["snippet"])


class RouteTest(unittest.TestCase):
    """HTTP 层：GET 看状态、GET ?agent= 看单段片段、POST 只做 dry-run。"""

    def setUp(self):
        import threading
        from unittest import mock

        from app import web
        from app.store import Store

        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.box = Home()
        self.addCleanup(self.box.cleanup)
        self.db = os.path.join(self._tmp.name, "growth.db")
        Store.init(self.db)
        dist = os.path.join(self._tmp.name, "dist")
        os.makedirs(dist, exist_ok=True)
        with open(os.path.join(dist, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!doctype html><title>t</title>")
        # 连接信息与环境里真实的 agent 目录都指到临时 home，别碰真机配置
        patcher = mock.patch.dict(os.environ, {
            "GROWTH_HOME": self.box.home,
            "GROWTH_RUNTIME": os.path.join(self.box.home, "runtime.json"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = web.make_server(self.db, 0, "127.0.0.1", dist, token=None)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def _post(self, path, body):
        try:
            with urllib.request.urlopen(
                    self._request(path, body), timeout=5) as reply:
                return reply.status, json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, self._body(exc)

    def _request(self, path, body):
        return urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")

    @staticmethod
    def _body(exc):
        try:
            return json.loads(exc.read().decode("utf-8"))
        finally:
            exc.close()

    def test_get_lists_agents(self):
        payload = self._get("/api/agent-link")
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["agents"]), 4)
        self.assertIn(payload["primary"], {"claude", "dsh"})
        self.assertIn("snippets", payload)

    def test_get_single_agent_snippet(self):
        payload = self._get("/api/agent-link?agent=codex")
        self.assertEqual(payload["agent"], "codex")
        self.assertIn("[mcp_servers.growth]", payload["snippet"])

    def test_unknown_agent_is_400(self):
        status, payload = self._get_error("/api/agent-link?agent=nobody")
        self.assertEqual(status, 400)
        self.assertIn("不认识的 agent", payload["detail"])

    def test_post_dry_run_reports_snippet_only(self):
        status, payload = self._post("/api/agent-link",
                                     {"agent": "cursor", "dry_run": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload["state"], "dry_run")
        self.assertIn("growth", payload["snippet"])
        self.assertFalse(os.path.exists(self.box.path(".cursor/mcp.json")))

    def test_post_without_agent_is_400(self):
        status, payload = self._post("/api/agent-link", {})
        self.assertEqual(status, 400)
        self.assertIn("agent", payload["detail"])

    def test_server_mode_returns_remote_snippets(self):
        """behind_proxy 时按「服务器模式」处理：给片段，不写本机配置。"""
        from app import web

        dist = self.server.dist
        proxied = web.make_server(self.db, 0, "127.0.0.1", dist, token=None,
                                  behind_proxy=True)
        thread = threading.Thread(target=proxied.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(proxied.server_close)
        self.addCleanup(proxied.shutdown)
        base = "http://127.0.0.1:%d" % proxied.server_address[1]
        with urllib.request.urlopen(base + "/api/agent-link", timeout=5) as reply:
            payload = json.loads(reply.read().decode("utf-8"))
        self.assertEqual(payload["mode"], "remote")
        self.assertIn("GROWTH_BASE_URL", payload["snippets"]["dsh"])
        self.assertNotIn("GROWTH_RUNTIME", payload["snippets"]["dsh"])

    def test_server_mode_rejects_install(self):
        from app import web

        proxied = web.make_server(self.db, 0, "127.0.0.1", self.server.dist,
                                  token=None, behind_proxy=True)
        thread = threading.Thread(target=proxied.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(proxied.server_close)
        self.addCleanup(proxied.shutdown)
        base = "http://127.0.0.1:%d" % proxied.server_address[1]
        request = urllib.request.Request(
            base + "/api/agent-link",
            data=json.dumps({"agent": "cursor"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            payload = self._body(exc)
            self.assertEqual(exc.code, 400)
            self.assertIn("服务器", payload["detail"])
        else:
            self.fail("服务器模式下不应该允许写入 agent 配置")
        self.assertFalse(os.path.exists(self.box.path(".cursor/mcp.json")))

    def test_diagnose_includes_agents(self):
        payload = self._get("/api/diagnose")
        self.assertEqual(len(payload["agents"]), 4)

    def _get_error(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as reply:
                return reply.status, json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, self._body(exc)


if __name__ == "__main__":
    unittest.main()
