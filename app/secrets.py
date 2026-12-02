# -*- coding: utf-8 -*-
"""本机密钥存储：Windows DPAPI / macOS Keychain / 兜底 0600 文件。

只做一件事：``(名字 → 密文)`` 的存取。名字用稳定标识（如 ``llm_api_key``），
值永远不进 ``config.json``、不进导出包、不进日志——任何对外结构只回掩码。

三个后端：

- ``dpapi``（Windows）：``CryptProtectData`` 用当前用户态派生密钥加密，密文存
  ``<home>/secret.bin``；换用户或换机器解不开，这是期望行为。
- ``keychain``（macOS）：``security add-generic-password`` 写入系统钥匙串。
- ``file``（兜底）：``<home>/secret.bin`` 存明文，文件权限收到 0600。
  这一档不加密，``backend()`` 会把实情报给 ``/api/diagnose``，不假装安全。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys

from . import runtime

SECRET_FILE = "secret.bin"
SERVICE = "Growth"
SCHEMA = 1


class SecretError(Exception):
    """存取密钥失败。调用方按「没有密钥」处理，不把异常细节带到界面上。"""


# ---- 位置与后端 --------------------------------------------------------
def secret_path(home: str | None = None) -> str:
    return os.path.join(os.path.abspath(home or runtime.default_home()), SECRET_FILE)


def backend(home: str | None = None) -> str:
    """当前会用哪个后端。file 档是明文，调用方要据此在界面上如实说明。"""
    if sys.platform == "win32":
        return "dpapi"
    if sys.platform == "darwin":
        return "keychain"
    return "file"


def describe(home: str | None = None) -> dict:
    """给 /api/diagnose 与界面看的摘要：后端、路径、有哪些名字。绝不回值。"""
    return {
        "backend": backend(home),
        "path": secret_path(home) if backend(home) != "keychain" else None,
        "service": SERVICE if backend(home) == "keychain" else None,
        "names": sorted(_read_store(home).get("entries", {})) if backend(home) != "keychain" else _keychain_names(),
    }


# ---- 文件型存储（dpapi 与 file 共用一份 JSON）---------------------------
def _read_store(home: str | None = None) -> dict:
    path = secret_path(home)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"schema": SCHEMA, "entries": {}}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {"schema": SCHEMA, "entries": {}}
    data.setdefault("schema", SCHEMA)
    return data


def _write_store(store: dict, home: str | None = None) -> None:
    path = secret_path(home)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(store, handle, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass  # Windows 的 chmod 只是近似，单用户机器靠 ACL 兜底
    os.replace(tmp, path)


# ---- Windows DPAPI -----------------------------------------------------
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    if not data:
        return b""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 0,
                                      ctypes.byref(result))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0,
                                        ctypes.byref(result))
    if not ok:
        raise SecretError("DPAPI 调用失败（错误码 %s）" % ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


# ---- macOS Keychain ----------------------------------------------------
def _keychain_names() -> list:
    try:
        out = subprocess.run(["security", "dump-keychain"], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('"acct"') and SERVICE in line:
            names.append(line.rsplit("=", 1)[-1].strip().strip('"'))
    return sorted(set(names))


def _keychain(action: str, name: str, value: str | None = None) -> str | None:
    account = "%s:%s" % (SERVICE, name)
    if action == "set":
        args = ["security", "add-generic-password", "-a", account, "-s", SERVICE,
                "-w", value or "", "-U"]
    elif action == "get":
        args = ["security", "find-generic-password", "-a", account, "-s", SERVICE, "-w"]
    else:
        args = ["security", "delete-generic-password", "-a", account, "-s", SERVICE]
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SecretError("调用 security 失败：%s" % exc) from exc
    if done.returncode != 0:
        return None
    return done.stdout.strip() if action == "get" else ""


# ---- 对外接口 ----------------------------------------------------------
def get(name: str, home: str | None = None) -> str | None:
    """读一个密钥；读不到返回 None（调用方继续往别的来源找）。"""
    if not name:
        return None
    if backend(home) == "keychain":
        return _keychain("get", name) or None
    raw = _read_store(home).get("entries", {}).get(name)
    if not raw:
        return None
    try:
        blob = base64.b64decode(raw)
    except (ValueError, TypeError):
        return None
    if backend(home) == "dpapi":
        try:
            return _dpapi(blob, protect=False).decode("utf-8")
        except (SecretError, UnicodeDecodeError):
            return None  # 换了机器/用户，密文解不开：当作没有
    return blob.decode("utf-8", "replace") or None


def set(name: str, value: str, home: str | None = None) -> dict:
    """写一个密钥，返回写到了哪里（不含值）。"""
    if not name:
        raise SecretError("密钥名不能为空")
    if backend(home) == "keychain":
        _keychain("set", name, value)
        return {"backend": "keychain", "name": name}
    store = _read_store(home)
    if backend(home) == "dpapi":
        blob = _dpapi(value.encode("utf-8"), protect=True)
    else:
        blob = value.encode("utf-8")
    store.setdefault("entries", {})[name] = base64.b64encode(blob).decode("ascii")
    store["schema"] = SCHEMA
    store["backend"] = backend(home)
    _write_store(store, home)
    return {"backend": backend(home), "name": name, "path": secret_path(home)}


def delete(name: str, home: str | None = None) -> bool:
    """删掉一个密钥；本来就没有返回 False。"""
    if backend(home) == "keychain":
        return _keychain("delete", name) is not None
    store = _read_store(home)
    entries = store.get("entries", {})
    if name not in entries:
        return False
    entries.pop(name, None)
    _write_store(store, home)
    return True
