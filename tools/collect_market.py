"""一键采集就业市场样本：调用 collector 抓取，再把最新的 JSONL 入库。

用法：
    python tools/collect_market.py                # 默认智联、杭州、12 个互联网产品方向
    python tools/collect_market.py --city 上海    # 换城市（智联只有内置城市才有 id）
    python tools/collect_market.py --pages 1 --delay 800
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_ROLES = "产品经理,AI产品经理,数据产品经理,B端产品经理,平台产品经理,系统产品经理,高级产品经理,SaaS产品经理,中台产品经理,ERP产品经理,游戏产品经理,工具产品经理"


def main() -> int:
    parser = argparse.ArgumentParser(description="采集招聘岗位样本并入库")
    parser.add_argument("--db", default=str(ROOT / "data" / "growth.db"))
    parser.add_argument("--platform", default="zhaopin")
    parser.add_argument("--city", default="杭州")
    parser.add_argument("--roles", default=DEFAULT_ROLES)
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--delay", type=int, default=1000)
    parser.add_argument("--skip-collect", action="store_true", help="只入库 data/market/raw 下最新的文件")
    args = parser.parse_args()

    if not args.skip_collect:
        node = shutil.which("node")
        if not node:
            print("没找到 Node.js，请先安装（采集器需要 Node 18+）。")
            return 1
        cmd = [node, "run.js", "--platform", args.platform, "--city", args.city,
               "--roles", args.roles, "--pages", str(args.pages), "--delay", str(args.delay)]
        print(f"采集：{args.platform} / {args.city} / {args.roles}（{args.pages} 页）")
        result = subprocess.run(cmd, cwd=str(ROOT / "collector"))
        if result.returncode != 0:
            print("采集失败，未入库。")
            return result.returncode

    files = sorted((ROOT / "data" / "market" / "raw").rglob("*.jsonl"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        print("没有找到采集结果文件（data/market/raw/**/*.jsonl）。")
        return 1
    latest = files[0]
    print(f"入库：{latest.relative_to(ROOT)}")

    sys.path.insert(0, str(ROOT))
    from app.market import analyze, ingest  # noqa: E402
    from app.store import Store  # noqa: E402

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    store = Store(str(db))
    try:
        result = ingest(store, str(latest))
        print(f"新增 {result['created']} 条，更新 {result['updated']} 条，跳过 {result['skipped']} 条。")
        data = analyze(store, city=args.city)
        pool = data.get("pool") or {}
        if pool.get("samples"):
            print(f"样本 {data['samples']} 条｜薪资范围 {pool['min']} – {pool['max']}｜"
                  f"写明薪资的 {pool['samples']} 条")
    finally:
        store.close()

    print("完成。打开界面「市场定位」即可看到最新位置。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
