# -*- coding: utf-8 -*-
"""`python -m app.cli agent`：看状态、出片段、写本机配置。

全部在临时 home 里跑，不碰真实 agent 配置。
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from app import cli, runtime


class CliAgentCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.home = os.path.join(self._tmp.name, "home")
        os.makedirs(self.home, exist_ok=True)
        patcher = mock.patch.dict(os.environ, {"GROWTH_HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)
        # agent 配置默认写在真实用户主目录：测试必须把它钉在临时目录，
        # 否则 `agent install` 会改到本机 ~/.cursor/mcp.json（踩过，测试写脏了真机配置）。
        from app import agent_link
        real_agents = agent_link.agents
        link_patcher = mock.patch.object(
            agent_link, "agents", lambda home=None: real_agents(self.home))
        link_patcher.start()
        self.addCleanup(link_patcher.stop)

    def run_cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def path(self, *parts):
        return os.path.join(self.home, *parts)


class StatusTest(CliAgentCase):
    def test_local_status_lists_all_agents(self):
        code, text = self.run_cli("agent", "status")
        self.assertEqual(code, 0)
        for label in ("Claude Code", "Codex", "Cursor", "DeepSeek Harness"):
            self.assertIn(label, text)

    def test_status_suggests_install_when_nothing_linked(self):
        code, text = self.run_cli("agent", "status")
        self.assertEqual(code, 0)
        self.assertIn("还没有 agent 连上", text)
        self.assertIn("agent install", text)


class SnippetTest(CliAgentCase):
    def test_local_snippet_uses_runtime(self):
        code, text = self.run_cli("agent", "snippet", "--agent", "dsh")
        self.assertEqual(code, 0)
        self.assertIn("serverName: growth", text)
        self.assertIn("GROWTH_RUNTIME", text)


class InstallTest(CliAgentCase):
    def test_install_writes_config(self):
        code, text = self.run_cli("agent", "install", "--agent", "cursor")
        self.assertEqual(code, 0)
        self.assertIn("已写入", text)
        with open(self.path(".cursor", "mcp.json"), encoding="utf-8") as fp:
            body = json.load(fp)
        self.assertIn("growth", body["mcpServers"])

    def test_dry_run_does_not_write(self):
        code, text = self.run_cli("agent", "install", "--agent", "cursor", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("演练", text)
        self.assertFalse(os.path.exists(self.path(".cursor", "mcp.json")))

    def test_install_without_agent_is_usage_error(self):
        code, _ = self.run_cli("agent", "install")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
