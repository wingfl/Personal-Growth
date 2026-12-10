# -*- coding: utf-8 -*-
"""一键启动本地界面：构建（必要时）→ 起服务 → 打开浏览器。

双击根目录的「启动个人成长档案.cmd」即可；也可以在命令行执行：

    python tools/launch_ui.py

默认读 data/growth.db，端口 8765；被占用时自动往后找空闲端口。
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import urllib.request
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import runtime  # noqa: E402
from app.web import make_server  # noqa: E402


def port_occupied(port: int, host: str = "127.0.0.1") -> bool:
    """端口上是否已经有东西在服务。

    只做 bind 探测是不够的：Windows 上带 SO_REUSEADDR 的 bind 在端口已被监听时也会成功，
    于是新进程「启动成功」，浏览器却被老进程接走——表现就是新路由 404。
    这里改成连一下：能连上就说明被别人占着。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        try:
            probe.connect((host, port))
        except OSError:
            return False
        return True


def free_port(start: int, host: str = "127.0.0.1") -> int:
    for port in range(start, start + 20):
        if port_occupied(port, host):
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((host, port))
            except OSError:
                continue
            return port
    print(f"[启动] 从 {start} 起连续 20 个端口都被占用，改用系统分配的端口。")
    return 0


def healthy(url: str, timeout: float = 3.0) -> bool:
    """真的问一句 /api/health：确认接走请求的是刚起的这个进程，而不是残留的老实例。"""
    try:
        with urllib.request.urlopen(url + "api/health", timeout=timeout) as response:
            return response.status == 200 and b'"ok"' in response.read(200)
    except Exception:
        return False


def ensure_dist() -> None:
    dist = ROOT / "web" / "dist" / "index.html"
    if dist.exists():
        return
    print("[启动] 第一次运行，需要构建前端（npm install + build）……")
    web = ROOT / "web"
    if not (web / "node_modules").exists():
        subprocess.run(["npm", "install", "--no-fund", "--no-audit"], cwd=web, check=True)
    subprocess.run(["npm", "run", "build"], cwd=web, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="启动个人成长档案本地界面")
    ap.add_argument("--db", default=str(ROOT / "data" / "growth.db"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    ensure_dist()
    port = free_port(args.port)
    # 与 `python -m app.web --port 0 --token` 同一套握手：写 runtime.json，
    # MCP Server 靠它找到后端，不用把端口和令牌写死在 agent 配置里。
    token = runtime.new_token()
    server = make_server(args.db, port, token=token)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, name="web", daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}/"
    if not healthy(url):
        # 端口上还有残留实例在应答：换成系统分配的端口，避免浏览器打开的是老进程
        print(f"[启动] {port} 端口被残留进程占用，改用随机端口。")
        server.shutdown()
        server.server_close()
        server = make_server(args.db, 0, token=token)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, name="web", daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{port}/"

    runtime_path = runtime.app_dirs()["runtime"]
    runtime.write_runtime(runtime_path, {
        "port": port, "token": token, "url": url, "db": str(args.db),
        "pid": os.getpid(),
    })
    print(f"[启动] 界面已就绪：{url}")
    print(f"[启动] 数据库：{args.db}")
    print(f"[启动] agent 接入：{runtime_path}")
    print("[启动] 关闭这个窗口或按 Ctrl+C 结束。")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[退出] 正在关闭……")
        server.shutdown()
    finally:
        runtime.clear_runtime(runtime_path, pid=os.getpid())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
