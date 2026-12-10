# -*- coding: utf-8 -*-
"""访问控制：密码登录、签名会话、API 令牌。

三种调用方，同一套校验：

- 浏览器：`POST /api/auth/login` 换一个签名 Cookie（HttpOnly / SameSite=Lax /
  HTTPS 时加 Secure），之后每个请求自动带上；
- 脚本与 MCP：`Authorization: Bearer <API 令牌>`，令牌只存 sha256，明文只在创建时回一次；
- 本地外壳：启动时的一次性 token（`--token`），行为与以前一致，不受本模块影响。

存储只有一个文件 `<GROWTH_HOME>/auth.json`（0600）：PBKDF2 口令哈希、会话签名密钥、
令牌哈希。口令与令牌明文都不落盘、不进日志、不进 `/api/diagnose`。

本模块只依赖标准库，与 `app/` 的零依赖约定一致。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone

from . import runtime

SCHEMA = 1
COOKIE_NAME = "growth_session"
SESSION_TTL = 14 * 24 * 3600          # 两周；勾选「记住我」翻倍
REMEMBER_TTL = 30 * 24 * 3600
MIN_PASSWORD = 8
MAX_FAILURES = 5                       # 同一来源连续失败次数
LOCK_SECONDS = 300                     # 锁定时长
TOKEN_PREFIX = "gsk_"
_ITERATIONS = 600_000                  # OWASP 2023 对 PBKDF2-HMAC-SHA256 的建议下限


class AuthError(ValueError):
    """口令太短、还没设密码、令牌不存在等，消息直接给人看。"""


# ---- 存储 --------------------------------------------------------------
def auth_path(home: str | None = None) -> str:
    """鉴权文件固定放在应用数据目录，跟数据库分开（数据库会进备份包）。"""
    return os.path.join(runtime.app_dirs(home)["home"], "auth.json")


def _iterations() -> int:
    """测试可以用环境变量把迭代次数降下来，生产默认 60 万。"""
    try:
        value = int(os.environ.get("GROWTH_AUTH_ITERATIONS", "").strip())
    except (TypeError, ValueError):
        return _ITERATIONS
    return value if value >= 1000 else _ITERATIONS


def _load(home: str | None = None) -> dict:
    try:
        with open(auth_path(home), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"schema": SCHEMA, "tokens": []}
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "tokens": []}
    data.setdefault("schema", SCHEMA)
    if not isinstance(data.get("tokens"), list):
        data["tokens"] = []
    return data


def _save(data: dict, home: str | None = None) -> None:
    target = auth_path(home)
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data["schema"] = SCHEMA
    data["updated_at"] = _now()
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass  # Windows 的 chmod 只是近似
    os.replace(tmp, target)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


# ---- 口令 --------------------------------------------------------------
def _hash(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def set_password(password: str, home: str | None = None) -> dict:
    """设置或修改口令。改口令会换会话签名密钥，已登录的浏览器全部失效。"""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthError("口令至少 %d 位" % MIN_PASSWORD)
    data = _load(home)
    salt = secrets.token_bytes(16)
    iterations = _iterations()
    data["password"] = {
        "algo": "pbkdf2_sha256",
        "iterations": iterations,
        "salt": _b64(salt),
        "hash": _b64(_hash(password, salt, iterations)),
        "updated_at": _now(),
    }
    data["session_key"] = _b64(secrets.token_bytes(32))
    _save(data, home)
    return {"path": auth_path(home), "updated_at": data["password"]["updated_at"]}


def clear_password(home: str | None = None) -> bool:
    data = _load(home)
    if "password" not in data:
        return False
    data.pop("password", None)
    data.pop("session_key", None)
    _save(data, home)
    return True


def enabled(home: str | None = None) -> bool:
    """设了口令才需要登录；没设就是原来的「本机单用户」模式。"""
    data = _load(home)
    return bool((data.get("password") or {}).get("hash"))


def verify_password(password: str, home: str | None = None) -> bool:
    data = _load(home)
    stored = data.get("password") or {}
    try:
        salt = _unb64(stored["salt"])
        expected = _unb64(stored["hash"])
        iterations = int(stored["iterations"])
    except (KeyError, TypeError, ValueError):
        return False
    if not isinstance(password, str):
        return False
    actual = _hash(password, salt, iterations)
    return hmac.compare_digest(actual, expected)


# ---- 会话 --------------------------------------------------------------
def _session_key(data: dict) -> bytes:
    try:
        return _unb64(data["session_key"])
    except (KeyError, TypeError, ValueError):
        raise AuthError("还没有设置访问口令")


def issue_session(home: str | None = None, ttl: int | None = None,
                  now: float | None = None) -> str:
    """签一个会话令牌：`v1.<载荷>.<签名>`，载荷里有签发/过期时间与随机 id。"""
    data = _load(home)
    key = _session_key(data)
    issued = int(now if now is not None else time.time())
    payload = {"sub": "owner", "iat": issued,
               "exp": issued + int(ttl or SESSION_TTL),
               "jti": secrets.token_urlsafe(9)}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    message = ("v1." + body).encode("ascii")
    signature = _b64(hmac.new(key, message, hashlib.sha256).digest())
    return "v1." + body + "." + signature


def read_session(token: str | None, home: str | None = None,
                 now: float | None = None) -> dict | None:
    """校验签名与有效期；任何一处不对都返回 None，调用方按「没登录」处理。"""
    if not token or not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return None
    try:
        key = _session_key(_load(home))
    except AuthError:
        return None
    message = ("v1." + parts[1]).encode("ascii")
    expected = hmac.new(key, message, hashlib.sha256).digest()
    try:
        given = _unb64(parts[2])
    except (ValueError, TypeError):
        return None
    if not hmac.compare_digest(given, expected):
        return None
    try:
        payload = json.loads(_unb64(parts[1]).decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        expires = int(payload.get("exp") or 0)
    except (TypeError, ValueError):
        return None
    current = int(now if now is not None else time.time())
    if expires <= current:
        return None
    payload["expires_in"] = expires - current
    return payload


# ---- API 令牌 ----------------------------------------------------------
def _token_hash(plain: str) -> str:
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()


def create_token(name: str, home: str | None = None) -> dict:
    """新建一个令牌；明文只在这个返回值里出现一次。"""
    label = (name or "").strip()
    if not label:
        raise AuthError("令牌名称不能为空")
    if len(label) > 60:
        raise AuthError("令牌名称过长（上限 60 字）")
    data = _load(home)
    plain = TOKEN_PREFIX + secrets.token_urlsafe(32)
    record = {
        "id": secrets.token_hex(8),
        "name": label,
        "hash": _token_hash(plain),
        "created_at": _now(),
        "last_used_at": None,
        "revoked_at": None,
    }
    data["tokens"].append(record)
    _save(data, home)
    return {"id": record["id"], "name": record["name"], "token": plain,
            "created_at": record["created_at"]}


def verify_token(plain: str | None, home: str | None = None,
                 now: float | None = None) -> dict | None:
    """校验一个 API 令牌；顺手把 last_used_at 更新（一分钟内只写一次）。"""
    if not plain or not isinstance(plain, str) or not plain.startswith(TOKEN_PREFIX):
        return None
    digest = _token_hash(plain)
    data = _load(home)
    for record in data.get("tokens", []):
        if record.get("revoked_at"):
            continue
        stored = record.get("hash") or ""
        if stored and hmac.compare_digest(stored, digest):
            _touch(data, record, home, now)
            return {"id": record.get("id"), "name": record.get("name")}
    return None


def _touch(data: dict, record: dict, home: str | None, now: float | None) -> None:
    current = now if now is not None else time.time()
    try:
        last = datetime.strptime(record.get("last_used_at") or "",
                                 "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if current - last.timestamp() < 60:
            return
    except (TypeError, ValueError):
        pass
    record["last_used_at"] = _now()
    try:
        _save(data, home)
    except OSError:
        pass  # 记录使用时间失败不能挡住这次请求


def list_tokens(home: str | None = None) -> list:
    return [{"id": item.get("id"), "name": item.get("name"),
             "created_at": item.get("created_at"),
             "last_used_at": item.get("last_used_at"),
             "revoked_at": item.get("revoked_at")}
            for item in _load(home).get("tokens", [])]


def revoke_token(token_id: str, home: str | None = None) -> bool:
    data = _load(home)
    for record in data.get("tokens", []):
        if record.get("id") == token_id and not record.get("revoked_at"):
            record["revoked_at"] = _now()
            _save(data, home)
            return True
    return False


# ---- 登录限流 ----------------------------------------------------------
class Throttle:
    """按来源地址计失败次数；成功一次就清零。进程内状态，重启即失效。"""

    def __init__(self, max_failures: int = MAX_FAILURES, lock_seconds: int = LOCK_SECONDS,
                 clock=None):
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self.clock = clock or time.time
        self._state = {}

    def blocked(self, key: str) -> int:
        """还要等多少秒；0 表示可以试。"""
        entry = self._state.get(key)
        if not entry:
            return 0
        failures, last = entry
        if failures < self.max_failures:
            return 0
        remaining = int(self.lock_seconds - (self.clock() - last))
        if remaining <= 0:
            self._state.pop(key, None)
            return 0
        return remaining

    def fail(self, key: str) -> None:
        failures, _ = self._state.get(key, (0, 0))
        self._state[key] = (failures + 1, self.clock())

    def reset(self, key: str) -> None:
        self._state.pop(key, None)

    def clear(self) -> None:
        self._state.clear()


_THROTTLE = Throttle()


def throttle() -> Throttle:
    return _THROTTLE


# ---- 对外摘要 ----------------------------------------------------------
def describe(home: str | None = None) -> dict:
    """给 `/api/diagnose` 与命令行看的摘要：绝不回口令、密钥与令牌明文。"""
    data = _load(home)
    return {
        "enabled": bool((data.get("password") or {}).get("hash")),
        "path": auth_path(home),
        "password_updated_at": (data.get("password") or {}).get("updated_at"),
        "tokens": [item for item in list_tokens(home) if not item.get("revoked_at")],
        "token_count": len([item for item in list_tokens(home)
                            if not item.get("revoked_at")]),
    }
