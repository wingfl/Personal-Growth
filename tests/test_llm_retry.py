# -*- coding: utf-8 -*-
"""模型调用的限流退避、排队与用量回写（P0 优化项）。

不联网：用假 transport 顶替网关，直接构造 HTTPError 模拟 429/503。

断言四件事：
  1. 429 会退避重试，成功后只产出一次结果，用量照常记账；
  2. `Retry-After` 优先于内置档位；等待总时长超过上限就放弃（不无限挂住）；
  3. 单飞信号量真的把并发压成 1（两个线程不会同时在飞）；
  4. `capability map` 结束时把 token_usage / duration_ms / error_code 写回 ai_job。

运行：python -m unittest tests.test_llm_retry -v
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import llm
from app.capability import CapabilityMapper, seed
from app.llm import LLMClient, LLMError, resolve_config
from app.store import Store


def http_error(code, headers=None, body="限流"):
    """造一个带响应头的 HTTPError（urlopen 抛的就是这个形状）。"""
    return urllib.error.HTTPError(
        url="http://fake.local/v1/chat/completions", code=code, msg=body,
        hdrs=headers or {}, fp=io.BytesIO(body.encode("utf-8")))


class Reply:
    """网关成功响应体。"""

    @staticmethod
    def body(text="可用", finish="stop"):
        return {
            "model": "fake-model-1",
            "choices": [{"message": {"content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }


class ScriptedTransport:
    """按顺序吐出预置结果；元素是异常就抛出。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append(payload)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_client(transport, **kwargs):
    config = resolve_config(model="fake-model", api_key="test-key",
                            base_url="http://fake.local/v1", provider="fake")
    return LLMClient(config=config, transport=transport, **kwargs)


class BackoffCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-llm-")
        self.usage = os.path.join(self.tmp, "llm-usage.jsonl")
        self._env = {k: os.environ.get(k) for k in (llm.MAX_WAIT_ENV, llm.USAGE_LOG_ENV)}
        os.environ[llm.USAGE_LOG_ENV] = self.usage
        os.environ[llm.MAX_WAIT_ENV] = "60"
        # 不真的等：把 sleep 换成记录
        self.slept = []
        self._real_sleep = llm.time.sleep
        llm.time.sleep = lambda seconds: self.slept.append(seconds)

    def tearDown(self):
        llm.time.sleep = self._real_sleep
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def usage_lines(self):
        if not os.path.exists(self.usage):
            return []
        with open(self.usage, encoding="utf-8") as fp:
            return [json.loads(line) for line in fp if line.strip()]

    def test_429_is_retried_then_succeeds(self):
        transport = ScriptedTransport([http_error(429), http_error(429), Reply.body("可用")])
        client = make_client(transport)
        reply = client.chat([{"role": "user", "content": "hi"}], feature="retry-test")
        self.assertEqual(reply.text, "可用")
        self.assertEqual(len(transport.calls), 3)
        # 只记一次账，且是成功那一次
        lines = self.usage_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0]["ok"])
        self.assertEqual(lines[0]["total_tokens"], 150)
        self.assertEqual(lines[0]["retries"], 2)
        # 档位 5、10 秒（含 0~25% 抖动）
        self.assertEqual(len(self.slept), 2)
        self.assertTrue(5 <= self.slept[0] <= 6.25)
        self.assertTrue(10 <= self.slept[1] <= 12.5)

    def test_retry_after_header_wins(self):
        transport = ScriptedTransport([http_error(429, {"Retry-After": "2"}), Reply.body()])
        client = make_client(transport)
        client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(self.slept), 1)
        self.assertTrue(2 <= self.slept[0] <= 2.5)

    def test_gives_up_when_waits_exceed_limit(self):
        os.environ[llm.MAX_WAIT_ENV] = "12"
        transport = ScriptedTransport([http_error(429) for _ in range(5)])
        client = make_client(transport)
        with self.assertRaises(LLMError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.code, "rate_limited")
        # 5 秒 + 10 秒 = 15 > 12，第二次就不该等
        self.assertEqual(len(self.slept), 1)
        line = self.usage_lines()[-1]
        self.assertFalse(line["ok"])
        self.assertEqual(line["code"], "rate_limited")
        self.assertEqual(line["status"], 429)

    def test_zero_wait_disables_retry(self):
        os.environ[llm.MAX_WAIT_ENV] = "0"
        transport = ScriptedTransport([http_error(429)])
        client = make_client(transport)
        with self.assertRaises(LLMError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(self.slept, [])

    def test_other_status_codes_are_not_retried(self):
        transport = ScriptedTransport([http_error(400, body="bad request")])
        client = make_client(transport)
        with self.assertRaises(LLMError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(len(transport.calls), 1)

    def test_backoff_delay_has_jitter_and_cap(self):
        for attempt, base in ((1, 5), (2, 10), (3, 20), (4, 40), (9, 40)):
            for _ in range(20):
                delay = llm.backoff_delay(attempt)
                self.assertGreaterEqual(delay, base)
                self.assertLessEqual(delay, base * 1.25)
        self.assertEqual(llm.backoff_delay(1, suggested=3) >= 3, True)
        self.assertLessEqual(llm.backoff_delay(1, suggested=3), 3.75)


class SingleFlightCase(unittest.TestCase):
    """同一时刻只允许一个请求在飞。"""

    def setUp(self):
        self.active = 0
        self.peak = 0
        self.gate = threading.Lock()
        self.results = []
        self._env = os.environ.get(llm.MAX_WAIT_ENV)
        os.environ[llm.MAX_WAIT_ENV] = "0"

    def tearDown(self):
        if self._env is None:
            os.environ.pop(llm.MAX_WAIT_ENV, None)
        else:
            os.environ[llm.MAX_WAIT_ENV] = self._env

    def slow_transport(self, url, headers, payload, timeout):
        with self.gate:
            self.active += 1
            self.peak = max(self.peak, self.active)
        threading.Event().wait(0.05)
        with self.gate:
            self.active -= 1
        return Reply.body()

    def test_two_threads_never_overlap(self):
        client = make_client(self.slow_transport)
        threads = [threading.Thread(
            target=lambda: self.results.append(client.chat([{"role": "user", "content": "x"}])))
            for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.results), 3)
        self.assertEqual(self.peak, 1)


class JobUsageCase(unittest.TestCase):
    """capability map 结束后 ai_job 要留下用量与耗时。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-llm-job-")
        self.db = os.path.join(self.tmp, "growth.db")
        Store.init(self.db)
        self.store = Store(self.db)
        from app.extract import Extraction
        Extraction(self.store).seed_config()
        seed(self.store)
        self._env = {k: os.environ.get(k) for k in (llm.MAX_WAIT_ENV, llm.USAGE_LOG_ENV)}
        os.environ[llm.MAX_WAIT_ENV] = "0"
        os.environ[llm.USAGE_LOG_ENV] = os.path.join(self.tmp, "usage.jsonl")

    def tearDown(self):
        self.store.close()
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_map_writes_token_usage_back_to_job(self):
        self.store.insert("work_item", {
            "title": "梳理指标口径", "item_type": "requirement_analysis",
            "content": "梳理了 12 个核心指标口径", "is_routine": 0,
            "occurred_at": "2024-03-20", "date_precision": "day",
            "is_follow_up_needed": 0,
            "origin": "user", "review_status": "confirmed", "is_fact": 1})
        self.store.commit()
        payload = Reply.body(json.dumps({"evidence": []}, ensure_ascii=False))
        mapper = CapabilityMapper(self.store, llm=make_client(ScriptedTransport([payload])))
        result = mapper.run()
        job = self.store.get("ai_job", result["job_id"])
        usage = json.loads(job["token_usage"])
        self.assertEqual(usage["total"], 150)
        self.assertEqual(usage["input"], 100)
        self.assertEqual(usage["output"], 50)
        self.assertIsNotNone(job["duration_ms"])

    def test_failed_map_records_error_code(self):
        self.store.insert("work_item", {
            "title": "写方案", "item_type": "solution_design",
            "content": "写了方案", "is_routine": 0,
            "occurred_at": "2024-03-21", "date_precision": "day",
            "is_follow_up_needed": 0,
            "origin": "user", "review_status": "confirmed", "is_fact": 1})
        self.store.commit()
        mapper = CapabilityMapper(
            self.store, llm=make_client(ScriptedTransport([http_error(429)])))
        with self.assertRaises(LLMError):
            mapper.run()
        job = self.store.query("SELECT * FROM ai_job ORDER BY created_at DESC LIMIT 1")[0]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error_code"], "rate_limited")



class ReasoningEffortCase(unittest.TestCase):
    """P1-4：结构化功能在低推理档开关打开时才向网关透传 reasoning_effort。"""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in (llm.LOW_REASONING_ENV, llm.USAGE_LOG_ENV)}
        self.tmp = tempfile.mkdtemp(prefix="growth-effort-")
        os.environ[llm.LOW_REASONING_ENV] = "low"
        os.environ[llm.USAGE_LOG_ENV] = os.path.join(self.tmp, "usage.jsonl")

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_low_effort_only_for_structured_features(self):
        for feature, expect in (("extract", True), ("extract-retry", True),
                                ("capability_map", True), ("role_template", True),
                                ("health", False), ("project_intro", False)):
            transport = ScriptedTransport([Reply.body()])
            client = make_client(transport)
            client.chat([{"role": "user", "content": "hi"}], feature=feature)
            payload = transport.calls[0]
            self.assertEqual("reasoning_effort" in payload, expect, feature)
            if expect:
                self.assertEqual(payload["reasoning_effort"], "low")

    def test_no_effort_when_env_unset(self):
        os.environ.pop(llm.LOW_REASONING_ENV, None)
        transport = ScriptedTransport([Reply.body()])
        client = make_client(transport)
        client.chat([{"role": "user", "content": "hi"}], feature="extract")
        self.assertNotIn("reasoning_effort", transport.calls[0])


if __name__ == "__main__":
    unittest.main()
