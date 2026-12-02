"""MCP Server（stdio）：把 `app/mcp_tools.py` 的工具暴露给外部 agent。

协议实现的是最小子集：initialize / notifications/initialized / tools/list / tools/call / ping。
一行一个 JSON（MCP stdio 传输），日志一律走 stderr，stdout 只放协议消息。

运行：`python -m app.mcp [--runtime PATH]`
"""

from __future__ import annotations

import json
import sys

from . import __version__
from .mcp_client import BackendError, Client
from .mcp_tools import BY_NAME, TOOLS, ToolError

SERVER_INFO = {"name": "growth", "version": __version__}
PROTOCOL_VERSION = "2025-06-18"


class McpServer:
    """不直接依赖真实后端：`client_factory` 可以在测试里换成假客户端。"""

    def __init__(self, client_factory, out=None, err=None):
        self.client_factory = client_factory
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self._client = None

    # ---- 连接 --------------------------------------------------------
    def client(self):
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    # ---- 分发 --------------------------------------------------------
    def handle(self, message):
        """返回响应 dict；通知（无 id）返回 None。"""
        if not isinstance(message, dict):
            return _error(None, -32600, "请求必须是对象")
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}
        if request_id is None:
            return None  # 通知不需要响应
        if method == "initialize":
            return _ok(request_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            })
        if method == "ping":
            return _ok(request_id, {})
        if method == "tools/list":
            return _ok(request_id, {"tools": [
                {"name": tool["name"], "description": tool["description"],
                 "inputSchema": tool["inputSchema"]} for tool in TOOLS
            ]})
        if method == "tools/call":
            return self._call(request_id, params)
        return _error(request_id, -32601, "未知方法：%s" % method)

    def _call(self, request_id, params):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        tool = BY_NAME.get(name)
        if tool is None:
            return _error(request_id, -32602, "未知工具：%s" % name)
        if not isinstance(arguments, dict):
            return _error(request_id, -32602, "arguments 必须是对象")
        try:
            payload = tool["handler"](self.client(), arguments)
        except ToolError as exc:
            return _ok(request_id, _failure(exc.code, exc.detail))
        except BackendError as exc:
            return _ok(request_id, _failure(exc.code, exc.detail))
        except ValueError as exc:
            return _ok(request_id, _failure("E_VALIDATION", str(exc)))
        return _ok(request_id, {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "structuredContent": payload,
            "isError": False,
        })

    # ---- 主循环 ------------------------------------------------------
    def serve(self, stream=None):
        stream = stream or sys.stdin
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                self._emit(_error(None, -32700, "无法解析的 JSON"))
                continue
            response = self.handle(message)
            if response is not None:
                self._emit(response)

    def _emit(self, payload):
        self.out.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.out.flush()


def _ok(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _failure(code, detail):
    return {
        "content": [{"type": "text", "text": "%s: %s" % (code, detail)}],
        "structuredContent": {"error": {"code": code, "detail": detail}},
        "isError": True,
    }


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(prog="app.mcp", description="Growth MCP Server（stdio）")
    parser.add_argument("--runtime", default=None, help="运行时文件路径，默认用应用数据目录")
    parser.add_argument("--base-url", default=None, help="直连后端地址，绕过运行时文件")
    parser.add_argument("--token", default=None)
    args = parser.parse_args(argv)

    def factory():
        return Client(base_url=args.base_url, token=args.token, runtime_path=args.runtime)

    print("growth-mcp 已启动（stdio），等待 agent 连接", file=sys.stderr)
    McpServer(factory).serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
