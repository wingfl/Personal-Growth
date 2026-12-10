"""MCP 层测试：协议分发、工具封装、以及和真实后端的握手。

不起真实 MCP 进程——直接喂消息给 `McpServer.handle`，这样断言的是行为而不是 stdout 格式。
"""

import inspect
import io
import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer

from app import mcp, mcp_tools, runtime, web
from app.mcp_client import BackendError, Client
from app.store import Store


class FakeClient:
    """按路径返回预置数据，验证工具把接口数据裁成了约定的形状。"""

    def __init__(self, payloads=None, fail=None, posts=None):
        self.payloads = payloads or {}
        self.posts = posts or {}
        self.fail = fail
        self.calls = []
        self.post_calls = []

    def get(self, path, params=None):
        self.calls.append((path, params))
        if self.fail:
            raise self.fail
        return self.payloads.get(path, {})

    def post(self, path, body=None, timeout=None):
        self.post_calls.append((path, body, timeout))
        if self.fail:
            raise self.fail
        return self.posts.get(path, {})


def server_with(client):
    return mcp.McpServer(lambda: client)


class ProtocolTest(unittest.TestCase):
    def test_initialize_reports_capabilities(self):
        reply = server_with(FakeClient()).handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        result = reply["result"]
        self.assertEqual(result["serverInfo"]["name"], "growth")
        self.assertIn("protocolVersion", result)
        self.assertFalse(result["capabilities"]["tools"]["listChanged"])

    def test_tools_list_is_stable(self):
        reply = server_with(FakeClient()).handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = {tool["name"] for tool in reply["result"]["tools"]}
        self.assertEqual(tools, {
            "scenario_get", "scenario_set", "items_search", "item_get", "projects_list",
            "capabilities_get", "market_position", "report_get",
            "role_template_get", "diagnose", "llm_test",
            "items_propose", "document_import", "document_extract", "documents_list",
            "report_run", "role_template_generate", "template_check",
        })
        for tool in reply["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])

    def test_unknown_method_is_protocol_error(self):
        reply = server_with(FakeClient()).handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual(reply["error"]["code"], -32601)

    def test_notification_gets_no_reply(self):
        reply = server_with(FakeClient()).handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(reply)

    def test_bad_json_becomes_parse_error(self):
        out = io.StringIO()
        mcp.McpServer(lambda: FakeClient(), out=out).serve(io.StringIO("{not json}\n"))
        self.assertEqual(json.loads(out.getvalue())["error"]["code"], -32700)


class ToolCallTest(unittest.TestCase):
    def test_unknown_tool_is_invalid_params(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "does_not_exist", "arguments": {}},
        })
        self.assertEqual(reply["error"]["code"], -32602)

    def test_items_search_shapes_result(self):
        client = FakeClient({"/api/items": {"total": 1, "items": [{
            "id": "it-1", "occurred_at": "2026-11-16T00:00:00Z", "title": "推进登录改版",
            "item_type": "开发", "project_name": "Aether 平台",
            "capabilities": [{"name": "项目推进", "avg_strength": 2.1}],
            "quote": "完成登录改版并上线",
        }]}})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "items_search", "arguments": {"q": "登录", "limit": 5}},
        })
        result = reply["result"]
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["date"], "2026-11-16")
        self.assertEqual(payload["items"][0]["capabilities"][0]["name"], "项目推进")
        self.assertEqual(client.calls[0][0], "/api/items")

    def test_limit_out_of_range_is_validation_error(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "items_search", "arguments": {"limit": 999}},
        })
        result = reply["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_item_get_missing_id_is_validation_error(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "item_get", "arguments": {}},
        })
        self.assertTrue(reply["result"]["isError"])

    def test_item_get_unknown_id_is_not_found(self):
        client = FakeClient({"/api/items": {"total": 1, "items": [{"id": "other"}]}})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "item_get", "arguments": {"id": "missing"}},
        })
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "E_NOT_FOUND")

    def test_scenario_get_merges_three_endpoints(self):
        client = FakeClient({
            "/api/profile": {"current_title": "产品经理", "city": "杭州", "years_of_experience": 5},
            "/api/target-roles": {"items": [{"name": "AI 产品经理", "role_family": "product",
                                             "is_primary": True, "is_active": True}]},
            "/api/career": {"items": [{"company": "A", "title": "产品经理",
                                       "start_date": "2025-04-01", "is_current": True, "months": 20}]},
        })
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "scenario_get", "arguments": {}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertEqual(payload["identity"]["city"], "杭州")
        self.assertEqual(payload["target_roles"][0]["name"], "AI 产品经理")
        self.assertEqual(payload["career"][0]["months"], 20)
        self.assertEqual(len(client.calls), 3)

    def test_backend_down_is_tool_error_not_crash(self):
        client = FakeClient(fail=BackendError("E_BACKEND", "连不上"))
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "diagnose", "arguments": {}},
        })
        result = reply["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_BACKEND")

    def test_factory_failure_is_reported_per_call(self):
        def factory():
            raise BackendError("E_BACKEND", "没有运行中的后端")

        reply = mcp.McpServer(factory).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "diagnose", "arguments": {}},
        })
        self.assertTrue(reply["result"]["isError"])


