# -*- coding: utf-8 -*-
"""岗位模板子系统的离线自检（WP4）。

不联网：用临时库灌几条岗位样本与能力证据，验证
  * schema 体检能抓住「少一级 / 缺反例 / 边界重叠」这些真实错误；
  * JD 覆盖按「要求句」算，且能区分「已声明不由市场驱动」与「真的漏了」；
  * 历史覆盖把 0 证据的能力标成 uncalibrated；
  * 生成的后备路径（不调模型）产出合规模板，且不合法时不落盘；
  * diff 能看出锚点与权重变化。

运行：python -m unittest tests.test_role_template -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import role_template as rt
from app.capability import seed
from app.extract import Extraction
from app.store import Store


def make_template(**overrides):
    """一份最小合规模板；overrides 用于逐项破坏它。"""
    template = {
        "schema": rt.SCHEMA_VERSION,
        "code": "ai-pm",
        "tag": "AI 产品经理",
        "version": "0.1.0",
        "identity": {
            "responsible_for": ["场景识别", "方案设计"],
            "not_responsible_for": ["模型训练"],
        },
        "activities": [{
            "id": "A1", "name": "调研与验证",
            "outputs": ["洞察摘要"], "counter_examples": ["只在会上提过"],
        }],
        "competencies": [{
            "code": "PU1", "name": "用户洞察", "group": "PU",
            "definition": "定义", "evidence_rule": "逐字引用原文",
            "levels": [{"level": index + 1, "anchor": "锚点 %d" % (index + 1),
                        "counter_example": "反例 %d" % (index + 1)} for index in range(5)],
        }],
        "scoring": {"aggregate": "weighted_mean", "min_evidence": 2,
                    "unknown_policy": "uncalibrated", "weights": {"PU1": 1.0}},
        "analysis": {"market_dimensions": ["PU1"], "weights": {"PU1": 1.0}},
    }
    template.update(overrides)
    return template


class ValidateCase(unittest.TestCase):
    def test_minimal_template_is_valid(self):
        self.assertEqual(rt.validate(make_template()), [])

    def test_missing_level_is_reported(self):
        template = make_template()
        template["competencies"][0]["levels"].pop(2)
        problems = rt.validate(template)
        self.assertTrue(any("恰好 5 级" in item for item in problems), problems)
        self.assertTrue(any("1–5 各一条" in item for item in problems), problems)

    def test_missing_counter_example_is_reported(self):
        template = make_template()
        template["competencies"][0]["levels"][1]["counter_example"] = ""
        problems = rt.validate(template)
        self.assertTrue(any("缺少 counter_example" in item for item in problems), problems)

    def test_identity_overlap_is_reported(self):
        template = make_template()
        template["identity"]["not_responsible_for"] = ["场景识别"]
        problems = rt.validate(template)
        self.assertTrue(any("重叠" in item for item in problems), problems)

    def test_activity_without_counter_examples_is_reported(self):
        template = make_template()
        template["activities"][0]["counter_examples"] = []
        problems = rt.validate(template)
        self.assertTrue(any("counter_examples" in item for item in problems), problems)

    def test_bad_scoring_values_are_reported(self):
        template = make_template()
        template["scoring"]["aggregate"] = "average"
        template["scoring"]["unknown_policy"] = "guess"
        template["scoring"]["min_evidence"] = 0
        problems = rt.validate(template)
        self.assertTrue(any("aggregate" in item for item in problems), problems)
        self.assertTrue(any("unknown_policy" in item for item in problems), problems)
        self.assertTrue(any("min_evidence" in item for item in problems), problems)

    def test_duplicate_codes_are_reported(self):
        template = make_template()
        template["competencies"].append(dict(template["competencies"][0]))
        problems = rt.validate(template)
        self.assertTrue(any("code 重复" in item for item in problems), problems)

    def test_wrong_schema_version_is_reported(self):
        problems = rt.validate(make_template(schema=99))
        self.assertTrue(any("schema 应为" in item for item in problems), problems)


class FileCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-role-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_and_load_roundtrip(self):
        path = rt.save(make_template(), self.tmp)
        self.assertTrue(os.path.exists(path))
        loaded = rt.load("ai-pm", self.tmp)
        self.assertEqual(loaded["code"], "ai-pm")
        self.assertEqual(len(loaded["competencies"][0]["levels"]), 5)
        self.assertEqual(len(rt.templates(self.tmp)), 1)

    def test_invalid_template_is_not_written(self):
        broken = make_template(schema=99)
        with self.assertRaises(rt.TemplateError):
            rt.save(broken, self.tmp)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_load_missing_template_raises(self):
        with self.assertRaises(rt.TemplateError):
            rt.load("nope", self.tmp)

    def test_taxonomy_files_are_readable(self):
        for name in ("onet", "sfia", "mehta", "aipm"):
            self.assertTrue(rt.taxonomy(name), "缺少语料 %s" % name)


class CoverageCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-role-db-")
        self.db = os.path.join(self.tmp, "growth.db")
        Store.init(self.db)
        self.store = Store(self.db)
        Extraction(self.store).seed_config()
        seed(self.store)
        self.store.commit()

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_posting(self, title, jd_text, keyword="产品经理"):
        self.store.insert("job_posting", {
            "platform": "51job", "external_id": title + str(len(jd_text)),
            "title": title, "city": "杭州", "jd_text": jd_text, "keyword": keyword,
            "industry": "互联网", "fetched_at": "2024-03-01T00:00:00Z"})
        self.store.commit()

    def test_jd_coverage_counts_requirement_sentences(self):
        self.add_posting("AI 产品经理", "1. 负责用户调研与竞品分析\n2. 输出 PRD 与原型\n3. 推进项目排期")
        template = make_template()
        template["competencies"].append({
            "code": "PU2", "name": "产品设计", "levels": template["competencies"][0]["levels"],
            "evidence_rule": "引用"})
        report = rt.jd_coverage(template, [row for row in self.store.list("job_posting")])
        self.assertEqual(report["total"], 1)
        self.assertGreaterEqual(report["requirements"], 3)
        self.assertGreater(report["per_code"]["PU1"]["postings"], 0)
        self.assertGreater(report["per_code"]["PU2"]["postings"], 0)

    def test_declared_dimension_is_not_required_to_hit(self):
        self.add_posting("AI 产品经理", "负责用户调研")
        template = make_template()
        template["competencies"].append({
            "code": "CG2", "name": "复盘迁移", "levels": template["competencies"][0]["levels"],
            "evidence_rule": "引用"})
        # CG2 未进 market_dimensions，所以零命中不算失败
        name = self._write(template)
        report = rt.check(self.store, name, self.roles_dir)
        self.assertIn("CG2", report["jd"]["zero_declared"])
        self.assertNotIn("CG2", report["jd"]["zero_required"])

    def test_undeclared_zero_hit_fails_check(self):
        self.add_posting("AI 产品经理", "负责用户调研")
        template = make_template()
        template["competencies"].append({
            "code": "DQ2", "name": "质量与验收", "levels": template["competencies"][0]["levels"],
            "evidence_rule": "引用"})
        template["analysis"]["market_dimensions"] = ["PU1", "DQ2"]
        name = self._write(template)
        report = rt.check(self.store, name, self.roles_dir)
        self.assertIn("DQ2", report["jd"]["zero_required"])
        self.assertFalse(report["ok"])

    def test_history_coverage_flags_uncalibrated(self):
        self.add_posting("AI 产品经理", "负责用户调研")
        template = make_template()
        template["competencies"].append({
            "code": "CO2", "name": "沟通表达", "levels": template["competencies"][0]["levels"],
            "evidence_rule": "引用"})
        name = self._write(template)
        report = rt.check(self.store, name, self.roles_dir)
        self.assertIn("CO2", report["history"]["uncalibrated"])
        self.assertFalse(report["ok"])

    def test_draft_from_corpus_is_valid_and_weighted(self):
        self.add_posting("AI 产品经理", "1. 负责用户调研与竞品分析\n2. 输出 PRD 与原型")
        template = rt.draft_from_corpus(self.store, "AI 产品经理")
        self.assertEqual(rt.validate(template), [])
        self.assertTrue(template["draft"])
        weights = template["scoring"]["weights"]
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=2)
        self.assertEqual(len(template["competencies"]), 10)
        self.assertTrue(all(len(item["levels"]) == 5 for item in template["competencies"]))

    def test_generate_without_llm_saves_when_asked(self):
        self.add_posting("AI 产品经理", "负责用户调研")
        result = rt.generate(self.store, "AI 产品经理", llm=None, save_to=self.tmp)
        self.assertEqual(result["drafted_by"], "corpus")
        self.assertTrue(os.path.exists(result["path"]))
        self.assertEqual(rt.validate(rt.load(result["path"])), [])

    def test_generate_rejects_unknown_capability_code(self):
        with self.assertRaises(rt.TemplateError):
            rt.draft_from_corpus(self.store, "AI 产品经理", ["NOPE1"])

    def test_diff_reports_anchor_and_weight_changes(self):
        left = make_template()
        right = make_template()
        right["competencies"][0]["levels"][0]["anchor"] = "改过的锚点"
        right["scoring"]["weights"] = {"PU1": 0.5}
        result = rt.diff(left, right, "a.json", "b.json")
        self.assertFalse(result["identical"])
        self.assertEqual(result["changed"][0]["code"], "PU1")
        self.assertEqual(len(result["changed"][0]["levels"]), 1)
        self.assertEqual(result["weights"][0]["to"], 0.5)

    def test_diff_identical_templates(self):
        result = rt.diff(make_template(), make_template())
        self.assertTrue(result["identical"])

    def _write(self, template):
        directory = os.path.join(self.tmp, "roles")
        self.roles_dir = directory
        rt.save(template, directory)
        return template["code"]
