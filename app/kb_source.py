# -*- coding: utf-8 -*-
"""MCP 知识库数据源：把 AnythingLLM 里的工作产出拉进档案库。

用户的工作产出（周报、月报、项目文档）都沉淀在服务器上的 AnythingLLM 知识库里。
这个模块把知识库当成**唯一数据源**，直接读它的文档存储卷，拿到每份文档的全文
（`pageContent`），再走现有的导入链路落成 `source_document` + `source_fragment`。

为什么读存储卷而不是走 HTTP API：

- AnythingLLM 的 HTTP 接口只有「搜索片段」，拿不到整篇全文；
- 存储卷里的 `<id>-<标题>.json` 就是导入时的原文，字段稳定（`title` / `pageContent` /
  `published` / `url`）；
- 不需要密钥、不依赖 AnythingLLM 进程是否在跑，只要卷挂得到。

本模块只依赖标准库。部署形态下由 `docker cp` 或只读挂载把卷暴露给应用容器。
"""

from __future__ import annotations

import json
import os
import re

from . import importers

# 周报 / 月报的标题特征。文档标题形如「工作周报（11月27日）.md」「工作月报（11月）.md」
WEEKLY_PATTERN = re.compile(r"周报")
MONTHLY_PATTERN = re.compile(r"月报")


class KbSourceError(ValueError):
    """知识库目录不可读、文档格式不对等，消息直接给人看。"""


def default_docs_dir() -> str:
    """知识库文档目录：界面配置 > 环境变量 > 容器约定路径。

    顺序是刻意的：页面上配的值最贴近用户当下的意图，
    环境变量留给部署脚本，最后才回落到容器内约定位置。
    """
    from . import config as config_module

    configured = ((config_module.load().get("knowledge") or {}).get("docs_dir") or "").strip()
    if configured:
        return os.path.abspath(configured)
    override = os.environ.get("GROWTH_KB_DIR")
    if override:
        return os.path.abspath(override)
    # 容器内约定：AnythingLLM 的存储卷只读挂到 /kb，
    # 文档正文在它的 documents/custom-documents 子目录里。
    candidate = "/kb/documents/custom-documents"
    if os.path.isdir(candidate):
        return candidate
    return "/kb"


