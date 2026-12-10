# -*- coding: utf-8 -*-
"""知识库配置 + 岗位采集：配置读写、路径探测、任务状态、定时设置。

全部在临时 home / 临时目录里跑，不碰真实知识库与网络。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

from app import collector, config, kb_source


class TempHomeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.home = os.path.join(self._tmp.name, "home")
        os.makedirs(self.home, exist_ok=True)
        patcher = mock.patch.dict(os.environ, {
            "GROWTH_HOME": self.home,
            "GROWTH_CONFIG": os.path.join(self.home, "config.json"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)


class KnowledgeConfigTest(TempHomeCase):
    def test_defaults_have_knowledge_section(self):
        data = config.load()
        self.assertIn("knowledge", data)
        self.assertEqual(data["knowledge"]["docs_dir"], "")

    def test_docs_dir_roundtrip(self):
        config.save({"knowledge": {"docs_dir": "/some/kb", "only_reports": True}})
        data = config.load()["knowledge"]
        self.assertEqual(data["docs_dir"], "/some/kb")
        self.assertTrue(data["only_reports"])

    def test_docs_dir_from_config_beats_env(self):
        target = os.path.join(self._tmp.name, "kb")
        os.makedirs(target, exist_ok=True)
        config.save({"knowledge": {"docs_dir": target}})
        with mock.patch.dict(os.environ, {"GROWTH_KB_DIR": "/elsewhere"}):
            self.assertEqual(kb_source.default_docs_dir(), os.path.abspath(target))

    def test_env_used_when_config_silent(self):
        target = os.path.join(self._tmp.name, "kb-env")
        os.makedirs(target, exist_ok=True)
        with mock.patch.dict(os.environ, {"GROWTH_KB_DIR": target}):
            self.assertEqual(kb_source.default_docs_dir(), os.path.abspath(target))

    def test_broken_knowledge_section_is_ignored(self):
        config.save({"knowledge": {"docs_dir": "/ok"}})
        path = os.path.join(self.home, "config.json")
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        raw["knowledge"] = "not-a-dict"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(raw, handle)
        # 脏数据当作没写，回落默认，不抛异常
        self.assertEqual(config.load()["knowledge"]["docs_dir"], "")


class ProbeTest(TempHomeCase):
    def _write_doc(self, root, name, title, text):
        with open(os.path.join(root, name), "w", encoding="utf-8") as handle:
            json.dump({"title": title, "pageContent": text}, handle, ensure_ascii=False)

    def test_missing_dir_reports_reason(self):
        state = kb_source.probe(os.path.join(self._tmp.name, "nope"))
        self.assertFalse(state["exists"])
        self.assertIn("不存在", state["error"])

    def test_counts_reports_and_others(self):
        root = os.path.join(self._tmp.name, "kb")
        os.makedirs(root)
        self._write_doc(root, "a.json", "工作周报（5月10）", "周报正文" * 20)
        self._write_doc(root, "b.json", "工作月报（6月）", "月报正文" * 20)
        self._write_doc(root, "c.json", "某个需求文档", "需求正文" * 20)
        state = kb_source.probe(root)
        self.assertTrue(state["readable"])
        self.assertEqual(state["total"], 3)
        self.assertEqual(state["reports"], 2)
        self.assertEqual(state["others"], 1)

    def test_empty_dir_is_readable(self):
        root = os.path.join(self._tmp.name, "empty")
        os.makedirs(root)
        state = kb_source.probe(root)
        self.assertTrue(state["readable"])
        self.assertEqual(state["total"], 0)


class CollectorTest(TempHomeCase):
    def test_available_reports_platforms(self):
        state = collector.available()
        self.assertIn("platforms", state)
        ids = {item["id"] for item in state["platforms"]}
        self.assertEqual(ids, {"zhaopin", "51job", "boss", "liepin"})

    def test_browser_platforms_never_usable_in_service(self):
        state = collector.available()
        for item in state["platforms"]:
            if item["needs_browser"]:
                self.assertFalse(item["usable"], item["id"])

    def test_unknown_platform_rejected(self):
        with self.assertRaises(collector.CollectorError):
            collector.run(platform="nobody", roles=["AI产品经理"])

    def test_browser_platform_rejected(self):
        with self.assertRaises(collector.CollectorError) as ctx:
            collector.run(platform="51job", roles=["AI产品经理"])
        self.assertIn("浏览器", str(ctx.exception))

    def test_empty_roles_rejected(self):
        with self.assertRaises(collector.CollectorError):
            collector.run(platform="zhaopin", roles=[])

    def test_pages_out_of_range_rejected(self):
        with self.assertRaises(collector.CollectorError):
            collector.run(platform="zhaopin", roles=["AI产品经理"], pages=99)

    def test_schedule_defaults_off(self):
        state = collector.schedule_state()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["weekday"], 0)
        self.assertEqual(state["hour"], 9)

    def test_schedule_roundtrip(self):
        collector.save_schedule({"enabled": True, "weekday": 4, "hour": 10})
        state = collector.schedule_state()
        self.assertTrue(state["enabled"])
        self.assertEqual(state["weekday"], 4)
        self.assertEqual(state["hour"], 10)
        self.assertEqual(state["weekday_label"], "周五")

    def test_schedule_rejects_bad_values(self):
        for bad in ({"weekday": 9}, {"hour": 25}, {"weekday": "x"}):
            with self.assertRaises(ValueError):
                collector.save_schedule(bad)

    def test_due_respects_disabled(self):
        import datetime as dt

        schedule = {"enabled": False, "weekday": 0, "hour": 9}
        self.assertFalse(collector._due(schedule, dt.datetime(2026, 12, 7, 10)))

    def test_due_only_on_configured_weekday_and_hour(self):
        import datetime as dt

        schedule = {"enabled": True, "weekday": 0, "hour": 9}  # 周一 9 点
        self.assertTrue(collector._due(schedule, dt.datetime(2026, 12, 7, 9)))   # 周一 9 点
        self.assertFalse(collector._due(schedule, dt.datetime(2026, 12, 7, 8)))  # 还没到点
        self.assertFalse(collector._due(schedule, dt.datetime(2026, 12, 8, 9)))  # 周二

    def test_adapter_loading_is_lazy(self):
        """服务器镜像只装智联：拿不到 puppeteer 时不该在启动阶段就炸。"""
        entry = os.path.join(collector.collector_dir(), "run.js")
        with open(entry, encoding="utf-8") as handle:
            source = handle.read()
        # 适配器必须包在工厂函数里（顶层直接 require 会在启动时就炸）
        self.assertIn("const ADAPTERS = {", source)
        self.assertIn("function loadAdapter(", source)
        for name in ("51job", "boss", "liepin"):
            key = '"%s"' % name if name == "51job" else name
            self.assertIn('%s: () => require("./adapters/%s")' % (key, name), source)

    def test_latest_is_none_before_any_run(self):
        # 内存任务表在进程内共享；这里只断言类型，不依赖执行顺序
        self.assertTrue(collector.latest() is None or isinstance(collector.latest(), dict))


if __name__ == "__main__":
    unittest.main()
