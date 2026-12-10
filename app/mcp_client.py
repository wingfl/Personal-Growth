"""MCP Server 用的小 HTTP 客户端：读 runtime.json，带令牌访问后端。

只依赖标准库（`urllib`），与 `app/` 的零依赖约定一致。连接信息优先来自运行时文件，
其次来自显式参数或环境变量——顺序与外壳启动 sidecar 的方式一致。

连服务器上的实例时没有 runtime.json：用 `GROWTH_BASE_URL` + `GROWTH_TOKEN`
（服务器上用 `python -m app.cli auth token create` 发一个 API 令牌）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import runtime


class BackendError(RuntimeError):
    """后端没起来、超时、或返回了错误状态。"""

    def __init__(self, code: str, detail: str):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


class Client:
    def __init__(self, base_url: str | None = None, token: str | None = None,
                 runtime_path: str | None = None, timeout: float = 15.0,
                 retries: int = 1):
        self.timeout = timeout
        self.retries = retries
        self.runtime_path = (
            runtime_path
            or os.environ.get("GROWTH_RUNTIME")
            or runtime.app_dirs()["runtime"]
        )
        info = runtime.read_runtime(self.runtime_path, alive_only=True) or {}
        self.base_url = (base_url or os.environ.get("GROWTH_BASE_URL")
                         or info.get("url") or "").rstrip("/")
        self.token = (token or os.environ.get("GROWTH_TOKEN")
                      or os.environ.get("GROWTH_API_TOKEN") or info.get("token"))
        if not self.base_url:
            raise BackendError(
                "E_BACKEND",
                "找不到运行中的后端：%s 不存在或进程已退出；连服务器时请设 "
                "GROWTH_BASE_URL 与 GROWTH_TOKEN" % self.runtime_path)

    # ---- 基础请求 ----------------------------------------------------
    def _request(self, path, params=None, method="GET", body=None, timeout=None):
        url = self.base_url + path
        if params:
            clean = {key: value for key, value in params.items() if value is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        last = None
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                    return json.loads(response.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as exc:
                payload = {}
                try:
                    payload = json.loads(exc.read().decode("utf-8") or "{}")
                except ValueError:
                    pass
                if exc.code == 401:
                    raise BackendError("E_AUTH", "后端拒绝了访问令牌") from exc
                if exc.code >= 500:
                    raise BackendError("E_BACKEND", payload.get("detail") or "后端错误 %d" % exc.code) from exc
                raise BackendError("E_VALIDATION",
                                   payload.get("detail") or "请求被拒绝（%d）" % exc.code) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
                if attempt < self.retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
        raise BackendError("E_BACKEND", "连不上后端 %s：%s" % (self.base_url, last))

    def get(self, path, params=None):
        return self._request(path, params=params)

    def post(self, path, body=None, timeout=None):
        return self._request(path, method="POST", body=body if body is not None else {},
                             timeout=timeout)

    def delete(self, path):
        return self._request(path, method="DELETE")
