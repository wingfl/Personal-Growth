# -*- coding: utf-8 -*-
"""AI 洞察层的单元测试：简报整理、结构归一化、快照落库、生成入口。"""
import os
import shutil
import tempfile
import unittest

from app import ai_insight
from app.store import Store


class FakeLLM:
    """只返回 chat()，让 generate 可以完全离线跑。"""

    def __init__(self, text):
        self.text = text
        self.calls = 0
        self.config = type("Config", (), {"model": "fake"})()

    def chat(self, messages, **kwargs):
        self.calls += 1
        return type("Reply", (), {
            "text": self.text,
            "usage": {"total_tokens": 10},
            "model": "fake",
            "duration_ms": 0,
            "finish_reason": "stop",
        })()


SAMPLE_CAPABILITY = '''
{
  "headline": "偏交付的产品经理",
  "portrait": "执行扎实，AI 方向正在积累。",
  "capabilities": [
    {"code": "PU1", "name": "用户研究", "level": 4.1, "market_demand": 3.2,
     "judgement": "能独立主导复杂调研"},
    {"code": "UNKNOWN", "name": "不认识的能力", "level": 5, "market_demand": 5,
     "judgement": "应该被丢弃"},
    {"code": "PU2", "name": "需求分析", "level": 3, "market_demand": 9,
     "judgement": "需求拆解到位"}
  ]
}
'''

SAMPLE_MARKET = '''
{
  "headline": "差距在数据能力",
  "threshold": "岗位普遍要求数据驱动与 AI 落地经验。",
  "position": "目前在中等档位，距离高档还差一截。",
  "gaps": [
    {"code": "DATA", "name": "数据分析", "priority": 1, "analysis": "量化判断不足", "action": "补一套指标看板"},
    {"code": "DATA", "name": "数据分析", "priority": 1, "analysis": "重复项", "action": "重复项"},
    {"code": "AI", "name": "AI 落地", "priority": 2, "analysis": "项目偏少", "action": "再做一个 AI 项目"}
  ],
  "salary_judgement": "薪资处于样本中位。"
}
'''


class NormalizeTest(unittest.TestCase):
    def test_capability_drops_unknown_codes_and_clips_demand(self):
        caps = [{"code": "PU1", "name": "用户研究"}, {"code": "PU2", "name": "需求分析"}]
        out = ai_insight._normalize_capability(
            ai_insight.parse_json_reply(SAMPLE_CAPABILITY), caps)
        self.assertEqual([c["code"] for c in out["capabilities"]], ["PU1", "PU2"])
        pu2 = next(c for c in out["capabilities"] if c["code"] == "PU2")
        self.assertEqual(pu2["market_demand"], 5.0)  # 9 被收敛到 5
        self.assertNotIn("basis", out)
        self.assertEqual(out["headline"], "偏交付的产品经理")

    def test_market_dedups_gaps_and_sorts_by_priority(self):
        out = ai_insight._normalize_market(ai_insight.parse_json_reply(SAMPLE_MARKET))
        self.assertEqual([g["name"] for g in out["gaps"]], ["数据分析", "AI 落地"])
        self.assertEqual([g["priority"] for g in out["gaps"]], [1, 2])
        self.assertNotIn("high_count", out["gaps"][0])  # 不带处理统计
        # 模型没给图表字段时保持空，页面自行回退，不会崩
        self.assertEqual(out["salary_ladder"], [])
        self.assertEqual(out["directions"], [])
        self.assertIsNone(out["position_percent"])

    def test_market_sorts_ladder_and_fixes_swapped_bounds(self):
        out = ai_insight._normalize_market({
            "headline": "x",
            "salary_ladder": [
                {"key": "high", "name": "资深", "from": 28000, "to": 45000, "judgement": "带团队"},
                {"key": "low", "name": "入门", "from": 18000, "to": 14000, "judgement": "独立承接"},
                {"key": "mid", "name": "主力", "from": 500, "to": 28000, "judgement": "数字太小被丢弃"},
            ],
            "directions": [
                {"name": "AI产品", "salary_from": 32000, "salary_to": 18000, "judgement": "主要方向"},
                {"name": "没数", "salary_from": None, "salary_to": 20000, "judgement": "缺数字被丢弃"},
            ],
            "position_percent": 142,
        })
        self.assertEqual([r["key"] for r in out["salary_ladder"]], ["low", "high"])
        entry = out["salary_ladder"][0]
        self.assertEqual((entry["from"], entry["to"]), (14000, 18000))  # 上下限自动纠正
        self.assertEqual(len(out["directions"]), 1)
        dir0 = out["directions"][0]
        self.assertEqual((dir0["salary_from"], dir0["salary_to"]), (18000, 32000))
        self.assertEqual(out["position_percent"], 100)  # 收敛到 0–100


class GenerateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-insight-")
        self.db = os.path.join(self.tmp, "g.db")
        Store.init(self.db)
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_generate_capability_persists_snapshot(self):
        payload = ai_insight.generate(
            self.store, "capability", llm=FakeLLM(SAMPLE_CAPABILITY), persist=True)
        self.assertEqual(payload["status"], "ready")
        self.assertTrue(payload["insight_id"])
        self.assertGreaterEqual(payload["prompt_version"], 2)
        snap = ai_insight.latest(self.store, "capability")
        self.assertEqual(snap["headline"], "偏交付的产品经理")
        self.assertEqual(snap["status"], "ready")
        # 空库里没有任何能力词典行，归一化回退成空骨架是预期行为
        self.assertIsInstance(snap["capabilities"], list)

    def test_generate_market_persists_snapshot(self):
        payload = ai_insight.generate(
            self.store, "market", llm=FakeLLM(SAMPLE_MARKET), persist=True)
        self.assertTrue(payload["insight_id"])
        snap = ai_insight.latest(self.store, "market")
        self.assertEqual(snap["headline"], "差距在数据能力")
        self.assertEqual(len(snap["gaps"]), 2)

    def test_latest_returns_none_when_missing(self):
        self.assertIsNone(ai_insight.latest(self.store, "capability"))


if __name__ == "__main__":
    unittest.main()
