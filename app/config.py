# -*- coding: utf-8 -*-
"""配置单一来源：UI、CLI、MCP 读的都是它，不存在第二份。

合并顺序（**桌面版以文件为准**，环境变量只作开发调试覆盖）::

    运行时参数  >  config.json  >  环境变量  >  内置默认

密钥不进 ``config.json``：交给 :mod:`app.secrets`（Windows DPAPI / macOS Keychain /
兜底 0600 文件）。配置文件里只放 provider、base_url、model 这类非敏感项，
导出包、日志、界面都拿不到明文。

旧版 ``data/llm.json``（界面「模型服务」曾经保存的位置）在 :func:`load` 里兼容读入，
其中的 ``api_key`` 会被 :func:`migrate` 搬进 :mod:`app.secrets` 并从文件里抹掉——
明文密钥留在一个 JSON 里，是这次要解决的问题本身。
"""
from __future__ import annotations

import json
import os

from . import runtime, secrets

# ---- 默认值 ------------------------------------------------------------
# OpenAI 兼容的网关：换模型只改这里的 base_url / model，业务代码不动。
# 默认指向公开服务商（硅基流动）；不写任何公司内网网关，避免把雇主信息带进仓库与界面。
DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"
DEFAULT_PROVIDER = "siliconflow"
DEFAULT_TIMEOUT = 180
DEFAULT_MAX_TOKENS = 32768

SCHEMA_VERSION = 2

# 只有这些键会写进 config.json；其余（含任何 *_key / *_secret）一律丢弃。
CONFIG_FIELDS = ("schema", "provider", "base_url", "model", "timeout", "max_tokens",
                 "role_template", "theme", "ui", "privacy", "analysis", "knowledge",
                 "collector")

# 密钥在钥匙串/密文文件里的名字
SECRET_LLM = "llm_api_key"

CONFIG_ENV = "GROWTH_CONFIG"
LEGACY_ENV = "GROWTH_LLM_SETTINGS"  # 旧版 data/llm.json 的位置覆盖


def config_path(path: str | None = None, home: str | None = None) -> str:
    """配置文件默认在应用数据目录；``GROWTH_CONFIG`` 可整体改位置（测试用）。"""
    if path:
        return os.path.abspath(path)
    override = os.environ.get(CONFIG_ENV)
    if override:
        return os.path.abspath(override)
    return runtime.app_dirs(home)["config"]


def legacy_path() -> str:
    """旧版设置文件 ``data/llm.json``（仓库内），只为兼容读入而存在。"""
    explicit = os.environ.get(LEGACY_ENV)
    if explicit:
        return os.path.abspath(explicit)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "data", "llm.json")


# ---- 读写 --------------------------------------------------------------
def defaults() -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "provider": DEFAULT_PROVIDER,
        "base_url": DEFAULT_BASE_URL,
        "model": DEFAULT_MODEL,
        "timeout": DEFAULT_TIMEOUT,
        "max_tokens": DEFAULT_MAX_TOKENS,
        "role_template": None,
        "theme": "system",
        "ui": {"locale": "zh-CN"},
        "privacy": {"telemetry": False},
        "analysis": {"web": True, "search_backend": "so", "fixed_codes": []},
        # 知识库：页面上配路径，不用改命令行。docs_dir 空表示用环境变量/默认值。
        "knowledge": {"docs_dir": "", "label": "知识库", "only_reports": False},
        # 岗位采集：页面上点一下就跑，参数留最后一次用的。
        "collector": {"platform": "zhaopin", "city": "杭州",
                      "roles": "AI产品经理,大模型产品经理,智能体产品经理",
                      "pages": 1},
    }


def _coerce(key: str, value):
    """只接受认得的类型；脏数据当作没写。"""
    if value is None:
        return None
    if key == "schema":
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if key in ("timeout", "max_tokens"):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None
    if key in ("ui", "privacy", "analysis", "knowledge", "collector"):
        return value if isinstance(value, dict) else None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return None


def stored(path: str | None = None) -> dict:
    """文件里**明确写过**的项（不含默认值）；旧版 llm.json 只补缺口。

    与 :func:`load` 的区别很重要：``load`` 会把默认值填满，而
    :func:`effective` 需要区分「用户真写过」和「只是默认值」，
    否则环境变量永远轮不到生效。
    """
    target = config_path(path)
    data = {}
    try:
        with open(target, encoding="utf-8") as handle:
            raw = json.load(handle)
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError):
        data = {}
    written = {}
    for key in CONFIG_FIELDS:
        if key in data:
            value = _coerce(key, data[key])
            if value is not None:
                written[key] = value
    # 旧版 llm.json：只补 config.json 里还没有的项，不覆盖用户已经改过的值
    legacy = _read_legacy()
    if legacy:
        for key in ("provider", "base_url", "model"):
            if key not in written and legacy.get(key):
                written[key] = legacy[key]
    return written