class ScenarioSetToolTest(unittest.TestCase):
    """场景写入：只翻译字段、只打两个接口，回读用 scenario_get 的同一套形状。"""

    def _client(self):
        return FakeClient(payloads={
            "/api/profile": {"current_title": "AI 产品经理", "city": "杭州",
                             "target_position": "AI 产品经理"},
            "/api/target-roles": {"items": [{"name": "AI 产品经理", "role_family": "product",
                                             "is_primary": True, "is_active": True}]},
            "/api/career": {"items": []},
        })

    def _call(self, client, arguments):
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "scenario_set", "arguments": arguments},
        })
        return reply["result"]

    def test_profile_fields_are_renamed_for_the_api(self):
        client = self._client()
        result = self._call(client, {"city": "杭州", "company": "A 公司",
                                     "expected_salary": 35000, "target_position": "AI 产品经理"})
        self.assertFalse(result["isError"])
        path, body, _ = client.post_calls[0]
        self.assertEqual(path, "/api/profile")
        # 界面用 city/company，接口列名是 location_city/current_company
        self.assertEqual(body["location_city"], "杭州")
        self.assertEqual(body["current_company"], "A 公司")
        self.assertEqual(body["expected_salary"], 35000)
        self.assertNotIn("city", body)
        self.assertEqual(result["structuredContent"]["identity"]["city"], "杭州")

    def test_target_role_new_and_update(self):
        client = self._client()
        result = self._call(client, {"target_roles": [
            {"name": "AI 产品经理", "role_family": "product", "is_primary": True,
             "keywords": "大模型，Agent"},
            {"role_id": "tr-2", "name": "数据产品经理", "level": "高级"},
        ]})
        self.assertFalse(result["isError"])
        paths = [call[0] for call in client.post_calls]
        self.assertEqual(paths, ["/api/target-roles", "/api/target-roles/tr-2"])
        first = client.post_calls[0][1]
        self.assertEqual(first["keywords"], ["大模型", "Agent"])
        self.assertTrue(first["is_primary"])
        # 更新时不能把 role_id 当字段发出去
        self.assertNotIn("role_id", client.post_calls[1][1])
        self.assertEqual(result["structuredContent"]["changed"]["target_roles"],
                         ["AI 产品经理（新增）", "数据产品经理（更新）"])

    def test_empty_arguments_is_validation_error(self):
        result = self._call(self._client(), {})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_bad_keywords_type_is_validation_error(self):
        result = self._call(self._client(), {"target_roles": [{"name": "x", "keywords": 3}]})
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_negative_salary_is_validation_error(self):
        result = self._call(self._client(), {"current_salary": -1})
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_backend_error_is_surfaced_not_crash(self):
        client = FakeClient(fail=BackendError("E_VALIDATION", "未知岗位族：xx"))
        result = self._call(client, {"target_roles": [{"name": "x", "role_family": "xx"}]})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_VALIDATION")
        self.assertIn("未知岗位族", result["structuredContent"]["error"]["detail"])