def _iter_files(root):
    for name in sorted(os.listdir(root)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        yield path


def _load(path):
    """读一份 AnythingLLM 文档；坏文件跳过而不是整体失败。"""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    text = data.get("pageContent")
    if not isinstance(text, str) or not text.strip():
        return None
    return data


def _strip_suffix(title: str) -> str:
    """标题去掉扩展名，保留中文括号里的期间。"""
    name = os.path.basename(title or "").strip()
    for suffix in (".md", ".txt", ".pdf", ".docx"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return name


def _norm_title(title: str) -> str:
    """把「工作周报11月20日」和「工作周报（11月20日）」归一成同一个键。"""
    name = _strip_suffix(title)
    name = re.sub(r"[（(]\s*", "（", name)
    name = re.sub(r"\s*[）)]", "）", name)
    name = re.sub(r"\s+", "", name)
    return name


def classify(title: str) -> str | None:
    """按标题判断是不是周报/月报；不是就返回 None。"""
    if WEEKLY_PATTERN.search(title):
        return "weekly_report"
    if MONTHLY_PATTERN.search(title):
        return "monthly_report"
    return None


def probe(docs_dir=None) -> dict:
    """看一眼这个目录能不能用：存在吗、有几份、什么类型。不写库、不抛异常。

    界面「测试连接」用：路径填错时给出人能看懂的原因，而不是 500。
    """
    root = os.path.abspath(docs_dir or default_docs_dir())
    out = {"path": root, "exists": os.path.isdir(root), "readable": False,
           "total": 0, "reports": 0, "others": 0, "error": ""}
    if not out["exists"]:
        out["error"] = "目录不存在"
        return out
    try:
        os.listdir(root)
        out["readable"] = True
    except OSError as exc:
        out["error"] = "目录不可读：%s" % exc
        return out
    try:
        items = scan(root)
    except KbSourceError as exc:
        out["error"] = str(exc)
        return out
    out["total"] = len(items)
    out["reports"] = len([item for item in items if item["doc_type"]])
    out["others"] = out["total"] - out["reports"]
    out["sample"] = [{"title": item["title"], "doc_type": item["doc_type"],
                      "chars": len(item["text"])} for item in items[:8]]
    return out


def scan(docs_dir=None, only_reports=False) -> list:
    """列出知识库里的文档（默认只要周报月报）。

    返回 `[{title, doc_type, text, url, published, path}]`，按标题排序。
    """
    root = os.path.abspath(docs_dir or default_docs_dir())
    if not os.path.isdir(root):
        raise KbSourceError(
            "知识库目录不存在：%s\n"
            "把 AnythingLLM 的 documents 卷挂进来，或设 GROWTH_KB_DIR 指向它" % root)
    # AnythingLLM 同一篇会被重复上传（标题带不带 .md 各存一份），
    # 按归一后的标题分组，每组只留正文最长的那份。
    best = {}
    for path in _iter_files(root):
        data = _load(path)
        if data is None:
            continue
        title = _strip_suffix(data.get("title") or os.path.basename(path))
        doc_type = classify(title)
        if only_reports and doc_type is None:
            continue
        row = {
            "title": title,
            "doc_type": doc_type,
            "text": data["pageContent"],
            "url": data.get("url") or "",
            "published": data.get("published") or "",
            "path": path,
        }
        key = _norm_title(title)
        prev = best.get(key)
        if prev is None or len(row["text"]) > len(prev["text"]):
            best[key] = row
    out = sorted(best.values(), key=lambda row: _norm_title(row["title"]))
    return out


def _period_from_title(title: str):
    """从标题推断期间。返回 (month, day_or_None, precision)。

    标题写法有三种：
    - `工作周报（5月10）`   —— 周报，括号里是「月+日」，没有「日」字
    - `工作周报（11月20日）` —— 同上，带「日」字
    - `工作月报（11月）`    —— 月报，只有月
    周报的期间是「那一周」，月报才是整月。
    """
    day = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?", title)
    if day:
        return int(day.group(1)), int(day.group(2)), "day"
    month_only = re.search(r"(\d{1,2})\s*月", title)
    if month_only:
        return int(month_only.group(1)), None, "month"
    return None, None, None


def _resolve_period(title: str, published: str, year_hint=None):
    """标题只有「月/日」没有年份，用导入时间或显式年份补上。"""
    month, dom, precision = _period_from_title(title)
    if month is None:
        return None, None
    year = year_hint
    if year is None:
        match = re.search(r"(\d{4})", published or "")
        if match:
            year = int(match.group(1))
    if year is None:
        import datetime as dt
        year = dt.date.today().year
    import calendar
    import datetime as dt
    if precision == "month":
        last = calendar.monthrange(year, month)[1]
        return ("%04d-%02d-01" % (year, month), "%04d-%02d-%02d" % (year, month, last))
    # 周报：括号里那天所在的那一周（周一到周日），不是整月
    anchor = dt.date(year, month, dom)
    monday = anchor - dt.timedelta(days=anchor.weekday())
    sunday = monday + dt.timedelta(days=6)
    return monday.isoformat(), sunday.isoformat()


def import_all(store, docs_dir=None, only_reports=False, duplicate_handling="new_version",
               year_hint=None, dry_run=False) -> dict:
    """把知识库里的文档全部导入档案库，返回逐条结果与汇总。"""
    docs = scan(docs_dir, only_reports=only_reports)
    results = []
    imported = duplicated = failed = 0
    for item in docs:
        start, end = _resolve_period(item["title"], item["published"], year_hint)
        record = {"title": item["title"], "doc_type": item["doc_type"],
                  "period_start": start, "period_end": end}
        if dry_run:
            record["status"] = "dry_run"
            results.append(record)
            continue
        try:
            outcome = importers.import_text(
                store, item["title"], item["text"],
                doc_type=item["doc_type"], source_channel="mcp_kb",
                duplicate_handling=duplicate_handling,
                period_start=start, period_end=end,
                external_id=item["url"] or None,
                external_url=item["url"] or None,
                fmt="markdown")
        except Exception as exc:  # noqa: BLE001 - 单篇失败不该中断整批
            record.update(status="failed", error="%s: %s" % (type(exc).__name__, exc))
            failed += 1
            results.append(record)
            continue
        record.update(status=outcome.get("status"),
                      document_id=outcome.get("document_id"),
                      fragment_count=outcome.get("fragment_count"),
                      version_no=outcome.get("version_no"))
        if outcome.get("status") == "imported":
            imported += 1
        elif outcome.get("status") == "duplicate":
            duplicated += 1
        results.append(record)
    if not dry_run:
        store.commit()
    return {"total": len(docs), "imported": imported, "duplicated": duplicated,
            "failed": failed, "items": results}
