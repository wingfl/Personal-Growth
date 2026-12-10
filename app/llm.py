# -*- coding: utf-8 -*-
"""第 4 步：模型接入层（OpenAI 兼容的 /chat/completions）。

对外只暴露一件事：把 messages 换成「回复文本 + 用量 + 耗时」。协议用 OpenAI 兼容格式，
换模型只改 base_url / model，不动业务代码（需求 1.4②「结构化档案独立于 Agent」）。

配置不归这一层管：UI、CLI、MCP 读的都是 :mod:`app.config` 那唯一一份 config.json，
密钥在系统钥匙串（:mod:`app.secrets`）。这里只负责把配置变成一次 HTTP 调用。

凭据解析顺序（先显式、后本机钥匙串、再环境、最后复用本机 DSH 自己的配置）：
  1. 显式参数（--api-key / --base-url / --model）
  2. 系统钥匙串里的 llm_api_key（界面上「模型服务」保存的就是它）
  3. 环境变量 GROWTH_LLM_API_KEY / GROWTH_LLM_BASE_URL / GROWTH_LLM_MODEL / GROWTH_LLM_PROVIDER
  4. 旧版 data/llm.json（只兼容读入；其中 api_key 会被 config.migrate 搬进钥匙串）
  5. ~/.dsh/.credentials.yaml 的 refs 段与 ~/.dsh/profiles/<profile>/cordis.patch.yml
     （本机装了 DSH 时可直接复用它的网关与凭据，密钥只读进内存，不写日志、不落库）

ai_job 只记录 provider 与模型名，不记录密钥。

限流与排队
----------
网关对同一密钥有并发与速率限制，撞上就回 429。这里做两件事，且不改变任何回答内容：

1. **单飞**：进程内只允许一个请求在飞（:data:`_SEND` 信号量）。多线程或并行作业时排队，
   而不是一起把额度打满。
2. **429 专门退避**：优先读响应头 ``Retry-After``，没有就按 5→10→20→40 秒指数退避并加
   随机抖动，最多重试 :data:`RETRY_ATTEMPTS` 次。期间不建作业、不落建议，只在最后一次
   失败时抛出 ``rate_limited``。

退避上限由 ``GROWTH_LLM_MAX_WAIT`` 控制（秒，默认 60），避免一个 429 把批处理挂太久。
"""
import datetime as dt
import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime

from . import config as config_module

DEFAULT_BASE_URL = config_module.DEFAULT_BASE_URL
DEFAULT_MODEL = config_module.DEFAULT_MODEL
DEFAULT_PROVIDER = config_module.DEFAULT_PROVIDER
# 推理型模型会先花 token 思考，留足额度，避免只拿到空内容
# 推理型模型的输出预算包含推理 token：16384 时常出现回复被截断（finish_reason=length），
# 默认抬到 32768；单个作业还可以在调用处覆盖。
DEFAULT_MAX_TOKENS = config_module.DEFAULT_MAX_TOKENS

# 旧版设置文件的位置（只读兼容）；新配置与密钥见 app/config.py、app/secrets.py
SETTINGS_ENV = config_module.LEGACY_ENV
SETTINGS_FIELDS = ("provider", "base_url", "model", "api_key")

# ---- 限流与排队 ------------------------------------------------------
# 退避档位：第 n 次重试等 BACKOFF[n-1] 秒（再叠加 0~25% 抖动）。
BACKOFF = (5, 10, 20, 40)
RETRY_ATTEMPTS = len(BACKOFF) + 1
MAX_WAIT_ENV = "GROWTH_LLM_MAX_WAIT"
# 结构化输出类功能用的低推理档；留空表示不向网关发送 reasoning_effort。
LOW_REASONING_ENV = "GROWTH_LLM_REASONING_LOW"
# 低推理档功能：资料提取、能力标注、岗位模板。
LOW_REASONING_FEATURES = frozenset({
    "extract", "extract-retry", "capability_map", "role_template",
})
DEFAULT_MAX_WAIT = 60