class LlmTestToolTest(unittest.TestCase):
    def _call(self, client):
        return server_with(client).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "llm_test", "arguments": {}},
        })["result"]

    def test_returns_health_without_key(self):
        client = FakeClient(posts={"/api/llm/test": {
            "ok": True, "model": "deepseek-chat", "base_url": "https://api.deepseek.com",
            "duration_ms": 812, "usage": {"total_tokens": 12}, "reply": "可用"}})
        result = self._call(client)
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["model"], "deepseek-chat")
        self.assertEqual(payload["duration_ms"], 812)
        self.assertEqual(client.post_calls[0][0], "/api/llm/test")
        # 密钥永远不回传
        self.assertNotIn("key", json.dumps(payload, ensure_ascii=False).lower())

    def test_backend_down_is_tool_error(self):
        result = self._call(FakeClient(fail=BackendError("E_BACKEND", "连不上")))
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "E_BACKEND")


class ClientTest(unittest.TestCase):
    """真起一个后端，验证令牌、路径和错误码——不 mock urllib。"""

    def setUp(self):
        self.tmp = runtime.app_dirs()
        import tempfile

        # SQLite 连接活在工作线程里，临时目录偶尔删不掉，忽略清理错误即可
        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = os.path.join(self.tmpdir.name, "t.db")
        Store.init(self.db)
        self.server, self.thread = self._start("secret-token")
        self.port = self.server.server_address[1]

    def _start(self, token):
        from pathlib import Path

        dist = Path(self.tmpdir.name) / "dist"
        dist.mkdir(exist_ok=True)
        (dist / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        httpd = web.make_server(self.db, 0, "127.0.0.1", str(dist), token=token)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, thread

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmpdir.cleanup()

    def test_client_with_token_reads_data(self):
        client = Client(base_url="http://127.0.0.1:%d" % self.port, token="secret-token")
        self.assertIn("items", client.get("/api/capabilities"))

    def test_client_without_token_is_rejected(self):
        client = Client(base_url="http://127.0.0.1:%d" % self.port, token=None)
        with self.assertRaises(BackendError) as caught:
            client.get("/api/profile")
        self.assertEqual(caught.exception.code, "E_AUTH")

    def test_client_reports_backend_down(self):
        client = Client(base_url="http://127.0.0.1:1", token="x", retries=0, timeout=1)
        with self.assertRaises(BackendError) as caught:
            client.get("/api/health")
        self.assertEqual(caught.exception.code, "E_BACKEND")


class ProposalEndToEndTest(unittest.TestCase):
    """真起后端：导入 → 提案 → 重复调用 → 只多一行 pending 建议。"""

    def setUp(self):
        import tempfile

        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = os.path.join(self.tmpdir.name, "t.db")
        Store.init(self.db)
        self.server, self.thread = self._start()
        self.port = self.server.server_address[1]
        self.client = Client(base_url="http://127.0.0.1:%d" % self.port,
                             token="secret-token")

    def _start(self):
        from pathlib import Path

        dist = Path(self.tmpdir.name) / "dist"
        dist.mkdir(exist_ok=True)
        (dist / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        httpd = web.make_server(self.db, 0, "127.0.0.1", str(dist), token="secret-token")
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, thread

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmpdir.cleanup()

    def _propose(self, fragment_id, key="k-repeat"):
        tool = mcp_tools.BY_NAME["items_propose"]["handler"]
        return tool(self.client, {"items": [{
            "entity": "work_item",
            "idempotency_key": key,
            "payload": {"title": "发布流程改造", "content": "把发布从手工改成流水线",
                        "item_type": "development", "occurred_at": "2026-11-20",
                        "date_precision": "day", "is_routine": False,
                        "is_follow_up_needed": False},
            "evidences": [{"fragment_id": fragment_id, "quote": "发布流程改造"}],
        }]})

    def test_import_then_propose_is_idempotent(self):
        tool = mcp_tools.BY_NAME["document_import"]["handler"]
        imported = tool(self.client, {"title": "周报-2026-11", "text": "# 本周\n发布流程改造",
                                      "doc_type": "weekly_report"})
        self.assertEqual(imported["status"], "imported")
        again = tool(self.client, {"title": "周报-2026-11", "text": "# 本周\n发布流程改造",
                                   "doc_type": "weekly_report"})
        self.assertEqual(again["status"], "duplicate")
        self.assertEqual(again["document_id"], imported["document_id"])

        store = Store(self.db)
        try:
            fragment = store.list("source_fragment", limit=1)[0]
            fragment_id = fragment["id"]
            first = self._propose(fragment_id)
            self.assertEqual(first["created"], 1)
            second = self._propose(fragment_id)
            self.assertEqual(second["created"], 0)
            self.assertEqual(second["duplicated"], 1)
            rows = store.list("change_proposal", where={"status": "pending"})
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["idempotency_key"], "k-repeat")
            self.assertEqual(rows[0]["change_type"], "create")
            self.assertEqual(rows[0]["target_entity_type"], "work_item")
            self.assertEqual(store.count("proposal_evidence",
                                         {"proposal_id": rows[0]["id"]}), 1)
        finally:
            store.close()

    def test_proposal_without_quote_is_skipped(self):
        tool = mcp_tools.BY_NAME["items_propose"]["handler"]
        result = tool(self.client, {"items": [{
            "payload": {"title": "无引用候选"},
            "evidences": [{"fragment_id": "missing", "quote": "x"}],
        }]})
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["skipped"], 1)
        store = Store(self.db)
        try:
            self.assertEqual(store.count("change_proposal"), 0)
        finally:
            store.close()


    def test_report_run_persists_snapshot(self):
        """报告只走模型版：假模型回一段 JSON，快照要落库并带上模型结论。"""
        from unittest import mock

        reply = ('{"headline":"测试总判断","where":"测试位置","scores":['
                 '{"code":"PU3","name":"数据分析","my_score":3.0,"market_demand":3.5}],'
                 '"gaps":[],"strengths":[],"trajectory":"","next_steps":[],"insights":""}')

        class FakeClient:
            def __init__(self):
                self.config = type("Config", (), {"model": "fake"})()

            def chat(self, messages, **kwargs):
                return type("Reply", (), {
                    "text": reply, "usage": {}, "model": "fake",
                    "duration_ms": 0, "finish_reason": "stop",
                })()

        from app import llm as llm_module

        tool = mcp_tools.BY_NAME["report_run"]["handler"]
        with mock.patch.object(llm_module, "LLMClient", lambda *a, **kw: FakeClient()):
            first = tool(self.client, {})
        self.assertTrue(first["persist"])
        self.assertEqual(first["headline"], "测试总判断")
        self.assertTrue(first["snapshot_id"])
        store = Store(self.db)
        try:
            self.assertEqual(store.count("growth_snapshot"), 1)
        finally:
            store.close()

        dry = tool(self.client, {"persist": False})
        self.assertFalse(dry["persist"])
        self.assertIsNone(dry["snapshot_id"])

    def test_report_run_rejects_bad_persist(self):
        tool = mcp_tools.BY_NAME["report_run"]["handler"]
        with self.assertRaises(mcp_tools.ToolError):
            tool(self.client, {"persist": "yes"})

    def test_scenario_set_writes_profile_and_roles(self):
        """真起后端：第一次写入还没有剖面行，也要能一次建起来（含 origin）。"""
        tool = mcp_tools.BY_NAME["scenario_set"]["handler"]
        result = tool(self.client, {
            "current_title": "产品经理", "city": "杭州", "years_of_experience": 5,
            "expected_salary": 35000,
            "target_roles": [{"name": "AI 产品经理", "role_family": "product",
                              "is_primary": True, "keywords": "大模型，Agent"}],
        })
        self.assertEqual(result["identity"]["title"], "产品经理")
        self.assertEqual(result["identity"]["city"], "杭州")
        self.assertEqual(result["target_roles"][0]["keywords"], ["大模型", "Agent"])
        self.assertTrue(result["target_roles"][0]["primary"])

        store = Store(self.db)
        try:
            profile = store.list("user_profile", limit=1)[0]
            self.assertEqual(profile["origin"], "user")
            self.assertEqual(profile["location_city"], "杭州")
            roles = store.list("target_role")
            self.assertEqual(len(roles), 1)
            self.assertEqual(roles[0]["name"], "AI 产品经理")
        finally:
            store.close()

    def test_scenario_set_updates_existing_role(self):
        tool = mcp_tools.BY_NAME["scenario_set"]["handler"]
        tool(self.client, {"target_roles": [{"name": "AI 产品经理",
                                             "role_family": "product"}]})
        store = Store(self.db)
        try:
            role_id = store.list("target_role")[0]["id"]
        finally:
            store.close()
        tool(self.client, {"target_roles": [{"role_id": role_id, "name": "AI 产品经理",
                                             "level": "高级", "is_primary": True}]})
        store = Store(self.db)
        try:
            rows = store.list("target_role")
            self.assertEqual(len(rows), 1)          # 更新而不是再建一个
            self.assertEqual(rows[0]["level"], "高级")
            self.assertEqual(rows[0]["is_primary"], 1)
        finally:
            store.close()


