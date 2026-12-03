"""分析师模式（两阶段）与快照落库的测试：用假模型，不联网。"""
import json
import os
import shutil
import tempfile
import unittest

from app.analysis_ai import _normalize
from app.analysis_template import _normalize as normalize_template
from app.store import Store


class FakeLLM:
    """只返回 chat()，让 analysis_ai.run 可以完全离线跑。"""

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


def analysis_reply():
    return json.dumps({
        "headline": "测试标题",
        "where": "测试位置",
        "scores": [
            {"code": "PU3", "name": "数据分析", "my_score": 3.2, "market_demand": 60},
            {"code": "CG1", "name": "领域知识", "my_score": 2.1, "market_demand": 80},
        ],
        "gaps": [
            {"code": "CG1", "name": "领域知识", "my_level": 2.1,
             "analysis": "领域偏浅", "evidence": "岗位样本"},
        ],
        "strengths": [
            {"code": "PU3", "name": "数据分析", "my_level": 3.2,
             "analysis": "能独立完成", "evidence": "事项 A"},
        ],
        "trajectory": "从前端转产品",
        "next_steps": [
            {"title": "补行业知识", "why": "市场需求高", "action": "读 3 份行业报告", "priority": 1},
        ],
        "insights": "投入与需求错位",
    }, ensure_ascii=False)


class NormalizeTest(unittest.TestCase):
    def test_template_normalize_keeps_known_dimensions(self):
        tmp = tempfile.mkdtemp(prefix="growth-ai-")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        db = os.path.join(tmp, "g.db")
        Store.init(db)
        store = Store(db)
        self.addCleanup(store.close)
        cat = store.insert("capability_category", {"name": "产品", "origin": "user"})
        for code, name in (("PU3", "数据分析"), ("CG1", "领域知识")):
            store.insert("capability", {
                "code": code, "name": name, "category_id": cat,
                "definition": "测试用能力", "origin": "user",
            })
        store.commit()

        raw = {
            "tag": "AI 产品经理",
            "dimensions": ["PU3", "CG1", "UNKNOWN"],
            "weights": {"PU3": 0.6, "CG1": 0.4},
            "lens": "看证据密度",
        }
        out = normalize_template(raw, "AI 产品经理", store)
        self.assertNotIn("UNKNOWN", out["dimensions"])
        self.assertAlmostEqual(sum(out["weights"].values()), 1.0)

    def test_template_normalize_accepts_object_dimensions(self):
        """模型实际会返回 [{code, weight, look_for}] + five_blocks，不能因此回退。"""
        tmp = tempfile.mkdtemp(prefix="growth-ai-")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        db = os.path.join(tmp, "g.db")
        Store.init(db)
        store = Store(db)
        self.addCleanup(store.close)
        cat = store.insert("capability_category", {"name": "产品", "origin": "user"})
        for code, name in (("PU3", "数据分析"), ("CG1", "领域知识")):
            store.insert("capability", {
                "code": code, "name": name, "category_id": cat,
                "definition": "测试用能力", "origin": "user",
            })
        store.commit()
        raw = {
            "tag": "AI 产品经理",
            "dimensions": [
                {"code": "PU3", "weight": 0.3, "look_for": "看指标闭环"},
                {"code": "CG1", "weight": 0.7, "look_for": "看行业纵深"},
            ],
            "lens": "在业务约束下把 AI 做成产品",
            "five_blocks": {"我在哪": "看场景定义", "差在哪": "看指标缺口"},
        }
        out = normalize_template(raw, "AI 产品经理", store)
        self.assertEqual(out["source"], "model")
        self.assertEqual(out["dimensions"], ["PU3", "CG1"])
        self.assertAlmostEqual(out["weights"]["CG1"], 0.7)
        self.assertEqual(out["watch"]["PU3"], "看指标闭环")
        self.assertEqual(out["questions"]["where"], "看场景定义")

    def test_normalize_sorts_scores_by_demand(self):
        out = _normalize(json.loads(analysis_reply()), template={"tag": "AI 产品经理"})
        self.assertEqual(out["mode"], "ai")
        self.assertEqual(len(out["scores"]), 2)
        # 分数按市场需求降序排列，便于画图
        self.assertEqual(out["scores"][0]["code"], "CG1")
        # 提示词改 0-5 刻度，兼容旧 0-100：80 → 4.0
        self.assertEqual(out["scores"][0]["market_demand"], 4.0)
        self.assertEqual(out["gaps"][0]["code"], "CG1")
        self.assertEqual(out["next_steps"][0]["priority"], 1)
        self.assertEqual(out["template"]["tag"], "AI 产品经理")
        self.assertEqual(len(out["strengths"]), 1)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-ai-run-")
        self.db = os.path.join(self.tmp, "g.db")
        Store.init(self.db)
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_run_with_fake_llm_persists_snapshot(self):
        from app import analysis_ai

        out = analysis_ai.run(self.store, llm=FakeLLM(analysis_reply()), persist=True)
        self.assertEqual(out["mode"], "ai")
        self.assertEqual(out["headline"], "测试标题")
        self.assertIn("generated_at", out)
        snapshots = self.store.list("growth_snapshot")
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(json.loads(snapshots[0]["metrics"])["headline"], "测试标题")

    def test_run_falls_back_on_bad_json(self):
        from app import analysis_ai

        out = analysis_ai.run(self.store, llm=FakeLLM("not json"), persist=False)
        # 输出结构仍完整，便于上层渲染，不抛异常
        self.assertEqual(out["mode"], "ai")
        self.assertIn("scores", out)


if __name__ == "__main__":
    unittest.main()
