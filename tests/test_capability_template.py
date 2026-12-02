"""WP5：能力标注用岗位模板的锚点，分析口径从模板读。

测三件事：
1. 模板缺锚点时 `_role_template_text` 仍然给出可读口径，不会炸；
2. 级别词换算成 1–5 的强度（模型只给 `level` 也能落库）；
3. 分析只算模板声明的市场维度，零证据的维度不参与匹配度；重跑幂等。
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from app import capability as capability_module
from app import role_template as rt
from app.extract import Extraction
from app.llm import LLMClient, resolve_config
from app.store import Store


class FakeTransport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append(payload)
        content = json.dumps(self.replies.pop(0), ensure_ascii=False)
        return {
            "model": "fake-model-1",
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }


def fake_llm(*replies):
    """按顺序吐 replies 的假客户端；用尽后重复最后一条。"""
    transport = FakeTransport(replies)
    config = resolve_config(model="fake-model", api_key="test-key",
                            base_url="http://fake.local/v1", provider="fake")
    return LLMClient(config=config, transport=transport)


def reply_json(rows):
    return {"evidence": rows}


MINIMAL_LEVELS = [
    {"level": 1, "anchor": "在他人安排下参与", "counter_example": "只是旁观"},
    {"level": 2, "anchor": "独立完成常规部分", "counter_example": "需要人盯"},
    {"level": 3, "anchor": "独立负责复杂场景", "counter_example": "只做边缘部分"},
    {"level": 4, "anchor": "定下标准或带人", "counter_example": "沿用别人的标准"},
    {"level": 5, "anchor": "定义方向且被外部采用", "counter_example": "只在本组内有效"},
]


def make_template(tag="AI 产品经理", codes=None):
    codes = codes or ["PU1", "PU2", "DQ1"]
    return {
        "schema": 1,
        "code": rt.code_for(tag),
        "tag": tag,
        "version": "1.0.0",
        "identity": {"responsible_for": ["需求判断", "方案取舍"],
                     "not_responsible_for": ["写代码", "运维值班"]},
        "activities": [{"id": "A1", "name": "场景识别", "outputs": ["场景清单", "验收口径"],
                        "counter_examples": ["只做功能清单"]}],
        "competencies": [
            {"code": code, "name": code, "group": "PU", "definition": "%s 定义" % code,
             "levels": MINIMAL_LEVELS, "evidence_rule": "要有本人动作与结果"}
            for code in codes
        ],
        "scoring": {"aggregate": "weighted_mean", "min_evidence": 2,
                    "unknown_policy": "uncalibrated",
                    "weights": {code: round(1.0 / len(codes), 4) for code in codes}},
        "analysis": {"market_dimensions": codes[:2],
                     "weights": {code: round(1.0 / len(codes[:2]), 4) for code in codes[:2]}},
    }


class TemplateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-wp5-")
        self.roles = os.path.join(self.tmp, "roles")
        os.makedirs(self.roles, exist_ok=True)
        # 让模板目录指向临时目录：不写仓库里的 roles/
        self._role_dir = mock.patch.object(rt, "ROLE_DIR", self.roles)
        self._role_dir.start()
        self.db = os.path.join(self.tmp, "test.db")
        Store.init(self.db)
        self.store = Store(self.db)
        Extraction(self.store).seed_config()
        capability_module.seed(self.store)
        self.store.commit()

    def tearDown(self):
        self._role_dir.stop()
        self.store.close()

    def add_item(self, title, content, occurred_at="2024-03-18"):
        rid = self.store.insert("work_item", {
            "title": title, "content": content,
            "item_type": "solution_design", "is_routine": 0,
            "occurred_at": occurred_at, "date_precision": "day",
            "is_follow_up_needed": 0, "origin": "user",
            "review_status": "confirmed", "is_fact": 1,
        })
        self.store.commit()
        return rid

    def save_template(self, template, directory=None):
        directory = directory or self.roles
        return rt.save(template, directory=directory)


class LevelScaleTest(TemplateCase):
    def test_words_map_to_strength(self):
        self.assertEqual(capability_module.strength_of_level("参与"), 1)
        self.assertEqual(capability_module.strength_of_level("独立复杂"), 3)
        self.assertEqual(capability_module.strength_of_level("定义方向"), 5)

    def test_legacy_words_still_parse(self):
        self.assertEqual(capability_module.strength_of_level("独立负责复杂"), 3)
        self.assertEqual(capability_module.strength_of_level("定标准/带人"), 4)
        self.assertEqual(capability_module.strength_of_level(4), 4)
        self.assertEqual(capability_module.strength_of_level("4"), 4)

    def test_unknown_level_is_none(self):
        self.assertIsNone(capability_module.strength_of_level("随便写的"))
        self.assertIsNone(capability_module.strength_of_level(9))
        self.assertIsNone(capability_module.strength_of_level(None))

    def test_template_level_names_take_precedence(self):
        names = ("L1", "L2", "L3", "L4", "L5")
        self.assertEqual(capability_module.strength_of_level("L3", names), 3)


class PromptTest(TemplateCase):
    def test_v3_prompt_is_seeded(self):
        rows = self.store.list("prompt_template",
                               {"job_type": "capability_evidence"}, limit=10,
                               order_by="version DESC")
        self.assertTrue(rows)
        self.assertEqual(rows[0]["version"], 3)
        self.assertIn("{role_template}", rows[0]["user_prompt_template"])
        self.assertIn("{level_scale}", rows[0]["user_prompt_template"])

    def test_missing_template_falls_back(self):
        mapper = capability_module.CapabilityMapper(self.store)
        template = mapper.role_template()
        # 本机 roles/ 里有 AI 产品经理，但库里档案的岗位与它无关 → 允许 None
        if template is not None:
            self.assertIn("competencies", template)
        text = mapper._role_template_text(template)
        self.assertIsInstance(text, str)
        self.assertTrue(text)

    def test_template_without_anchors_still_renders(self):
        broken = make_template()
        for item in broken["competencies"]:
            item["levels"] = []
        mapper = capability_module.CapabilityMapper(self.store)
        text = mapper._role_template_text(broken)
        self.assertIn("AI 产品经理", text)
        self.assertIsInstance(text, str)

    def test_named_template_is_used(self):
        self.save_template(make_template("测试岗位"))
        mapper = capability_module.CapabilityMapper(self.store, template_name="测试岗位")
        template = mapper.role_template()
        self.assertIsNotNone(template)
        self.assertEqual(template["tag"], "测试岗位")
        self.assertIn("场景清单", mapper._role_template_text(template))


class MapWithTemplateTest(TemplateCase):
    def test_level_only_output_is_accepted(self):
        self.save_template(make_template("测试岗位"))
        item_id = self.add_item("把下单流程重做", "我重新梳理了下单流程，把 5 步压到 3 步。")
        reply = reply_json([{
            "item_id": item_id, "capability": "PU2", "level": "独立复杂",
            "evidence_type": "performance", "statement": "重做下单流程，5 步压到 3 步",
            "quote": "把 5 步压到 3 步",
        }])
        mapper = capability_module.CapabilityMapper(
            self.store, fake_llm(reply), template_name="测试岗位")
        result = mapper.run()
        self.assertEqual(result["proposals"], 1)
        row = self.store.list("change_proposal", {"status": "pending"}, limit=10)[0]
        payload = json.loads(row["proposed_payload"])
        self.assertEqual(payload["strength"], 3)
        self.assertEqual(row["change_type"], "create")

    def test_capability_outside_template_is_skipped(self):
        self.save_template(make_template("测试岗位", codes=["PU1"]))
        item_id = self.add_item("把下单流程重做", "我重新梳理了下单流程。")
        reply = reply_json([{
            "item_id": item_id, "capability": "DQ1", "strength": 3,
            "evidence_type": "performance", "statement": "重做流程",
            "quote": "我重新梳理了下单流程",
        }])
        mapper = capability_module.CapabilityMapper(
            self.store, fake_llm(reply), template_name="测试岗位")
        result = mapper.run()
        self.assertEqual(result["proposals"], 0)
        self.assertEqual(result["skipped"], 1)

    def test_remap_preview_counts_evidence(self):
        item_id = self.add_item("把下单流程重做", "我重新梳理了下单流程。")
        pu2 = next(row for row in capability_module.capabilities(self.store)
                   if row["code"] == "PU2")
        self.store.insert("capability_evidence", {
            "capability_id": pu2["id"], "evidence_type": "performance",
            "target_type": "work_item", "target_id": item_id,
            "statement": "重做下单流程", "occurred_at": "2024-03-18",
            "strength": 2, "origin": "user", "review_status": "confirmed",
            "is_fact": 1,
        })
        self.store.commit()
        mapper = capability_module.CapabilityMapper(self.store)
        preview = mapper.remap_preview()
        self.assertEqual(preview["items"], 1)
        self.assertEqual(preview["evidence"], 1)

    def test_remap_emits_update_proposal(self):
        self.save_template(make_template("测试岗位"))
        item_id = self.add_item("把下单流程重做", "我重新梳理了下单流程，把 5 步压到 3 步。")
        pu2 = next(row for row in capability_module.capabilities(self.store)
                   if row["code"] == "PU2")
        existing = self.store.insert("capability_evidence", {
            "capability_id": pu2["id"], "evidence_type": "performance",
            "target_type": "work_item", "target_id": item_id,
            "statement": "重做下单流程", "occurred_at": "2024-03-18",
            "strength": 2, "origin": "user", "review_status": "confirmed",
            "is_fact": 1,
        })
        self.store.commit()
        reply = reply_json([{
            "item_id": item_id, "capability": "PU2", "strength": 4,
            "evidence_type": "performance", "statement": "重做下单流程并定下验收口径",
            "quote": "把 5 步压到 3 步",
        }])
        mapper = capability_module.CapabilityMapper(
            self.store, fake_llm(reply), template_name="测试岗位")
        result = mapper.run(remap=True)
        self.assertEqual(result["proposals"], 1)
        row = self.store.list("change_proposal", {"status": "pending"}, limit=10)[0]
        self.assertEqual(row["change_type"], "update")
        self.assertEqual(row["target_entity_id"], existing)
        self.assertEqual(json.loads(row["proposed_payload"])["strength"], 4)


class AnalysisScopeTest(TemplateCase):
    def test_role_scope_reads_market_dimensions(self):
        from app import analysis

        self.save_template(make_template("测试岗位"))
        self.store.insert("target_role", {"name": "测试岗位", "role_family": "product",
                                          "is_primary": 1, "origin": "user"})
        self.store.commit()
        scope = analysis._role_scope(self.store)
        self.assertEqual(scope["tag"], "测试岗位")
        self.assertEqual(scope["dimensions"], ["PU1", "PU2"])

    def test_match_tolerates_city_suffix(self):
        self.save_template(make_template("测试岗位"))
        self.assertIsNotNone(rt.match("测试岗位（杭州）"))
        self.assertIsNone(rt.match("完全不存在的岗位"))
        self.assertIsNone(rt.match(""))

    def test_match_excludes_uncalibrated(self):
        from app import analysis

        item_id = self.add_item("把下单流程重做", "我重新梳理了下单流程。")
        pu2 = next(row for row in capability_module.capabilities(self.store)
                   if row["code"] == "PU2")
        self.store.insert("capability_evidence", {
            "capability_id": pu2["id"], "evidence_type": "performance",
            "target_type": "work_item", "target_id": item_id,
            "statement": "重做下单流程", "occurred_at": "2024-03-18",
            "strength": 3, "origin": "user", "review_status": "confirmed",
            "is_fact": 1,
        })
        self.store.commit()
        market = {"fit": [
            {"code": "PU1", "name": "用户洞察", "high_share": 50.0, "evidence": 0},
            {"code": "PU2", "name": "产品设计", "high_share": 50.0, "evidence": 1},
        ]}
        original = analysis.market.analyze
        analysis.market.analyze = lambda *a, **kw: dict(market)
        try:
            scope = {"tag": "测试岗位", "dimensions": ["PU1", "PU2"], "weights": {}}
            _, match, detail = analysis._match(self.store, {}, {}, scope)
        finally:
            analysis.market.analyze = original
        # PU1 零证据被排除：只剩 PU2，20 条封顶下 1 条证据 = 5%
        self.assertEqual(match, 5)
        self.assertEqual(detail["excluded"], ["PU1"])

    def test_no_template_keeps_legacy_behavior(self):
        from app import analysis

        self.assertIsNone(analysis._role_scope(self.store))

    def test_run_reports_template_in_scope(self):
        from app import analysis

        self.save_template(make_template("测试岗位"))
        self.store.insert("target_role", {"name": "测试岗位", "role_family": "product",
                                          "is_primary": 1, "origin": "user"})
        self.store.commit()
        payload = analysis.run(self.store)
        self.assertEqual(payload["scope"]["template"]["tag"], "测试岗位")
        self.assertIn("match_detail", payload["position"])


if __name__ == "__main__":
    unittest.main()