# 进程内单飞：同一时刻只允许一个请求在路上。排队比被网关限流划算——
# 429 的代价是整批重跑，排队的代价只是慢几十秒。
_SEND = threading.Semaphore(1)


def max_wait_seconds():
    """单次 429 最多等多久（秒）。设成 0 等于关掉 429 重试。"""
    try:
        return max(0.0, float(os.environ.get(MAX_WAIT_ENV, DEFAULT_MAX_WAIT)))
    except (TypeError, ValueError):
        return float(DEFAULT_MAX_WAIT)


def _retry_after(headers):
    """从响应头取服务端建议的等待秒数；拿不到返回 None。"""
    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After")
    except AttributeError:
        return None
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    # 少数网关给的是 HTTP 日期；只取秒级差，取不到就算了
    try:
        when = parsedate_to_datetime(text)
        if when is None:
            return None
        now = dt.datetime.now(when.tzinfo or dt.timezone.utc)
        return max(0.0, (when - now).total_seconds())
    except Exception:
        return None


def backoff_delay(attempt, suggested=None):
    """第 attempt 次重试前该等多久（含抖动）。"""
    if suggested is not None:
        base = suggested
    else:
        base = BACKOFF[min(attempt - 1, len(BACKOFF) - 1)]
    return base + random.uniform(0, base * 0.25)


class LLMError(Exception):
    """模型调用失败。code 直接对应 ai_job.error_code 的取值。"""

    def __init__(self, message, code="model_error", status=None):
        super().__init__(message)
        self.code = code
        self.status = status


class LLMReply:
    def __init__(self, text, usage=None, model=None, duration_ms=0, finish_reason=None, raw=None):
        self.text = text
        self.usage = usage or {}
        self.model = model
        self.duration_ms = duration_ms
        self.finish_reason = finish_reason
        self.raw = raw

    def usage_summary(self):
        """ai_job.token_usage 的口径：input / output / total 三段。"""
        return {
            "input": self.usage.get("prompt_tokens"),
            "output": self.usage.get("completion_tokens"),
            "total": self.usage.get("total_tokens"),
            "cached_input": (self.usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "reasoning_output": (self.usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        }


class LLMConfig:
    def __init__(self, base_url, model, api_key=None, provider=None, key_source=None,
                 timeout=180, max_tokens=None, profile_config=None):
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.provider = provider or DEFAULT_PROVIDER
        self.key_source = key_source
        self.timeout = timeout
        self.max_tokens = max_tokens or DEFAULT_MAX_TOKENS
        self.profile_config = profile_config or {}

    @property
    def has_key(self):
        return bool(self.api_key)

    def masked_key(self):
        if not self.api_key:
            return None
        if len(self.api_key) <= 10:
            return self.api_key[:2] + "…"
        return self.api_key[:6] + "…" + self.api_key[-4:]

    def describe(self):
        """给人看（与落库）的配置摘要，绝不包含密钥。"""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "key": self.masked_key(),
            "key_source": self.key_source,
            "timeout": self.timeout,
            "max_tokens": self.max_tokens,
        }


# ---- 旧版设置文件（只读兼容）-----------------------------------------
def mask_key(key):
    """日志与界面里只出现掩码，任何地方都不打印完整密钥。"""
    return config_module.mask_key(key)


def settings_path():
    """旧版设置文件 data/llm.json。新的配置在 config.json，密钥在系统钥匙串。"""
    return config_module.legacy_path()


def load_settings():
    """只读旧版文件；新代码请用 config.load() / config.effective()。"""
    data = config_module._read_legacy()
    return {key: data[key] for key in SETTINGS_FIELDS
            if isinstance(data.get(key), str) and data[key].strip()}


def save_settings(patch):
    """兼容旧调用：非敏感项写 config.json，api_key 写系统钥匙串。

    api_key 传空表示「不改」，避免界面上显示的是掩码又被写回去。
    """
    if not isinstance(patch, dict):
        raise ValueError("模型服务设置必须是 JSON 对象")
    plain = {key: patch[key] for key in ("provider", "base_url", "model")
             if isinstance(patch.get(key), str) and patch[key].strip()}
    if plain:
        config_module.save(plain)
    key = patch.get("api_key")
    if isinstance(key, str) and key.strip():
        from . import secrets
        secrets.set(config_module.SECRET_LLM, key.strip())
    return {**config_module.load(), "api_key": key if isinstance(key, str) else ""}


def describe_settings():
    """给界面看的摘要，密钥只回掩码与来源。"""
    described = config_module.describe()
    return {
        "path": described["path"],
        "provider": described["provider"],
        "base_url": described["base_url"],
        "model": described["model"],
        "has_key": described["has_key"],
        "key": described["key"],
        "saved": described["saved"],
        "key_source": described["key_source"],
        "key_store": described["key_store"],
        "legacy_has_key": described["legacy_has_key"],
    }


# ---- 本机 DSH 配置读取（实现在 app/config.py，这里保留名字）----------
def dsh_home():
    return config_module._dsh_home()


def dsh_credentials(home=None):
    """读 ~/.dsh/.credentials.yaml 的 refs 段（只取值，不打印）。"""
    return config_module._dsh_credentials(home)


def resolve_config(model=None, base_url=None, api_key=None, provider=None, timeout=None,
                   max_tokens=None, profile=None, path=None):
    """按「运行时 > config.json > 环境变量 > 默认」解析出可用配置。

    合并规则在 :func:`app.config.effective`，这里只把它转成 :class:`LLMConfig`。
    """
    resolved = config_module.effective(
        model=model, base_url=base_url, api_key=api_key, provider=provider,
        timeout=timeout, max_tokens=max_tokens, profile=profile, path=path)
    return LLMConfig(base_url=resolved["base_url"], model=resolved["model"],
                     api_key=resolved["api_key"], provider=resolved["provider"],
                     key_source=resolved["key_source"], timeout=resolved["timeout"],
                     max_tokens=resolved["max_tokens"],
                     profile_config=resolved.get("profile_config") or {})


# 用量账本：每次调用追加一行 JSONL。只记数字与耗时，不记密钥、不记对话正文。
USAGE_LOG_ENV = "GROWTH_LLM_USAGE_LOG"


def usage_log_path():
    explicit = os.environ.get(USAGE_LOG_ENV)
    if explicit:
        return explicit
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "data", "logs", "llm-usage.jsonl")


