"""运行时握手：随机端口、一次性 token、``runtime.json``。

外壳（Tauri）与 MCP server 都从这里拿连接信息，避免把端口和凭据写死在脚本里：

    python -m app.web --port 0 --token <token>

服务启动后把 ``{"pid","port","token","started_at","url"}`` 写到 ``runtime.json``，
进程退出时删掉；读取方拿到 port/token 就能连，不需要问用户。
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time

APP_NAME = "Growth"
RUNTIME_NAME = "runtime.json"


def default_home() -> str:
    """应用数据目录：Windows 用 %APPDATA%，macOS 用 Application Support，Linux 用 XDG。"""
    override = os.environ.get("GROWTH_HOME")
    if override:
        return os.path.abspath(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_NAME)


def app_dirs(home: str | None = None) -> dict:
    """数据库、日志、配置、运行时文件的位置，一次算清，避免各处拼路径。"""
    root = os.path.abspath(home or default_home())
    data = os.path.join(root, "data")
    return {
        "home": root,
        "data": data,
        "logs": os.path.join(root, "logs"),
        "config": os.path.join(root, "config.json"),
        "runtime": os.path.join(root, RUNTIME_NAME),
        "db": os.path.join(data, "growth.db"),
    }


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def write_runtime(path: str, info: dict) -> dict:
    """原子写入：先写临时文件再 replace，读的一方永远看不到半截 JSON。"""
    payload = dict(info)
    payload.setdefault("pid", os.getpid())
    payload.setdefault("started_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass  # Windows 的 chmod 只是近似；单用户机器靠 ACL 兜底
    os.replace(tmp, path)
    return payload


def pid_alive(pid) -> bool:
    """判断进程是否还活着；Windows 用 ctypes 探测，其它平台用信号 0。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_runtime(path: str, alive_only: bool = False) -> dict | None:
    """读不到、坏掉、不是对象都返回 None——调用方按「后端没起来」处理。

    ``alive_only=True`` 时再确认 pid 还在：进程被强杀会留下过期的 runtime.json，
    外壳与 MCP 用这个参数避免连到一个已死的端口。
    """
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if alive_only and not pid_alive(data.get("pid")):
        return None
    return data


def clear_runtime(path: str, pid: int | None = None) -> bool:
    """退出时收尾；pid 不匹配说明文件已被别的进程接管，不删。"""
    data = read_runtime(path)
    if data is None:
        return False
    if pid is not None and data.get("pid") != pid:
        return False
    try:
        os.remove(path)
    except OSError:
        return False
    return True