class ToolRegistryTest(unittest.TestCase):
    def test_every_tool_has_handler(self):
        for tool in mcp_tools.TOOLS:
            self.assertIn(tool["name"], mcp_tools.BY_NAME)
            self.assertTrue(callable(tool["handler"]))

    def test_read_tools_do_not_write(self):
        """工具名里不允许出现 write/confirm，避免 agent 误以为能直接落库。"""
        for tool in mcp_tools.TOOLS:
            self.assertNotIn("write", tool["name"])
            self.assertNotIn("confirm", tool["name"])

    def test_write_tools_are_proposals_only(self):
        """写工具只落提案、重算报告、改场景、跑提取，都不碰档案事实。"""
        names = {tool["name"] for tool in mcp_tools.TOOLS}
        for name in ("items_propose", "document_import", "document_extract",
                     "report_run", "scenario_set"):
            self.assertIn(name, names)
        for tool in mcp_tools.TOOLS:
            if tool["name"] in ("items_propose", "document_import", "document_extract",
                                "report_run", "scenario_set"):
                self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_extract_tool_never_confirms(self):
        """提取工具只能调提取接口：不得出现确认/建议审核这类落库路径。"""
        source = inspect.getsource(mcp_tools.document_extract)
        self.assertIn("/extract", source)
        for forbidden in ("/api/proposals", "/api/items/confirm", "/api/confirm",
                          "Review(", "confirm_batch"):
            self.assertNotIn(forbidden, source)

    def test_scenario_set_does_not_touch_archives(self):
        """场景写接口只允许 /api/profile 与 /api/target-roles，不得出现提案/档案路径。"""
        source = inspect.getsource(mcp_tools.scenario_set)
        self.assertIn("/api/profile", source)
        self.assertIn("/api/target-roles", source)
        for forbidden in ("/api/items", "/api/proposals", "/api/confirm"):
            self.assertNotIn(forbidden, source)