def record_usage(entry):
    """写一行用量记录；写不进去不能影响主流程。"""
    try:
        path = usage_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fp:
            fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _http_post(url, headers, payload, timeout):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class LLMClient:
    """OpenAI 兼容客户端。transport 可注入，便于离线测试。"""

    def __init__(self, config=None, transport=None):
        self.config = config or resolve_config()
        self.transport = transport or _http_post

    # ---- 调用 -------------------------------------------------------
    def chat(self, messages, max_tokens=None, temperature=None, json_object=False,
             timeout=None, feature=None):
        cfg = self.config
        if not cfg.api_key:
            raise LLMError(
                "没有可用的模型凭据。请设置环境变量 GROWTH_LLM_API_KEY（或 NEORIGIN_API_KEY），"
                "或在本机 DSH 配置好 provider 后重试", code="invalid_input")
        payload = {
            "model": cfg.model,
            "messages": messages,
            "max_tokens": max_tokens or cfg.max_tokens,
        }
        low_effort = os.environ.get(LOW_REASONING_ENV, "").strip()
        if low_effort and feature in LOW_REASONING_FEATURES:
            payload["reasoning_effort"] = low_effort
        if temperature is not None:
            payload["temperature"] = temperature
        if json_object:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer %s" % cfg.api_key,
        }
        url = cfg.base_url.rstrip("/") + "/chat/completions"

        started = time.time()
        prompt_chars = sum(len(str(m.get("content") or "")) for m in messages)
        system_chars = sum(len(str(m.get("content") or "")) for m in messages
                           if m.get("role") == "system")
        entry = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "feature": feature or "unspecified",
            "provider": cfg.provider,
            "model": cfg.model,
            "messages": len(messages),
            "prompt_chars": prompt_chars,
            "system_chars": system_chars,
            "max_tokens": payload["max_tokens"],
        }
        if "reasoning_effort" in payload:
            entry["reasoning_effort"] = payload["reasoning_effort"]
        try:
            raw = self._send(url, headers, payload, timeout or cfg.timeout, entry)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            code = {401: "invalid_input", 403: "invalid_input", 429: "rate_limited",
                    408: "timeout"}.get(exc.code, "model_error")
            entry.update({"ok": False, "code": code, "status": exc.code,
                          "duration_ms": int((time.time() - started) * 1000)})
            record_usage(entry)
            raise LLMError("模型网关返回 HTTP %s：%s" % (exc.code, body), code=code, status=exc.code)
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", exc))
            code = "timeout" if ("timed out" in reason.lower() or "timeout" in reason.lower()) else "model_error"
            entry.update({"ok": False, "code": code,
                          "duration_ms": int((time.time() - started) * 1000)})
            record_usage(entry)
            raise LLMError("调用模型失败：%s" % reason, code=code)
        except TimeoutError:
            entry.update({"ok": False, "code": "timeout",
                          "duration_ms": int((time.time() - started) * 1000)})
            record_usage(entry)
            raise LLMError("调用模型超时（%s 秒）" % (timeout or cfg.timeout), code="timeout")
        except ValueError as exc:  # 网关返回的不是 JSON
            entry.update({"ok": False, "code": "parse_failed",
                          "duration_ms": int((time.time() - started) * 1000)})
            record_usage(entry)
            raise LLMError("模型返回不是合法 JSON：%s" % exc, code="parse_failed")

        duration_ms = int((time.time() - started) * 1000)
        try:
            choice = raw["choices"][0]
            message = choice.get("message") or {}
            text = message.get("content") or ""
            finish = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError):
            raise LLMError("模型返回结构异常：%s" % json.dumps(raw, ensure_ascii=False)[:300],
                           code="model_error")
        reply = LLMReply(text=text, usage=raw.get("usage") or {},
                         model=raw.get("model") or cfg.model, duration_ms=duration_ms,
                         finish_reason=finish, raw=raw)
        summary = reply.usage_summary()
        entry.update({
            "ok": bool(text.strip()),
            "prompt_tokens": summary.get("input"),
            "completion_tokens": summary.get("output"),
            "reasoning_tokens": summary.get("reasoning_output"),
            "cached_tokens": summary.get("cached_input"),
            "total_tokens": summary.get("total"),
            "duration_ms": duration_ms,
            "finish_reason": finish,
        })
        record_usage(entry)
        if not text.strip():
            raise LLMError(
                "模型没有返回内容（finish_reason=%s；推理型模型可能被 max_tokens 截断，"
                "可用 --max-tokens 提高）" % finish, code="parse_failed")
        return reply

    def _send(self, url, headers, payload, timeout, entry=None):
        """发一次请求；429 时退避重试。返回网关给的 JSON。

        排队（信号量）在最外层，重试也在里面：一次逻辑调用无论重试几次，都只占一个队列位，
        别的作业不会趁重试的间隙插进来把额度再打满。
        """
        attempts = RETRY_ATTEMPTS if max_wait_seconds() > 0 else 1
        waited = 0.0
        with _SEND:
            for attempt in range(1, attempts + 1):
                try:
                    return self.transport(url, headers, payload, timeout)
                except urllib.error.HTTPError as exc:
                    if exc.code != 429 or attempt == attempts:
                        raise
                    delay = backoff_delay(attempt, _retry_after(getattr(exc, "headers", None)))
                    if waited + delay > max_wait_seconds():
                        raise
                    try:
                        exc.close()
                    except Exception:
                        pass
                    if entry is not None:
                        entry["retries"] = attempt
                        entry["waited_ms"] = int((waited + delay) * 1000)
                    time.sleep(delay)
                    waited += delay
        raise AssertionError("unreachable")

    def health_check(self):
        """最小可用性检查：能否拿到一段非空回复。"""
        reply = self.chat([{"role": "user", "content": "只回复两个字：可用"}],
                          max_tokens=1024, feature="health")
        return reply