def load(path: str | None = None) -> dict:
    """读配置文件并补齐默认值；文件不存在/坏掉都返回默认值，不抛异常。"""
    merged = defaults()
    merged.update(stored(path))
    return merged


def _read_legacy() -> dict:
    try:
        with open(legacy_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def save(patch: dict, path: str | None = None) -> dict:
    """合并保存：只写认得的键；空字符串表示「删掉这项，回到默认」。"""
    if not isinstance(patch, dict):
        raise ValueError("配置必须是 JSON 对象")
    current = load(path)
    for key in CONFIG_FIELDS:
        if key not in patch:
            continue
        value = _coerce(key, patch[key])
        if value is None:
            current[key] = defaults()[key]
        else:
            current[key] = value
    current["schema"] = SCHEMA_VERSION
    target = config_path(path)
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(current, handle, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass  # Windows 的 chmod 只是近似
    os.replace(tmp, target)
    return current


# ---- 合并解析 ----------------------------------------------------------
def _env(key: str, default=None):
    value = os.environ.get(key)
    if value is None:
        return default
    value = value.strip()
    return value or default


def effective(model: str | None = None, base_url: str | None = None,
              api_key: str | None = None, provider: str | None = None,
              timeout: int | None = None, max_tokens: int | None = None,
              profile: str | None = None, path: str | None = None,
              home: str | None = None) -> dict:
    """按「运行时 > 文件 > 环境变量 > 默认」算出本次要用的配置。

    返回的是普通 dict（不含 LLMConfig），由 :func:`app.llm.resolve_config` 转换，
    这样配置文件坏了也不影响模型层的构造。
    """
    current = stored(path)
    saved_file = os.path.exists(config_path(path))
    stored_key = secrets.get(SECRET_LLM, home=home)

    resolved = {
        "provider": provider or current.get("provider") or _env("GROWTH_LLM_PROVIDER")
        or DEFAULT_PROVIDER,
        "base_url": base_url or current.get("base_url") or _env("GROWTH_LLM_BASE_URL")
        or DEFAULT_BASE_URL,
        "model": model or current.get("model") or _env("GROWTH_LLM_MODEL") or DEFAULT_MODEL,
    }
    timeout_value = (timeout or current.get("timeout") or _env("GROWTH_LLM_TIMEOUT")
                     or DEFAULT_TIMEOUT)
    try:
        resolved["timeout"] = int(timeout_value)
    except (TypeError, ValueError):
        resolved["timeout"] = DEFAULT_TIMEOUT
    tokens_value = (max_tokens or current.get("max_tokens") or _env("GROWTH_LLM_MAX_TOKENS"))
    resolved["max_tokens"] = int(tokens_value) if tokens_value else DEFAULT_MAX_TOKENS
    resolved["schema"] = current.get("schema") or SCHEMA_VERSION

    # 密钥顺序：显式参数 > 钥匙串/密文 > 环境变量 > 旧版 llm.json > 本机 DSH 凭据。
    # 钥匙串排在环境变量之前是刻意的：桌面壳、DSH 插件都会往环境里注入密钥，
    # 若环境优先，用户在界面上改的密钥会被静默忽略。
    key, source = None, None
    legacy = _read_legacy()
    profile_config = _dsh_profile(profile)
    # 凭据变量名由 DSH profile 自己声明（apiKeyEnv）；没声明就用应用自己的变量名。
    # 这里不写死任何公司/内网网关的变量名，否则仓库与界面会泄露雇主信息。
    key_env = profile_config.get("api_key_env") or "GROWTH_LLM_API_KEY"
    candidates = [
        ("参数 --api-key", api_key),
        # 应用专用 key：agent 会话共用同一个网关配额时，用它给本应用单独配额，
        # 优先于钥匙串/DSH 凭据，避免被别处的 429 拖累。
        ("环境变量 GROWTH_LLM_CLIENT_API_KEY", _env("GROWTH_LLM_CLIENT_API_KEY")),
        ("本机钥匙串", stored_key),
        ("环境变量 GROWTH_LLM_API_KEY", _env("GROWTH_LLM_API_KEY")),
    ]
    if key_env != "GROWTH_LLM_API_KEY":
        candidates.append(("环境变量 %s" % key_env, _env(key_env)))
    candidates += [
        ("旧版 %s" % legacy_path(), legacy.get("api_key")),
        ("%s/.credentials.yaml" % _dsh_home(), _dsh_credentials().get(key_env)),
    ]
    for label, value in candidates:
        if value:
            key, source = value, label
            break
    resolved["api_key"] = key
    resolved["key_source"] = source
    resolved["profile_config"] = profile_config
    if saved_file:
        resolved["source"] = "file"
    elif legacy:
        resolved["source"] = "legacy"
    else:
        resolved["source"] = "default"
    return resolved


# ---- DSH 兼容读取（密钥只读进内存）------------------------------------
def _dsh_home() -> str:
    return os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def _dsh_credentials(home: str | None = None) -> dict:
    """读 ``~/.dsh/.credentials.yaml`` 的 refs 段（与 app/feishu.py 同一套约定）。"""
    import re

    text = _read_text(os.path.join(home or _dsh_home(), ".credentials.yaml"))
    if not text:
        return {}
    refs = {}
    match = re.search(r"^refs:\s*$", text, re.M)
    if not match:
        return refs
    for line in text[match.end():].splitlines():
        if line and not line[0].isspace():
            break
        found = re.match(r"\s+([A-Za-z0-9_\-\.]+)\s*:\s*[\"']?([^\"'\s]+)", line)
        if found:
            refs[found.group(1)] = found.group(2)
    return refs


def _dsh_profile(profile: str | None = None, home: str | None = None) -> dict:
    """从 DSH 的 profile 配置里取网关地址、凭据变量名（不做缓存）。"""
    import re

    name = profile or os.environ.get("DSH_PROFILE") or "desktop"
    path = os.path.join(home or _dsh_home(), "profiles", name, "cordis.patch.yml")
    text = _read_text(path)
    out = {"path": path, "models": []}
    if not text:
        return out
    found = re.search(r"^\s*baseURL:\s*[\"']?([^\"'\s]+)", text, re.M)
    if found:
        out["base_url"] = found.group(1)
    found = re.search(r"^\s*apiKeyEnv:\s*[\"']?([^\"'\s]+)", text, re.M)
    if found:
        out["api_key_env"] = found.group(1)
    out["models"] = re.findall(r"^\s*-\s*id:\s*[\"']?([^\"'\s]+)", text, re.M)
    return out


# ---- 迁移 --------------------------------------------------------------
def migrate(path: str | None = None, home: str | None = None) -> dict:
    """把旧版 ``data/llm.json`` 搬进新位置：非敏感项进 config.json，密钥进钥匙串。

    幂等：没有旧文件、或旧文件里已经没有 api_key，都返回 ``{"migrated": False}``。
    搬完会把 ``api_key`` 从旧文件里删掉——明文密钥留在 JSON 里正是这次要解决的问题。
    """
    legacy = _read_legacy()
    result = {"migrated": False, "path": config_path(path), "moved_key": False,
              "removed_plaintext": False}
    if not legacy:
        return result
    patch = {key: legacy[key] for key in CONFIG_FIELDS
             if key in legacy and key not in ("schema",)}
    key = legacy.get("api_key")
    if key and not secrets.get(SECRET_LLM, home=home):
        secrets.set(SECRET_LLM, key, home=home)
        result["moved_key"] = True
    if patch or key:
        save(patch, path)
        result["migrated"] = True
    if key:
        legacy.pop("api_key", None)
        _rewrite_legacy(legacy)
        result["removed_plaintext"] = True
    return result


def _rewrite_legacy(data: dict) -> None:
    path = legacy_path()
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


# ---- 摘要（给界面与 /api/diagnose）------------------------------------
def mask_key(key: str | None) -> str:
    """日志与界面里只出现掩码，任何地方都不打印完整密钥。"""
    if not key:
        return ""
    if len(key) <= 10:
        return key[:2] + "…"
    return key[:6] + "…" + key[-4:]


def describe(path: str | None = None, home: str | None = None) -> dict:
    """配置摘要：非敏感项原样、密钥只回掩码与来源。"""
    effective_config = effective(path=path, home=home)
    current = load(path)
    stored = secrets.get(SECRET_LLM, home=home)
    return {
        "path": config_path(path),
        "schema": current.get("schema"),
        "provider": current.get("provider"),
        "base_url": current.get("base_url"),
        "model": current.get("model"),
        "timeout": current.get("timeout"),
        "max_tokens": current.get("max_tokens"),
        "role_template": current.get("role_template"),
        "saved": bool(os.path.exists(config_path(path))),
        "has_key": bool(effective_config.get("api_key")),
        "key": mask_key(effective_config.get("api_key")),
        "key_source": effective_config.get("key_source"),
        "key_store": secrets.backend(home),
        "stored_key": bool(stored),
        "legacy_path": legacy_path(),
        "legacy_has_key": bool(_read_legacy().get("api_key")),
    }
