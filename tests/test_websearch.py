"""联网检索与「分析时联网」的离线测试：不真的发请求。"""
import os
import unittest

from app import analysis_ai, analysis_template, websearch


PAGE = """
<ul>
<li class="res-list"><h3><a href="https://example.com/a">AI产品经理任职要求_BOSS直聘招聘页</a></h3>
<p class="res-desc">熟悉大模型能力边界，能定义评测指标与验收口径，负责从需求到上线的效果验证闭环，有 B 端落地经验。</p></li>
<li class="res-list"><h3><a href="https://example.com/b">AI产品经理 数据分析要求</a></h3>
<p class="res-desc">要求熟悉 SQL 与埋点体系，能独立做效果验证与归因，能推动跨团队的数据口径对齐。</p></li>
</ul>
"""


class ParseTest(unittest.TestCase):
    def test_parse_extracts_title_summary_url(self):
        rows = websearch._parse(PAGE, 5)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "AI产品经理任职要求_BOSS直聘招聘页")
        self.assertEqual(rows[0]["url"], "https://example.com/a")
        self.assertIn("评测指标", rows[0]["summary"])

    def test_parse_returns_empty_on_unknown_layout(self):
        self.assertEqual(websearch._parse("<html>改版了</html>", 5), [])

    def test_parse_json_reads_ddgs_and_searxng_shapes(self):
        self.assertEqual(
            websearch._parse_json({"results": [{"title": "t" * 10, "body": "b" * 60,
                                                "href": "u"}]}, 5)[0]["url"], "u")
        self.assertEqual(
            websearch._parse_json([{"title": "t" * 10, "content": "b" * 60,
                                    "url": "u"}], 5)[0]["summary"][0], "b")
        self.assertEqual(websearch._parse_json({"oops": 1}, 5), [])


class FilterTest(unittest.TestCase):
    def test_useful_drops_noise_and_thin_rows(self):
        self.assertFalse(websearch._useful({"title": "ai 产品经理 核心能力-短视频大全",
                                            "summary": "s" * 80}))
        self.assertFalse(websearch._useful({"title": "短标题", "summary": "s" * 80}))
        self.assertFalse(websearch._useful({"title": "正常标题够长了吧", "summary": "短"}))
        self.assertTrue(websearch._useful({"title": "AI产品经理任职要求_BOSS直聘",
                                           "summary": "熟悉大模型能力边界，" * 5}))

    def test_search_filters_and_falls_back(self):
        original = websearch._fetch
        websearch._fetch = lambda url, timeout: PAGE
        try:
            rows = websearch.search("AI产品经理", limit=5)
        finally:
            websearch._fetch = original
        self.assertEqual(len(rows), 2)

    def test_backend_order_puts_choice_first(self):
        original = os.environ.get("GROWTH_SEARCH_BACKEND")
        try:
            os.environ["GROWTH_SEARCH_BACKEND"] = "ddgs"
            self.assertEqual(websearch.backend_order(), ["ddgs", "so"])
            os.environ["GROWTH_SEARCH_BACKEND"] = "没这个后端"
            self.assertEqual(websearch.backend_order(), ["so"])
        finally:
            if original is None:
                os.environ.pop("GROWTH_SEARCH_BACKEND", None)
            else:
                os.environ["GROWTH_SEARCH_BACKEND"] = original


class SearchTest(unittest.TestCase):
    def test_search_swallows_network_error(self):
        original = websearch._fetch

        def boom(url, timeout):
            raise OSError("no network")

        websearch._fetch = boom
        try:
            self.assertEqual(websearch.search("AI产品经理"), [])
        finally:
            websearch._fetch = original

    def test_search_many_dedupes(self):
        original = websearch.search
        websearch.search = lambda query, limit=4, timeout=8, backend=None: [
            {"title": "同一条结果标题够长", "summary": "s" * 60, "url": "u"},
        ]
        try:
            rows = websearch.search_many(["a", "b"])
        finally:
            websearch.search = original
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["query"], "a")


class QueryTest(unittest.TestCase):
    def test_queries_ask_what_the_role_requires(self):
        queries = analysis_ai._queries("AI 产品经理", {"weights": {"PU3": 0.3, "CG1": 0.2}})
        self.assertIn("核心能力", queries[0])
        self.assertTrue(any("数据分析" in query for query in queries))
        self.assertEqual(len(set(queries)), len(queries))
        self.assertLessEqual(len(queries), 5)

    def test_capability_queries_holds_the_focus(self):
        queries = websearch.capability_queries("产品经理", ["用户研究", "数据分析"], limit=4)
        self.assertEqual(len(queries), 4)
        self.assertIn("用户研究", queries[3])

    def test_web_attaches_hits_to_brief(self):
        original = websearch.search_many
        websearch.search_many = lambda queries, limit_each=3, timeout=8, backend=None: [
            {"title": "某 JD 要求", "summary": "要求评测指标", "url": "u", "query": queries[0]},
        ]
        try:
            brief = {"招聘市场": {"samples": 3}}
            rows = analysis_ai._web(brief, "AI 产品经理", {}, timeout=1)
        finally:
            websearch.search_many = original
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(brief["联网参考"]), 1)
        self.assertIn("联网检索 1 条", brief["招聘市场"]["数据说明"])

    def test_web_merges_previous_round(self):
        original = websearch.search_many
        websearch.search_many = lambda queries, limit_each=3, timeout=8, backend=None: [
            {"title": "第二轮新结果", "summary": "s", "url": "u2"},
        ]
        try:
            brief = {"招聘市场": {"samples": 3}}
            rows = analysis_ai._web(brief, "AI 产品经理", {},
                                    existing=[{"title": "第一轮老结果", "summary": "s",
                                               "url": "u1"}])
        finally:
            websearch.search_many = original
        self.assertEqual([row["title"] for row in rows],
                         ["第一轮老结果", "第二轮新结果"])

    def test_web_disabled_by_env(self):
        original = os.environ.get("GROWTH_ANALYSIS_WEBSEARCH")
        os.environ["GROWTH_ANALYSIS_WEBSEARCH"] = "0"
        try:
            brief = {"招聘市场": {"samples": 3}}
            self.assertEqual(analysis_ai._web(brief, "AI 产品经理", {}), [])
            self.assertNotIn("联网参考", brief)
        finally:
            if original is None:
                os.environ.pop("GROWTH_ANALYSIS_WEBSEARCH", None)
            else:
                os.environ["GROWTH_ANALYSIS_WEBSEARCH"] = original


class TemplateWebTest(unittest.TestCase):
    def test_web_lines_feed_the_template_prompt(self):
        text = analysis_template._web_lines([
            {"title": "AI产品经理 JD", "summary": "要求评测与数据闭环"},
        ])
        self.assertIn("AI产品经理 JD", text)
        self.assertIn("评测", text)
        self.assertEqual(analysis_template._web_lines([]), "")


if __name__ == "__main__":
    unittest.main()
