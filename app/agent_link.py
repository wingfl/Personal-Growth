"""把本机 agent 接到 MCP Server 上（WP7）。

系统不内置 agent，也不代理 agent 的模型调用。这里只做三件小事：

1. **探测**：本机装了哪些常见 agent，配置文件在哪（Claude Code、Codex、Cursor、DSH）。
2. **生成片段**：一段 ``command + args + env`` 的 MCP 配置，指向 ``app.mcp``。
3. **写入**：写进目标配置文件；写入前备份，写入内容用标记包起来，重复执行不叠加。

只依赖标准库。YAML 不引第三方：DSH 那段用标记块追加纯文本，人也能看懂。
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sys
import time

from . import runtime

SERVER_NAME = "growth"
MARK_BEGIN = "# >>> growth: mcp bridge (machine written) >>>"
MARK_END = "# <<< growth: mcp bridge <<<"


class AgentLinkError(ValueError):
    """探测或写入失败，消息直接给人看。继承 ValueError 以便 HTTP 层按 400 返回。"""


# ---- 探测 ------------------------------------------------------------
def agents(home=None) -> list:
    """支持的 agent 清单；``paths`` 已展开 ``~``，DSH 支持通配。"""
    root = os.path.expanduser("~")
    base = os.path.abspath(home or root)

    def p(*parts):
        return os.path.join(base, *parts)

    return [
        {"id": "claude", "label": "Claude Code", "kind": "json",
         "key": "mcpServers",
         "paths": [p(".claude.json"), p(".claude", "settings.json")]},
        {"id": "codex", "label": "Codex", "kind": "toml",
         "paths": [p(".codex", "config.toml")]},
        {"id": "cursor", "label": "Cursor", "kind": "json",
         "key": "mcpServers",
         "paths": [p(".cursor", "mcp.json")]},
        {"id": "dsh", "label": "DeepSeek Harness", "kind": "yaml",
         "paths": _dsh_profiles(base)},
    ]


def _dsh_profiles(base) -> list:
    """DSH 的 profile 目录名由用户定，先找已有的，找不到用 desktop 兜底。"""
    found = sorted(glob.glob(os.path.join(base, ".dsh", "profiles", "*",
                                          "cordis.patch.yml")))
    if found:
        return found
    dirs = sorted(glob.glob(os.path.join(base, ".dsh", "profiles", "*")))
    profile = os.path.basename(dirs[0]) if dirs else "desktop"
    return [os.path.join(base, ".dsh", "profiles", profile, "cordis.patch.yml")]


def _target(spec):
    """第一个已存在的路径；都不存在就用第一个（新建）。"""
    for path in spec["paths"]:
        if os.path.exists(path):
            return path
    return spec["paths"][0] if spec["paths"] else ""


def _has_growth(agent, path) -> bool:
    """配置里是否已经有 growth 这一条。"""
    if not path or not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False
    if agent["kind"] == "json":
        try:
            data = json.loads(text)
        except ValueError:
            return False
        servers = data.get(agent["key"]) if isinstance(data, dict) else None
        return isinstance(servers, dict) and SERVER_NAME in servers
    if agent["kind"] == "toml":
        return "[mcp_servers.%s]" % SERVER_NAME in text
    return MARK_BEGIN in text


def _writable(path) -> bool:
    if not path:
        return False
    directory = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError:
        return False
    return os.access(directory, os.W_OK)


def detect(home=None) -> list:
    """列出本机 agent 与它们的连接状态。"""
    found = []
    for spec in agents(home):
        path = _target(spec)
        found.append({
            "id": spec["id"],
            "label": spec["label"],
            "kind": spec["kind"],
            "path": path,
            "exists": bool(path) and os.path.exists(path),
            "writable": _writable(path),
            "linked": _has_growth(spec, path),
        })
    return found


# ---- 连接信息 --------------------------------------------------------
def _launcher() -> tuple:
    """agent 该用什么命令拉起 MCP Server。

    开发态：``python -m app.mcp``（带 ``PYTHONPATH``，不依赖当前目录）。
    打包态（PyInstaller）：优先用同目录的 ``growth-mcp`` 可执行文件。
    """
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        directory = os.path.dirname(os.path.abspath(sys.executable))
        for name in ("growth-mcp.exe", "growth-mcp"):
            candidate = os.path.join(directory, name)
            if os.path.exists(candidate):
                return candidate, [], {}
        raise AgentLinkError("打包版里找不到 growth-mcp 可执行文件：%s" % directory)
    return sys.executable or "python", ["-m", "app.mcp"], {"PYTHONPATH": _repo_root()}


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def connection(home=None) -> dict:
    """``command`` / ``args`` / ``env``：写进 agent 配置的那三项。"""
    command, args, env = _launcher()
    dirs = runtime.app_dirs(home)
    env = dict(env)
    env["GROWTH_RUNTIME"] = dirs["runtime"]
    return {"command": command, "args": list(args), "env": env}


def remote_connection(base_url: str) -> dict:
    """服务器模式下的连接信息：MCP Server 仍跑在本机，只是后端换成远端地址。

    agent 的配置写在本机（用户自己的电脑），所以这里给的是本机可执行 + 两个环境变量：
    ``GROWTH_BASE_URL`` 指向服务器，``GROWTH_TOKEN`` 是服务器发的 API 令牌。
    令牌明文只在创建时显示一次，这里只留占位符，由用户自己粘贴。
    """
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise AgentLinkError("不知道服务器地址，无法生成远程连接片段")
    return {
        "command": "python",
        "args": ["-m", "app.mcp"],
        "env": {"GROWTH_BASE_URL": url, "GROWTH_TOKEN": "<粘贴服务器上的 API 令牌>"},
    }


# ---- 片段 ------------------------------------------------------------
def snippet(agent_id, home=None, conn=None) -> str:
    """给人看、也给人复制的配置片段。

    ``conn`` 不传时用本机模式（拉起本机 `app.mcp`、读本机 runtime.json）；
    服务器模式下由调用方传 :func:`remote_connection` 的结果。
    """
    spec = _spec(agent_id, home)
    conn = conn or connection(home)
    if spec["kind"] == "json":
        body = {"mcpServers": {SERVER_NAME: {
            "command": conn["command"],
            "args": conn["args"],
            "env": conn["env"],
        }}}
        return json.dumps(body, ensure_ascii=False, indent=2)
    if spec["kind"] == "toml":
        return "\n".join([
            "[mcp_servers.%s]" % SERVER_NAME,
            'command = "%s"' % conn["command"].replace("\\", "\\\\"),
            "args = [%s]" % ", ".join('"%s"' % a for a in conn["args"]),
            "",
            "[mcp_servers.%s.env]" % SERVER_NAME,
        ] + ['%s = "%s"' % (k, v.replace("\\", "\\\\")) for k, v in conn["env"].items()])
    return "\n".join([
        MARK_BEGIN,
        "- id: growth-mcp-bridge",
        "  disabled: false",
        "  config:",
        "    serverName: %s" % SERVER_NAME,
        "    transport: stdio",
        "    command: '%s'" % conn["command"],
        "    args: [%s]" % ", ".join(conn["args"]),
        "    failOnStartupError: false",
        "    env:",
    ] + ["      %s: '%s'" % (k, v) for k, v in conn["env"].items()] + [MARK_END])


def _spec(agent_id, home=None) -> dict:
    for spec in agents(home):
        if spec["id"] == agent_id:
            return spec
    raise AgentLinkError("不认识的 agent：%s（可选：%s）"
                         % (agent_id, "、".join(s["id"] for s in agents(home))))


# ---- 写入 ------------------------------------------------------------
def _backup(path) -> str:
    if not os.path.exists(path):
        return ""
    stamp = time.strftime("%Y%m%dT%H%M%S")
    backup = "%s.bak-%s" % (path, stamp)
    shutil.copy2(path, backup)
    return backup


def _write_atomic(path, text) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(tmp, path)


def _merge_json(path, key, conn) -> str:
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except ValueError as exc:
            raise AgentLinkError("%s 不是合法 JSON，没敢改：%s" % (path, exc))
    if not isinstance(data, dict):
        raise AgentLinkError("%s 的顶层不是对象，没敢改" % path)
    servers = data.get(key)
    if not isinstance(servers, dict):
        servers = {}
    existed = SERVER_NAME in servers
    entry = servers.get(SERVER_NAME) if existed else None
    if existed and entry == {"command": conn["command"], "args": conn["args"],
                             "env": conn["env"]}:
        return "already"
    servers[SERVER_NAME] = {"command": conn["command"], "args": conn["args"],
                            "env": conn["env"]}
    data[key] = servers
    _write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return "updated" if existed else "added"


def _merge_toml(path, conn) -> str:
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    head = "[mcp_servers.%s]" % SERVER_NAME
    if head in text:
        # 已有该段：整段替换（段头到下一个段头之前）
        lines = text.splitlines()
        start = next(i for i, line in enumerate(lines) if line.strip() == head)
        end = len(lines)
        for i in range(start + 1, len(lines)):
            if lines[i].startswith("[") and not lines[i].startswith("[mcp_servers.%s." % SERVER_NAME):
                end = i
                break
        rest = "\n".join(lines[:start] + lines[end:])
        text = rest
        state = "updated"
    else:
        state = "added"
    block = _toml_block(conn)
    joined = (text.rstrip("\n") + "\n\n" + block + "\n") if text.strip() else block + "\n"
    _write_atomic(path, joined)
    return state


def _toml_block(conn) -> str:
    lines = ["[mcp_servers.%s]" % SERVER_NAME,
             'command = "%s"' % conn["command"].replace("\\", "\\\\"),
             "args = [%s]" % ", ".join('"%s"' % a for a in conn["args"]),
             "",
             "[mcp_servers.%s.env]" % SERVER_NAME]
    for key, value in conn["env"].items():
        lines.append('%s = "%s"' % (key, value.replace("\\", "\\\\")))
    return "\n".join(lines)


def _merge_yaml(path, conn) -> str:
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    block = _yaml_block(conn)
    if MARK_BEGIN in text and MARK_END in text:
        head, _, tail = text.partition(MARK_BEGIN)
        _, _, rest = tail.partition(MARK_END)
        _write_atomic(path, head.rstrip("\n") + "\n" + block + "\n" + rest.lstrip("\n"))
        return "updated"
    if text.strip():
        _write_atomic(path, text.rstrip("\n") + "\n\n" + block + "\n")
    else:
        _write_atomic(path, block + "\n")
    return "added"


def _yaml_block(conn) -> str:
    lines = [MARK_BEGIN,
             "- id: growth-mcp-bridge",
             "  disabled: false",
             "  config:",
             "    serverName: %s" % SERVER_NAME,
             "    transport: stdio",
             "    command: '%s'" % conn["command"],
             "    args: [%s]" % ", ".join(conn["args"]),
             "    failOnStartupError: false",
             "    env:"]
    for key, value in conn["env"].items():
        lines.append("      %s: '%s'" % (key, value))
    lines.append(MARK_END)
    return "\n".join(lines)


def install(agent_id, home=None, dry_run=False) -> dict:
    """把 growth 写进某个 agent 的配置；返回改了什么、备份在哪。"""
    spec = _spec(agent_id, home)
    path = _target(spec)
    if not path:
        raise AgentLinkError("找不到 %s 的配置文件" % spec["label"])
    conn = connection(home)
    if dry_run:
        return {"agent": agent_id, "path": path, "state": "dry_run",
                "backup": "", "snippet": snippet(agent_id, home)}
    backup = _backup(path)
    if spec["kind"] == "json":
        state = _merge_json(path, spec["key"], conn)
    elif spec["kind"] == "toml":
        state = _merge_toml(path, conn)
    else:
        state = _merge_yaml(path, conn)
    return {"agent": agent_id, "path": path, "state": state, "backup": backup,
            "snippet": snippet(agent_id, home)}


# ---- 状态汇总 --------------------------------------------------------
def remote_status(base_url, token_count=0) -> dict:
    """服务器模式：不探测容器里的 agent（那里没有），直接给可复制的远程片段。

    agent 跑在用户自己的电脑上，配置也得写在那台机器；服务器只提供接口和令牌。
    所以这里把「连接」降级成「复制片段」：给出四种 agent 的片段，用户自己贴到本机配置里。
    """
    try:
        conn = remote_connection(base_url)
    except AgentLinkError as exc:
        return {"ok": False, "error": str(exc), "mode": "remote", "agents": [],
                "installed": [], "linked": [], "runtime": "", "running": True,
                "backend": base_url, "command": "python", "primary": "dsh",
                "snippet": "", "snippets": {}, "remote": True, "token_count": token_count}
    found = []
    for spec in agents():
        found.append({
            "id": spec["id"],
            "label": spec["label"],
            "kind": spec["kind"],
            "path": "",
            "exists": False,
            "writable": False,
            "linked": False,
        })
    snippets = {spec["id"]: snippet(spec["id"], conn=conn) for spec in found}
    return {
        "ok": True,
        "mode": "remote",
        "remote": True,
        "agents": found,
        "installed": [],
        "linked": [],
        "runtime": "",
        "running": True,
        "backend": base_url,
        "command": conn["command"],
        "primary": "dsh",
        "snippet": snippets["dsh"],
        "snippets": snippets,
        "token_count": token_count,
        "note": "agent 跑在你自己的电脑上：把片段贴到本机 agent 配置里，"
                "GROWTH_TOKEN 换成服务器上发的 API 令牌。",
    }


def status(home=None, base_url=None, token_count=0) -> dict:
    """给界面用：装了哪些 agent、连没连、片段长什么样。

    ``base_url`` 有值表示服务部署在远端（Docker/服务器）：本机探测没有意义，
    直接走 :func:`remote_status`，只给可复制的片段。
    """
    if base_url:
        return remote_status(base_url, token_count=token_count)
    found = detect(home)
    try:
        conn = connection(home)
    except AgentLinkError as exc:
        return {"ok": False, "error": str(exc), "agents": found,
                "runtime": runtime.app_dirs(home)["runtime"], "snippet": ""}
    dirs = runtime.app_dirs(home)
    info = runtime.read_runtime(dirs["runtime"], alive_only=True)
    primary = "dsh" if any(a["id"] == "dsh" and a["exists"] for a in found) else "claude"
    return {
        "ok": True,
        "mode": "local",
        "agents": found,
        "installed": [a["id"] for a in found if a["exists"]],
        "linked": [a["id"] for a in found if a["linked"]],
        "runtime": dirs["runtime"],
        "running": bool(info),
        "backend": (info or {}).get("url"),
        "command": conn["command"],
        "primary": primary,
        "snippet": snippet(primary, home),
        "snippets": {a["id"]: snippet(a["id"], home) for a in found},
    }