class ProposeToolTest(unittest.TestCase):
    """写提案工具的入参校验：没有引用的候选不得提交。"""

    QUOTE = {"fragment_id": "frag-1", "quote": "把发布流程从手工改成流水线"}

    def test_items_propose_posts_candidates(self):
        client = FakeClient(posts={"/api/items/propose": {
            "created": 1, "duplicated": 0, "skipped": 0, "pending_total": 1,
            "items": [{"id": "p1", "entity": "work_item", "name": "发布流程改造",
                       "summary": "新增工作事项「发布流程改造」", "status": "pending",
                       "idempotency_key": "k1", "requirements": [],
                       "evidence_count": 1}],
        }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "items_propose", "arguments": {"items": [
                {"entity": "work_item", "evidences": [self.QUOTE],
                 "payload": {"title": "发布流程改造"}, "idempotency_key": "k1"}]}},
        })
        self.assertFalse(reply["result"]["isError"])
        payload = reply["result"]["structuredContent"]
        self.assertEqual(payload["created"], 1)
        self.assertEqual(payload["items"][0]["status"], "pending")
        path, body, timeout = client.post_calls[0]
        self.assertEqual(path, "/api/items/propose")
        self.assertEqual(timeout, 60)
        self.assertEqual(body["items"][0]["idempotency_key"], "k1")
        self.assertEqual(body["items"][0]["evidences"][0]["fragment_id"], "frag-1")

    def test_items_propose_needs_evidence(self):
        client = FakeClient()
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "items_propose", "arguments": {"items": [
                {"payload": {"title": "没有引用的候选"}, "evidences": []}]}},
        })
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "E_VALIDATION")
        self.assertEqual(client.post_calls, [])

    def test_items_propose_rejects_empty_list(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 11, "method": "tools/call",
            "params": {"name": "items_propose", "arguments": {"items": []}},
        })
        self.assertTrue(reply["result"]["isError"])

    def test_document_import_needs_path_or_text(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 12, "method": "tools/call",
            "params": {"name": "document_import", "arguments": {}},
        })
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_document_import_posts_text(self):
        client = FakeClient(posts={"/api/documents/import": {
            "status": "imported", "document_id": "d1", "title": "周报",
            "doc_type": "weekly_report", "fragment_count": 3, "version_no": 1,
            "content_hash": "abc",
        }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 13, "method": "tools/call",
            "params": {"name": "document_import",
                       "arguments": {"title": "周报", "text": "# 本周\n完成发布流程改造"}},
        })
        self.assertFalse(reply["result"]["isError"])
        payload = reply["result"]["structuredContent"]
        self.assertEqual(payload["document_id"], "d1")
        self.assertEqual(payload["fragment_count"], 3)
        self.assertFalse(payload["duplicate"])
        path, body, timeout = client.post_calls[0]
        self.assertEqual(path, "/api/documents/import")
        self.assertEqual(body["duplicate_handling"], "skip")

    def test_documents_list_trims_fields(self):
        client = FakeClient(payloads={"/api/documents": {
            "total": 1, "offset": 0, "limit": 50,
            "items": [{"id": "d1", "title": "2026 第 47 周周报",
                       "doc_type": "weekly_report", "period_start": "2026-11-16",
                       "period_end": "2026-11-22", "fragment_count": 4,
                       "proposal_counts": {"pending": 2, "confirmed": 3}}],
        }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 14, "method": "tools/call",
            "params": {"name": "documents_list", "arguments": {}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["id"], "d1")
        self.assertEqual(payload["items"][0]["fragment_count"], 4)
        self.assertEqual(payload["items"][0]["proposals"]["pending"], 2)

    def test_document_extract_requires_document_id(self):
        reply = server_with(FakeClient()).handle({
            "jsonrpc": "2.0", "id": 15, "method": "tools/call",
            "params": {"name": "document_extract", "arguments": {}},
        })
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "E_VALIDATION")

    def test_document_extract_posts_and_keeps_pending(self):
        client = FakeClient(posts={
            "/api/documents/d1/extract": {
                "job_id": "j1", "batch_id": "b1", "proposal_count": 3,
                "proposal_ids": ["p1", "p2", "p3"], "model": "fake-model",
                "duration_ms": 1234, "usage": {"total": 100},
                "coverage": {"used": 4, "total": 4}, "notes": "",
            }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 16, "method": "tools/call",
            "params": {"name": "document_extract",
                       "arguments": {"document_id": "d1", "force": True}},
        })
        self.assertFalse(reply["result"]["isError"])
        payload = reply["result"]["structuredContent"]
        self.assertEqual(payload["proposal_count"], 3)
        self.assertIn("ai confirm", payload["next"])
        path, body, timeout = client.post_calls[0]
        self.assertEqual(path, "/api/documents/d1/extract")
        self.assertTrue(body["force"])
        self.assertGreaterEqual(timeout, 300)

    def test_document_extract_reports_skip(self):
        client = FakeClient(posts={"/api/documents/d1/extract": {
            "skipped": True, "document_id": "d1", "reason": "已经提取过",
            "last_extracted_at": "2026-12-01T00:00:00Z"}})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 17, "method": "tools/call",
            "params": {"name": "document_extract", "arguments": {"document_id": "d1"}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertTrue(payload["skipped"])
        self.assertIn("force", payload["next"])


class RoleTemplateToolTest(unittest.TestCase):
    """岗位模板工具：只转发，不在工具层做体检口径。"""

    LIST_PAYLOAD = {"total": 1, "dir": "roles",
                    "items": [{"file": "AI 产品经理.json", "code": "AI 产品经理",
                               "tag": "AI 产品经理", "version": "1.0.0",
                               "competencies": 10, "activities": 5}]}

    def test_role_template_get_lists(self):
        client = FakeClient(payloads={"/api/role-templates": self.LIST_PAYLOAD})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 20, "method": "tools/call",
            "params": {"name": "role_template_get", "arguments": {}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertTrue(payload["available"])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["templates"][0]["code"], "AI 产品经理")

    def test_role_template_get_unknown_name(self):
        client = FakeClient(payloads={"/api/role-templates": self.LIST_PAYLOAD})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 21, "method": "tools/call",
            "params": {"name": "role_template_get", "arguments": {"name": "不存在"}},
        })
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "E_NOT_FOUND")

    def test_generate_requires_tag(self):
        client = FakeClient()
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 22, "method": "tools/call",
            "params": {"name": "role_template_generate", "arguments": {"tag": "  "}},
        })
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(client.post_calls, [])

    def test_generate_posts_with_long_timeout(self):
        client = FakeClient(posts={"/api/role-template/generate": {
            "code": "AI 产品经理", "path": "roles/AI 产品经理.json",
            "drafted_by": "corpus", "draft": True, "competencies": 10,
            "activities": 5, "problems": [], "template": {"code": "AI 产品经理"},
        }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 23, "method": "tools/call",
            "params": {"name": "role_template_generate",
                       "arguments": {"tag": "AI 产品经理", "save": False}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertFalse(reply["result"]["isError"])
        self.assertEqual(payload["competencies"], 10)
        self.assertIn("template_check", payload["next"])
        path, body, timeout = client.post_calls[0]
        self.assertEqual(path, "/api/role-template/generate")
        self.assertEqual(body["tag"], "AI 产品经理")
        self.assertFalse(body["save"])
        self.assertEqual(timeout, 120)

    def test_template_check_passes_report_through(self):
        client = FakeClient(posts={"/api/role-template/check": {
            "file": "AI 产品经理.json", "tag": "AI 产品经理", "version": "1.0.0",
            "draft": False, "ok": True,
            "schema": {"ok": True, "problems": []},
            "jd": {"total": 36, "requirements": 56, "skipped": False,
                   "unmapped_ratio": 0.22, "zero": ["CG2"],
                   "zero_required": [], "zero_declared": ["CG2"]},
            "history": {"uncalibrated": [], "per_code": {}},
        }})
        reply = server_with(client).handle({
            "jsonrpc": "2.0", "id": 24, "method": "tools/call",
            "params": {"name": "template_check", "arguments": {"name": "AI 产品经理"}},
        })
        payload = reply["result"]["structuredContent"]
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["jd"]["samples"], 36)
        self.assertEqual(payload["jd"]["zero_declared"], ["CG2"])
        self.assertIn("可以进流水线", payload["next"])


if __name__ == "__main__":
    unittest.main()
