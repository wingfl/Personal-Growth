# -*- coding: utf-8 -*-
"""Web 界面：静态页 + JSON API（读 + 少量同源写接口）。

形态：`python -m app.web --db data/growth.db --port 8765`
- 默认只监听 127.0.0.1；放到服务器上时用 `--host 0.0.0.0` 并先设访问口令；
- 访问控制三档（见 `app/auth.py`）：浏览器走签名 Cookie 会话，脚本与 MCP 走
  `Authorization: Bearer <API 令牌>`，本地外壳走启动时的一次性 token。
  没设口令时保持原来的「本机单用户、不登录」行为；
- 不直接写档案事实。写接口只有四类：
  1. 「场景」——身份、目标岗位、履历（POST/PATCH/DELETE）。它们是分析时的输入参数，
     不是档案事实；
  2. 「模型服务」——`/api/llm` 保存配置与密钥（密钥进系统钥匙串）；
  3. 「agent 投稿」（WP2）——`/api/documents/import` 导入资料、`/api/items/propose`
     把候选落成 pending 建议。建议要用户确认才会变成事项；
  4. 「连接 agent」（WP7）——`/api/agent-link` 只改本机 agent 的配置文件
     （写前备份、用标记块包裹），不碰档案库；
- 审核建议（确认/驳回）、批量导入、备份仍以 CLI 为准；
- 写接口只接受同源请求（校验 Origin），避免本地服务被任意网页当成写入端点；
- 只用标准库（http.server / json / datetime），产品代码仍零第三方依赖。

接口清单见 docs/模块与接口.md 第 2.15 节（实现以源码为准，UI设计方案第 8.3 节为首版记录）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from . import ai_insight
from . import analysis_ai
from . import agent_link as agent_link_module
from . import auth as auth_module
from . import config as config_module
from . import importers
from . import role_template as role_template_module
from . import secrets as secrets_module
from .extract import ENGINE_FIELDS, IGNORED_KEYS, NAME_FIELD
from .extract import Extraction, ExtractError
from .ids import now_iso
from .model_meta import Model as ModelMeta
from .model_meta import ValidationError
from . import llm as llm_module
from . import runtime
from .store import Conflict, ModelError, NotFound, Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIST = os.path.join(ROOT, "web", "dist")
APP_VERSION = __version__

LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录 · 个人成长档案</title>
<style>
  :root { color-scheme: light dark; }
  body { margin:0; min-height:100vh; display:grid; place-items:center;
         font:15px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
         background:#f7f7f9; color:#111; }
  @media (prefers-color-scheme: dark) { body { background:#0e0e11; color:#f2f2f5; } }
  form { width:min(360px,88vw); padding:28px; border-radius:14px; background:#fff;
         box-shadow:0 12px 40px rgba(0,0,0,.10); }
  @media (prefers-color-scheme: dark) { form { background:#17171c; box-shadow:0 12px 40px rgba(0,0,0,.5); } }
  h1 { margin:0 0 4px; font-size:19px; }
  p.sub { margin:0 0 20px; font-size:13px; opacity:.65; }
  label { display:block; font-size:13px; margin:14px 0 6px; opacity:.8; }
  input[type=password] { width:100%; box-sizing:border-box; height:40px; padding:0 12px;
         border-radius:9px; border:1px solid rgba(127,127,127,.4); background:transparent;
         color:inherit; font-size:15px; }
  input[type=password]:focus { outline:2px solid rgba(99,91,255,.35); border-color:#635bff; }
  .row { display:flex; align-items:center; gap:8px; margin-top:14px; font-size:13px; opacity:.85; }
  button { width:100%; height:40px; margin-top:18px; border:0; border-radius:9px;
         background:#635bff; color:#fff; font-size:15px; cursor:pointer; }
  button:disabled { opacity:.6; cursor:default; }
  .err { margin-top:14px; font-size:13px; color:#c02626; min-height:20px; }
</style>
</head>
<body>
<form id="f" autocomplete="on">
  <h1>个人成长档案</h1>
  <p class="sub">输入访问口令后进入（v{{APP_VERSION}}）</p>
  <label for="p">访问口令</label>
  <input id="p" type="password" autocomplete="current-password" required autofocus>
  <div class="row"><input id="r" type="checkbox"> 记住我（30 天）</div>
  <button id="b" type="submit">进入</button>
  <div class="err" id="e"></div>
</form>
<script>
document.getElementById("f").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = document.getElementById("b");
  const error = document.getElementById("e");
  button.disabled = true; error.textContent = "";
  try {
    const BASE = "{{BASE}}";
    const reply = await fetch(BASE + "/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ password: document.getElementById("p").value,
                             remember: document.getElementById("r").checked }),
    });
    const body = await reply.json().catch(() => ({}));
    if (!reply.ok) throw new Error(body.detail || ("登录失败（" + reply.status + "）"));
    const next = new URLSearchParams(location.search).get("next") || "/";
    location.replace(BASE + (next.startsWith("/") ? next : "/"));
  } catch (exc) {
    error.textContent = exc.message;
    button.disabled = false;
  }
});
</script>
</body>
</html>
"""


def _week_start(value):
    """把 'YYYY-MM-DD...' 归到所在 ISO 周的周一；无法解析返回 None。"""
    if not value:
        return None
    try:
        day = date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
    return day - timedelta(days=day.weekday())


def _month_key(value):
    if not value:
        return None
    return str(value)[:7]


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _version_number(value, default=1):
    """模板版本可能是「0.1.0」这类语义版本，落库前的版本号统一成整数。"""
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _require_text(payload, key, label):
    """取一个必填字符串：去空白后不能为空，否则按 400 处理。"""
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s不能为空" % label)
    return value.strip()


def _month_range(start, end):
    """闭区间内的连续月份，形如 ["2026-01", "2026-02"]。"""
    y, m = int(start[:4]), int(start[5:7])
    years, months = int(end[:4]), int(end[5:7])
    out = []
    while (y, m) <= (years, months):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


class Api:
    """查询层：把库里的行聚合成页面需要的形状。

    写能力只限两类——「场景」输入参数（身份 / 目标岗位 / 履历）与 agent 投稿
    （把候选落成 pending 建议）。审核建议（确认 / 拒绝）直接落档案事实，只走 CLI。
    """

    def __init__(self, db_path):
        self.db_path = db_path
        # SQLite 连接不能跨线程使用：每个请求线程各开一个（本地单用户，代价可忽略）
        self._local = threading.local()

    @property
    def store(self):
        store = getattr(self._local, "store", None)
        if store is None:
            store = Store(self.db_path)
            self._local.store = store
        return store

    # ---- 基础 --------------------------------------------------------
    def health(self):
        counts = {}
        for entity in ("work_item", "project", "business_system", "function_module",
                       "source_document", "source_fragment", "change_proposal",
                       "capability_evidence", "growth_snapshot"):
            counts[entity] = self.store.count(entity)
        return {"ok": True, "db": self.store.db_path,
                "generated_at": now_iso(), "counts": counts}

    def _project_map(self):
        rows = self.store.list("project", limit=10000)
        return {row["id"]: row for row in rows}

    def _items(self, where=None, limit=10000):
        return self.store.list("work_item", where or {}, limit=limit,
                               order_by="occurred_at DESC")

    def _evidence_by_target(self, ids):
        """一次查出这批对象的已确认证据，按对象聚合。"""
        ids = [str(one) for one in ids if one]
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        rows = self.store.query(
            "SELECT e.target_id AS target_id, c.name AS name, e.strength AS strength"
            " FROM capability_evidence e JOIN capability c ON c.id = e.capability_id"
            " WHERE e.deleted_at IS NULL AND e.target_id IN (%s)" % marks, ids)
        groups = {}
        for row in rows:
            groups.setdefault(row["target_id"], []).append(row)
        out = {}
        for target_id, rows in groups.items():
            counts = {}
            for row in rows:
                slot = counts.setdefault(row["name"], [0, 0.0])
                slot[0] += 1
                slot[1] += float(row["strength"] or 0)
            out[target_id] = [
                {"name": name, "count": count,
                 "avg_strength": round(total / count, 1) if count else None}
                for name, (count, total) in sorted(
                    counts.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:3]]
        return out

    @staticmethod
    def _item_card(item, projects, capabilities=None):
        project = projects.get(item.get("project_id")) if item.get("project_id") else None
        return {"id": item["id"], "title": item["title"],
                "capabilities": capabilities or [],
                "occurred_at": item.get("occurred_at"),
                "date_precision": item.get("date_precision"),
                "item_type": item.get("item_type"),
                "is_routine": bool(item.get("is_routine")),
                "is_follow_up_needed": bool(item.get("is_follow_up_needed")),
                "project_id": item.get("project_id"),
                "project_name": project["name"] if project else None}

    # ---- 首页 --------------------------------------------------------
    def summary(self, weeks=12):
        projects = self._project_map()
        items = self._items()
        today = date.today()
        this_monday = today - timedelta(days=today.weekday())
        buckets = {}
        for item in items:
            start = _week_start(item.get("occurred_at"))
            if start is None:
                continue
            buckets[start] = buckets.get(start, 0) + 1
        series = []
        for offset in range(weeks - 1, -1, -1):
            start = this_monday - timedelta(weeks=offset)
            series.append({"week_start": start.isoformat(),
                           "label": start.strftime("%m/%d"),
                           "count": buckets.get(start, 0)})

        def total(begin, end):
            return sum(point["count"] for point in series[begin:end])

        current, previous = total(-4, None), total(-8, -4)
        delta = None if previous == 0 else round((current - previous) / previous * 100, 1)

        active = [p for p in projects.values()
                  if p.get("status") in ("active", "in_progress", "planning")]
        # 项目卡上的迷你趋势：和上方趋势图共用同一组周桶，12 个数字对齐同一段日期
        week_starts = [_week_start(point["week_start"]) for point in series]
        slot_of = {start: index for index, start in enumerate(week_starts)}
        by_project = {}
        latest_activity = {}
        project_spark = {}
        for item in items:
            pid = item.get("project_id")
            if pid:
                by_project[pid] = by_project.get(pid, 0) + 1
                occurred = item.get("occurred_at") or ""
                if occurred > latest_activity.get(pid, ""):
                    latest_activity[pid] = occurred
                slot = slot_of.get(_week_start(occurred))
                if slot is not None:
                    spark = project_spark.setdefault(pid, [0] * len(series))
                    spark[slot] += 1
        active_cards = sorted(
            ({"id": p["id"], "name": p["name"], "status": p.get("status"),
              "role": p.get("my_role"), "goal": p.get("goal"),
              "updated_at": p.get("updated_at"), "item_count": by_project.get(p["id"], 0),
              "last_activity": latest_activity.get(p["id"]),
              "spark": project_spark.get(p["id"], [0] * len(series))}
             for p in active),
            key=lambda row: (row["last_activity"] or "", row["updated_at"] or ""), reverse=True)

        # 证据强度结构：1 参与 → 5 定义方向；用来回答「证据多但深不深」
        strength = [0, 0, 0, 0, 0]
        for row in self.store.conn.execute(
                "SELECT CAST(strength AS INTEGER) AS s, COUNT(*) FROM capability_evidence GROUP BY s"):
            level, count = row
            if level and 1 <= level <= 5:
                strength[int(level) - 1] += int(count)

        missing_domain = [item for item in items if not item.get("domain_id")]
        missing_goal = [p for p in active if not (p.get("goal") or "").strip()]
        pending = self.store.count("change_proposal", {"status": "pending"})

        return {
            "generated_at": now_iso(),
            "counts": {
                "items": len(items),
                "projects": len(projects),
                "active_projects": len(active),
                "documents": self.store.count("source_document"),
                "fragments": self.store.count("source_fragment"),
                "proposals": self.store.count("change_proposal"),
            },
            "trend": {"weeks": series, "current_4w": current,
                      "previous_4w": previous, "delta_pct": delta},
            "recent_items": [self._item_card(item, projects) for item in items[:12]],
            "active_projects": active_cards[:6],
            "strength": strength,
            "todos": {"pending_proposals": pending,
                      "items_missing_domain": len(missing_domain),
                      "projects_missing_goal": len(missing_goal)},
            "stages": [],
        }

    # ---- 列表页 ------------------------------------------------------
    def items(self, params):
        projects = self._project_map()
        where = {}
        if params.get("type"):
            where["item_type"] = params["type"]
        if params.get("project_id"):
            where["project_id"] = params["project_id"]
        rows = self.store.list("work_item", where, limit=10000,
                               order_by="occurred_at DESC")
        start = params.get("from")
        end = params.get("to")
        query = (params.get("q") or "").strip().lower()
        if start:
            rows = [row for row in rows
                    if (row.get("occurred_at") or "")[:10] >= start]
        if end:
            rows = [row for row in rows
                    if (row.get("occurred_at") or "")[:10] <= end]
        if query:
            rows = [row for row in rows if query in (row.get("title") or "").lower()]
        total = len(rows)
        offset = max(int(params.get("offset") or 0), 0)
        limit = min(max(int(params.get("limit") or 50), 1), 200)
        page = rows[offset:offset + limit]
        evidence = self._evidence_by_target([row["id"] for row in page])
        return {"total": total, "offset": offset, "limit": limit,
                "items": [self._item_card(row, projects, evidence.get(row["id"]))
                          for row in page]}

    def projects(self):
        projects = self._project_map()
        counts, latest, earliest = {}, {}, {}
        item_project = {}
        for item in self._items():
            pid = item.get("project_id")
            if not pid:
                continue
            item_project[item["id"]] = pid
            counts[pid] = counts.get(pid, 0) + 1
            occurred = item.get("occurred_at") or ""
            if not occurred:
                continue
            if occurred > latest.get(pid, ""):
                latest[pid] = occurred
            if occurred < earliest.get(pid, "9999"):
                earliest[pid] = occurred
        # 每个项目的「能力值」：把事项上的证据汇总到项目，只留前三项
        caps = {}
        for item_id, rows in self._evidence_by_target(list(item_project)).items():
            pid = item_project.get(item_id)
            if not pid:
                continue
            for cap in rows:
                slot = caps.setdefault(pid, {}).setdefault(cap["name"], [0, 0.0])
                slot[0] += cap["count"]
                slot[1] += (cap["avg_strength"] or 0) * cap["count"]
        project_caps = {
            pid: [{"name": name, "count": count,
                   "avg_strength": round(total / count, 1) if count else None}
                  for name, (count, total) in sorted(
                      items.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:3]]
            for pid, items in caps.items()}

        cards = []
        for row in projects.values():
            first, last = earliest.get(row["id"]), latest.get(row["id"])
            cards.append({"id": row["id"], "name": row["name"],
                          "status": row.get("status"), "project_type": row.get("project_type"),
                          "my_role": row.get("my_role"), "goal": row.get("goal"),
                          "intro": row.get("intro"),
                          "start_date": row.get("start_date"), "end_date": row.get("end_date"),
                          "item_count": counts.get(row["id"], 0),
                          "capabilities": project_caps.get(row["id"], []),
                          "last_activity": last,
                          # project.start_date/end_date 大多为空，跨度只能用事项的最早/最晚时间推
                          "span_start": first, "span_end": last})
        cards.sort(key=lambda row: (row["item_count"], row["last_activity"] or ""), reverse=True)
        span_starts = [card["span_start"] for card in cards if card["span_start"]]
        span_ends = [card["span_end"] for card in cards if card["span_end"]]
        span = {"start": min(span_starts), "end": max(span_ends)} if span_starts else None
        return {"total": len(cards), "items": cards, "span": span}

    def project(self, project_id):
        row = self.store.get("project", project_id)
        item_rows = self.store.list("work_item", {"project_id": project_id},
                                    limit=2000, order_by="occurred_at DESC")
        by_type = {}
        for item in item_rows:
            key = item.get("item_type") or "unknown"
            by_type[key] = by_type.get(key, 0) + 1
        domains = self.store.list("work_domain", limit=200)
        domain_names = {d["id"]: d["name"] for d in domains}
        return {"project": row,
                "items": [dict(item, domain_name=domain_names.get(item.get("domain_id")))
                          for item in item_rows[:100]],
                "item_count": len(item_rows),
                "by_type": sorted(({"key": k, "count": v} for k, v in by_type.items()),
                                  key=lambda row: row["count"], reverse=True)}

    def documents(self, params):
        limit = min(max(int(params.get("limit") or 50), 1), 200)
        offset = max(int(params.get("offset") or 0), 0)
        docs = self.store.list("source_document", limit=limit, offset=offset,
                               order_by="period_start DESC, created_at DESC")
        total = self.store.count("source_document")
        cards = []
        for doc in docs:
            proposals = self.store.query(
                "SELECT status, COUNT(*) AS n FROM change_proposal "
                "WHERE target_entity_type IN ('work_item','project','business_system',"
                "'function_module','work_domain') AND id IN ("
                "  SELECT proposal_id FROM proposal_evidence WHERE fragment_id IN ("
                "    SELECT id FROM source_fragment WHERE document_id = ?)) "
                "GROUP BY status", (doc["id"],))
            cards.append({"id": doc["id"], "title": doc["title"],
                          "doc_type": doc.get("doc_type"),
                          "period_start": doc.get("period_start"),
                          "period_end": doc.get("period_end"),
                          "fragment_count": self.store.count(
                              "source_fragment", {"document_id": doc["id"]}),
                          "proposal_counts": {row["status"]: row["n"] for row in proposals}})
        return {"total": total, "offset": offset, "limit": limit, "items": cards}

    # ---- 数据分析 ----------------------------------------------------
    def trend(self, params):
        weeks = min(max(int(params.get("weeks") or 26), 4), 104)
        buckets = {}
        for item in self._items():
            start = _week_start(item.get("occurred_at"))
            if start:
                buckets[start] = buckets.get(start, 0) + 1
        today = date.today()
        this_monday = today - timedelta(days=today.weekday())
        series = []
        for offset in range(weeks - 1, -1, -1):
            start = this_monday - timedelta(weeks=offset)
            series.append({"week_start": start.isoformat(),
                           "label": start.strftime("%m/%d"),
                           "count": buckets.get(start, 0)})
        return {"weeks": series, "total": len(self._items())}

    def mix(self):
        items = self._items()
        domains = {d["id"]: d["name"] for d in self.store.list("work_domain", limit=200)}
        by_type, by_domain = {}, {}
        for item in items:
            by_type[item.get("item_type") or "unknown"] = \
                by_type.get(item.get("item_type") or "unknown", 0) + 1
            key = domains.get(item.get("domain_id")) or "未标注领域"
            by_domain[key] = by_domain.get(key, 0) + 1
        return {"total": len(items),
                "by_type": sorted(({"key": k, "count": v} for k, v in by_type.items()),
                                  key=lambda row: row["count"], reverse=True),
                "by_domain": sorted(({"key": k, "count": v} for k, v in by_domain.items()),
                                    key=lambda row: row["count"], reverse=True)}

    def heatmap(self, weeks=26):
        """按 ISO 周 × 星期聚合，画「哪几周断更了」。"""
        buckets = {}
        for item in self._items():
            start = _week_start(item.get("occurred_at"))
            if not start:
                continue
            weekday = date.fromisoformat(str(item["occurred_at"])[:10]).weekday()
            buckets[(start.isoformat(), weekday)] = buckets.get((start.isoformat(), weekday), 0) + 1
        today = date.today()
        this_monday = today - timedelta(days=today.weekday())
        cells, max_count = [], 0
        for offset in range(int(weeks) - 1, -1, -1):
            start = this_monday - timedelta(weeks=offset)
            for weekday in range(7):
                count = buckets.get((start.isoformat(), weekday), 0)
                max_count = max(max_count, count)
                cells.append({"week_start": start.isoformat(),
                              "weekday": weekday, "count": count})
        return {"weeks": int(weeks), "max": max_count, "cells": cells}

    # ---- agent 投稿（WP2）：只落 pending 建议，不写正式档案 ---------------
    def propose_items(self, payload):
        """把 agent 给的候选事项落成 pending 建议。

        契约（docs/技术架构.md 4.4）：每条候选必须带 quote（引用原文），
        没有引用的候选不建建议；idempotency_key 相同只建一次。
        """
        candidates = payload.get("items")
        if not isinstance(candidates, list) or not candidates:
            raise ValueError("items 必须是非空数组")
        if len(candidates) > 50:
            raise ValueError("一次最多提交 50 条候选")
        fallback = payload.get("idempotency_key")
        if fallback is not None:
            fallback = self._idempotency(fallback)

        created, duplicated, skipped = [], [], []
        for index, raw in enumerate(candidates):
            if not isinstance(raw, dict):
                skipped.append({"index": index, "reason": "候选必须是 JSON 对象"})
                continue
            key = raw.get("idempotency_key") or fallback
            if key is None:
                key = self._hash_candidate(raw)
            else:
                key = self._idempotency(key)
            found = self.store.find_one("change_proposal", idempotency_key=key)
            if found:
                duplicated.append({"index": index, "id": found["id"],
                                   "idempotency_key": key,
                                   "status": found.get("status")})
                continue
            try:
                created.append(self._propose_one(raw, key))
            except ValueError as exc:
                skipped.append({"index": index, "reason": str(exc)})

        if created:
            self.store.commit()
        return {"created": len(created), "duplicated": len(duplicated),
                "skipped": len(skipped),
                "pending_total": self.store.count("change_proposal", {"status": "pending"}),
                "items": created, "duplicates": duplicated, "skips": skipped}

    def _propose_one(self, raw, idempotency_key, default_entity="work_item"):
        entity = raw.get("entity") or raw.get("target_entity_type") or default_entity
        if entity not in NAME_FIELD:
            raise ValueError("不支持的建议实体：%s" % entity)
        candidates = raw.get("payload")
        if candidates is None:
            candidates = {k: v for k, v in raw.items()
                          if k not in ("entity", "target_entity_type", "idempotency_key",
                                       "evidences", "reason", "job_id", "batch_id")}
        if not isinstance(candidates, dict):
            raise ValueError("payload 必须是 JSON 对象")
        payload = {k: v for k, v in candidates.items()
                   if k in self.store.model.fields(entity)
                   and k not in IGNORED_KEYS and v not in (None, "", [])}
        payload = self._coerce_json_fields(entity, payload)
        name = payload.get(NAME_FIELD[entity]) or ""
        if not name:
            raise ValueError("候选缺少 %s" % NAME_FIELD[entity])

        reason = raw.get("reason") or None
        evidences = self._usable_evidences(raw.get("evidences"))
        if not evidences:
            raise ValueError("候选缺少引用：evidences 里至少要有 1 条指向真实片段的 quote")
        problems = self._problems(entity, payload)
        summary = "新增%s「%s」" % (self.store.model.entity(entity)["name"], name)
        if problems:
            summary += "；确认前还需要补：" + "、".join(problems[:4])
            if not reason:
                reason = "建议内容尚不完整：" + "；".join(problems[:4])

        proposal_id = self.store.insert("change_proposal", {
            "job_id": raw.get("job_id"),
            "batch_id": raw.get("batch_id"),
            "change_type": "create",
            "target_entity_type": entity,
            "proposed_payload": json.dumps(payload, ensure_ascii=False),
            "diff_summary": summary,
            "reason": reason,
            "status": "pending",
            "priority": 3,
            "idempotency_key": idempotency_key,
        })
        evidenced = self._write_evidences(proposal_id, evidences)
        return {"id": proposal_id, "entity": entity, "name": name,
                "summary": summary, "status": "pending",
                "idempotency_key": idempotency_key,
                "requirements": problems, "evidence_count": evidenced}

    def _usable_evidences(self, rows):
        """筛出真正能落库的引用：片段必须存在，quote 缺省时取片段正文开头。"""
        if not isinstance(rows, list):
            return []
        usable = []
        for row in rows[:20]:
            if not isinstance(row, dict):
                continue
            fragment_id = row.get("fragment_id")
            if not fragment_id:
                continue
            try:
                fragment = self.store.get("source_fragment", fragment_id)
            except NotFound:
                continue
            quote = (row.get("quote") or "").strip()
            if not quote:
                quote = (fragment.get("text") or "").strip()[:200]
            if not quote:
                continue
            relevance = row.get("relevance_type")
            if relevance not in self.store.model.enum_values("relevance_type"):
                relevance = "primary_source"
            start = row.get("quote_char_start")
            try:
                start = -1 if start is None else int(start)
            except (TypeError, ValueError):
                start = -1
            usable.append({"fragment_id": fragment_id, "quote": quote[:2000],
                           "relevance_type": relevance, "start": start})
        return usable

    def _write_evidences(self, proposal_id, evidences):
        written = 0
        for row in evidences:
            values = {"proposal_id": proposal_id, "fragment_id": row["fragment_id"],
                      "quote": row["quote"], "relevance_type": row["relevance_type"]}
            if row["start"] >= 0:
                values["quote_char_start"] = row["start"]
                values["quote_char_end"] = row["start"] + len(row["quote"])
            self.store.insert("proposal_evidence", values)
            written += 1
        return written

    def _problems(self, entity, payload):
        try:
            self.store.model.validate_values(entity, payload, require_all=True)
            return []
        except ValidationError as exc:
            return [p for p in exc.problems
                    if not any("%s.%s" % (entity, name) in p for name in ENGINE_FIELDS)]
        except ModelError as exc:
            return [str(exc)]

    def _coerce_json_fields(self, entity, payload):
        for name, value in list(payload.items()):
            spec = self.store.model.fields(entity).get(name) or {}
            if spec.get("t") != "json" or not isinstance(value, str):
                continue
            text = value.strip()
            if not text:
                payload.pop(name)
                continue
            try:
                payload[name] = json.loads(text)
            except ValueError:
                parts = [p.strip() for p in re.split(r"[；;、,，\n]", text) if p.strip()]
                payload[name] = parts or [text]
        return payload

    @staticmethod
    def _idempotency(value):
        if not isinstance(value, str):
            raise ValueError("idempotency_key 必须是字符串")
        value = value.strip()
        if not value:
            return None
        if len(value) > 200:
            raise ValueError("idempotency_key 过长（上限 200 字）")
        return value

    @staticmethod
    def _hash_candidate(raw):
        body = {k: v for k, v in raw.items() if k != "idempotency_key"}
        text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def import_document(self, payload):
        """导入一份外部资料（agent 投稿）：只落原始资料与片段，不碰正式档案。"""
        path = (payload.get("path") or "").strip()
        text = payload.get("text")
        if path and isinstance(text, str) and text.strip():
            raise ValueError("path 与 text 只能给一个")
        doc_type = payload.get("doc_type") or payload.get("type")
        if doc_type is not None and doc_type not in self.store.model.enum_values(
                "document_type"):
            raise ValueError("未知资料类型：%s" % doc_type)
        duplicate_handling = payload.get("duplicate_handling") or "skip"
        if duplicate_handling not in self.store.model.enum_values("duplicate_handling"):
            raise ValueError("未知重复处理方式：%s" % duplicate_handling)

        if path:
            result = importers.import_file(
                self.store, path, doc_type=doc_type, source_channel="agent_api",
                duplicate_handling=duplicate_handling,
                title=(payload.get("title") or None))
        elif isinstance(text, str) and text.strip():
            result = importers.import_text(
                self.store, payload.get("title") or "未命名资料", text, doc_type=doc_type,
                source_channel="agent_api", duplicate_handling=duplicate_handling,
                period_start=payload.get("period_start"),
                period_end=payload.get("period_end"),
                external_id=payload.get("external_id"),
                external_url=payload.get("external_url") or payload.get("url"),
                fmt=payload.get("format") or payload.get("fmt") or "markdown")
        else:
            raise ValueError("path 与 text 至少给一个")
        self.store.commit()
        return result

    def _goal_cards(self):
        """成长目标实体：进度、剩余天数、关联对象名。"""
        projects = self._project_map()
        today = date.today()
        out = []
        for row in self.store.list("growth_goal", limit=200,
                                   order_by="status ASC, end_date ASC"):
            end = row.get("end_date")
            days_left = None
            if end:
                try:
                    days_left = (date.fromisoformat(end[:10]) - today).days
                except ValueError:
                    days_left = None
            proj = projects.get(row.get("related_project_id") or "")
            out.append({
                "id": row["id"], "name": row["name"], "goal_type": row["goal_type"],
                "status": row["status"], "progress_percent": int(row["progress_percent"] or 0),
                "start_date": row.get("start_date"), "end_date": end,
                "days_left": days_left, "success_criteria": row.get("success_criteria"),
                "measurement_note": row.get("measurement_note"),
                "progress_note": row.get("progress_note"),
                "project_name": proj["name"] if proj else None,
            })
        return out

    def growth(self, months=12):
        """成长轨迹：按月统计新增能力证据（原文/推断），以及能力覆盖的累积。

        不用事项数当成长指标——事项代表工作量，证据才代表能力；两者分开呈现。
        """
        rows = self.store.query(
            "SELECT substr(occurred_at, 1, 7) AS m, "
            "SUM(CASE WHEN is_fact = 1 THEN 1 ELSE 0 END) AS fact, "
            "SUM(CASE WHEN is_fact = 0 THEN 1 ELSE 0 END) AS inferred "
            "FROM capability_evidence WHERE occurred_at IS NOT NULL GROUP BY m ORDER BY m"
        )
        edge = self.store.query(
            "SELECT capability_id, MIN(substr(occurred_at, 1, 7)) AS m "
            "FROM capability_evidence WHERE occurred_at IS NOT NULL GROUP BY capability_id"
        )
        by_month = {row["m"]: row for row in rows}
        firsts = {}
        for row in edge:
            firsts.setdefault(row["m"], 0)
            firsts[row["m"]] += 1
        # 补齐连续月份，避免图上出现断点
        keys = sorted(set(by_month) | set(firsts))
        if not keys:
            return {"generated_at": _now(), "months": [], "coverage": [], "totals": {
                "evidence": 0, "fact": 0, "inferred": 0, "capabilities": 0}}
        series = _month_range(keys[0], keys[-1])[-months:]
        covered = 0
        coverage, data = [], []
        for key in series:
            row = by_month.get(key)
            covered += firsts.get(key, 0)
            data.append({"month": key, "label": key[2:], "fact": int(row["fact"] if row else 0),
                         "inferred": int(row["inferred"] if row else 0)})
            coverage.append({"month": key, "label": key[2:], "covered": covered})
        total = self.store.query(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN is_fact = 1 THEN 1 ELSE 0 END) AS fact "
            "FROM capability_evidence")[0]
        return {"generated_at": _now(), "months": data, "coverage": coverage,
                "totals": {"evidence": int(total["n"] or 0), "fact": int(total["fact"] or 0),
                           "inferred": int(total["n"] or 0) - int(total["fact"] or 0),
                           "capabilities": len({r["capability_id"] for r in edge})}}

    def capabilities(self):
        """能力画像：只呈现已确认证据的数量与强度，不生成总分。"""
        from .capability import (FRAMEWORK, LEVEL_SCALE, capability_evidence,
                                 capability_rows)
        rows = capability_rows(self.store)
        months = {}
        for hit in self.store.query(
                "SELECT capability_id, substr(occurred_at, 1, 7) AS month, COUNT(*) AS n,"
                " AVG(strength) AS s FROM capability_evidence"
                " WHERE deleted_at IS NULL GROUP BY capability_id, month ORDER BY month"):
            months.setdefault(hit["capability_id"], []).append(
                {"month": hit["month"], "count": hit["n"],
                 "avg_strength": round(hit["s"], 2) if hit["s"] is not None else None})
        # 强度分布：平均值会掩盖「一条 5 分 + 九条 1 分」，这里给出 1–5 档各有多少条
        hist = {}
        for hit in self.store.query(
                "SELECT capability_id, CAST(strength AS INTEGER) AS s, COUNT(*) AS n"
                " FROM capability_evidence WHERE deleted_at IS NULL AND strength IS NOT NULL"
                " GROUP BY capability_id, s"):
            hist.setdefault(hit["capability_id"], {})[int(hit["s"])] = int(hit["n"])
        groups = {}
        for row in rows:
            row["months"] = months.get(row["id"], [])[-8:]
            counts = hist.get(row["id"], {})
            row["strength_hist"] = [counts.get(level, 0) for level in (1, 2, 3, 4, 5)]
            row["recent"] = capability_evidence(self.store, row["id"], limit=2)
            groups.setdefault(row["category"], []).append(row)
        total = sum(row["evidence_count"] for row in rows)
        covered = len([row for row in rows if row["evidence_count"]])
        strength = [row["avg_strength"] for row in rows if row["avg_strength"]]
        fact_total = sum(row.get("fact_count") or 0 for row in rows)
        inferred_total = sum(row.get("inferred_count") or 0 for row in rows)
        fact_strength = [row["fact_avg_strength"] for row in rows if row["fact_avg_strength"]]
        # 统一的近 8 个月轴：能力卡只返回有证据的月份，热力图需要补零对齐
        known = sorted({point["month"] for items in months.values() for point in items})
        month_axis = _month_range(known[0], known[-1])[-8:] if known else []
        return {
            "generated_at": now_iso(),
            "framework": FRAMEWORK,
            "level_scale": LEVEL_SCALE,
            "summary": {
                "capability_count": len(rows),
                "covered": covered,
                "evidence_total": total,
                "fact_total": fact_total,
                "inferred_total": inferred_total,
                "avg_strength": round(sum(strength) / len(strength), 2) if strength else None,
                "fact_avg_strength": (round(sum(fact_strength) / len(fact_strength), 2)
                                      if fact_strength else None),
            },
            "categories": [{"name": name, "capabilities": items}
                           for name, items in groups.items()],
            "items": rows,
            "month_axis": month_axis,
            "demand": self._capability_demand(),
            "ai": ai_insight.latest(self.store, "capability"),
        }

    def _capability_demand(self):
        """P75 以上岗位最常要求的能力，按出现占比排序。"""
        from .market import CAPABILITY_NAMES, _load, _mid, _percentile, requirements_of
        rows = _load(self.store)
        mids = sorted([x for x in (_mid(r) for r in rows) if x])
        p75 = _percentile(mids, 0.75) if mids else None
        high = [r for r in rows if _mid(r) and p75 and _mid(r) >= p75]
        counter = {}
        for row in high:
            for code, _needle in requirements_of(row):
                counter[code] = counter.get(code, 0) + 1
        items = [{"code": code, "name": CAPABILITY_NAMES.get(code, code),
                  "postings": n,
                  "share": round(n * 100.0 / len(high), 1) if high else 0}
                 for code, n in counter.items()]
        items.sort(key=lambda item: -item["share"])
        return {"postings": len(high), "p75": p75, "items": items}

    def market(self, city=None):
        """市场定位：我在样本里的位置、分档要求频次、与高薪样本的能力差距。"""
        from .market import analyze, summary as market_summary
        from .roles import playbook
        profile = self.profile()
        role = (profile.get("current_title") or "").strip()
        current = profile.get("current_salary")
        target = profile.get("expected_salary")
        data = analyze(self.store, city=city, salary=current)
        return {
            "generated_at": _now(),
            "role": role,
            "city": city or (profile.get("city") or ""),
            "cities": sorted({r.get("city") for r in self.store.list("job_posting", limit=5000) if r.get("city")}),
            "total_postings": data["samples"],
            "excluded": data["excluded"],
            "current_salary": current,
            "expected_salary": target,
            "salary_samples": data["salary_samples"],
            "p25": data["p25"], "p50": data["p50"], "p75": data["p75"],
            "percentile": data["percentile"],
            "band": data["band"], "band_name": data["band_name"],
            "next_band_at": data["next_band_at"], "to_next_band": data["to_next_band"],
            "bands": data["bands"],
            "pool": data["pool"],
            "salary_points": data["salary_points"],
            "fit": data["fit"],
            "high_postings": data["high_postings"],
            "groups": market_summary(self.store, city=city)["groups"],
            "gaps": data["gaps"],
            "recommendations": data["recommendations"],
            "benchmarks": data["benchmarks"],
            "chain": playbook(role)[0] if role else None,
            "caveat": "样本来自公开招聘列表（含智联 JD 正文）；薪资按岗位写明的区间统计，不含年终奖口径差异。",
            "ai": ai_insight.latest(self.store, "market"),
        }

    def capability(self, capability_id):
        from .capability import capability_evidence
        row = self.store.get("capability", capability_id)
        items = capability_evidence(self.store, capability_id, limit=200)
        return {"id": row["id"], "code": row["code"], "name": row["name"],
                "definition": row.get("definition"), "typical_behavior": row.get("typical_behavior"),
                "level_scale_note": row.get("level_scale_note"),
                "evidence": items}

    def profile(self):
        rows = self.store.list("user_profile", limit=1)
        if not rows:
            return {"exists": False}
        row = rows[0]
        # 前端按 company/city 命名取用，这里做一次显式改名，避免直接暴露列名
        mapping = {
            "display_name": "display_name", "current_title": "current_title",
            "current_company": "company", "industry": "industry",
            "work_start_date": "work_start_date", "target_position": "target_position",
            "location_city": "city", "summary": "summary",
            "years_of_experience": "years_of_experience",
            "current_salary": "current_salary", "expected_salary": "expected_salary",
        }
        return {"exists": True, **{out: row.get(col) for col, out in mapping.items()}}

    # ---- 岗位模板（WP4）------------------------------------------------
    def role_templates(self):
        """已生成的模板清单；界面用它决定要不要显示「先生成」引导。"""
        rows = role_template_module.templates()
        return {"total": len(rows), "items": rows,
                "dir": os.path.relpath(role_template_module.ROLE_DIR, ROOT)}

    def role_template(self, name):
        """模板全文 + 三道体检的结论，界面/agent 一次拿到能判断的状态。"""
        template = role_template_module.load(name)
        problems = role_template_module.validate(template)
        return {"template": template,
                "schema": {"ok": not problems, "problems": problems}}

    def role_template_check(self, payload):
        name = _require_text(payload, "name", "模板名")
        return role_template_module.check(self.store, name)

    def role_template_generate(self, payload):
        """按岗位标签生成模板。默认不调模型、直接落盘：界面要的是可用的模板草稿，
        调模型这件事得用户明确点「用模型起草」才做——它要花时间和 token。"""
        tag = _require_text(payload, "tag", "岗位标签")
        codes = payload.get("codes")
        if codes is not None:
            if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
                raise ValueError("codes 必须是字符串数组")
            codes = [code.strip() for code in codes if code.strip()] or None
        save = payload.get("save", True)
        if not isinstance(save, bool):
            raise ValueError("save 只能是 true / false")
        use_llm = payload.get("use_llm", False)
        if not isinstance(use_llm, bool):
            raise ValueError("use_llm 只能是 true / false")
        llm = None
        if use_llm:
            llm = llm_module.LLMClient(llm_module.resolve_config())
        result = role_template_module.generate(
            self.store, tag, llm=llm, capability_codes=codes,
            save_to=None if save else False)
        template = result["template"]
        return {
            "code": template.get("code"),
            "path": (os.path.relpath(result["path"], ROOT)
                     if result.get("path") else None),
            "drafted_by": result.get("drafted_by"),
            "draft": bool(template.get("draft")),
            "competencies": len(template.get("competencies") or []),
            "activities": len(template.get("activities") or []),
            "problems": result.get("problems") or [],
            "template": template,
        }

    # ---- 场景：身份与目标岗位（网页里唯一允许写的地方）----------------
    PROFILE_WRITABLE = (
        "display_name", "current_title", "current_company", "industry",
        "location_city", "years_of_experience", "current_salary",
        "expected_salary", "target_position", "summary")
    ROLE_WRITABLE = (
        "name", "role_family", "city", "keywords", "level",
        "is_primary", "is_active", "notes")

    def save_profile(self, payload):
        """保存身份与薪资参数。

        这些字段不参与「档案事实」（事项/证据），只作为分析输入，所以允许网页直接写；
        仍然保留 revision 乐观锁与审计记录。
        """
        patch = {}
        for key in self.PROFILE_WRITABLE:
            if key not in payload:
                continue
            value = payload[key]
            if key in ("years_of_experience", "current_salary", "expected_salary"):
                if value in ("", None):
                    value = None
                else:
                    try:
                        value = int(value)
                    except (TypeError, ValueError):
                        raise ValueError("%s 需要整数" % key)
                    if value < 0:
                        raise ValueError("%s 不能为负数" % key)
            elif isinstance(value, str):
                value = value.strip() or None
            patch[key] = value
        if not patch:
            return self.profile()
        rows = self.store.list("user_profile", limit=1)
        if rows:
            self.store.update("user_profile", rows[0]["id"], patch)
        else:
            self.store.insert("user_profile", {"display_name": patch.get("display_name") or "我",
                                               "origin": "user", **patch})
        self.store.commit()
        return self.profile()

    CAREER_WRITABLE = (
        "company", "title", "department", "employment_type", "city",
        "start_date", "end_date", "is_current", "salary", "salary_months",
        "summary", "achievements", "sort_order")

    def career_history(self):
        """任职经历：分段记录；当前一段排在前面，历史段按时间倒序补充背景。"""
        rows = self.store.list("work_history", limit=100)
        items = []
        for row in rows:
            items.append({
                "id": row["id"], "company": row.get("company"), "title": row.get("title"),
                "department": row.get("department"),
                "employment_type": row.get("employment_type") or "full_time",
                "city": row.get("city"), "start_date": row.get("start_date"),
                "end_date": row.get("end_date"), "is_current": bool(row.get("is_current")),
                "salary": row.get("salary"), "salary_months": row.get("salary_months") or 12,
                "summary": row.get("summary"), "achievements": row.get("achievements"),
                "sort_order": row.get("sort_order") or 0,
                "months": _months_between(row.get("start_date"), row.get("end_date")),
            })
        # 先按时间倒序，再稳定排序把当前任职顶到最前（sort_order 小的优先）
        items.sort(key=lambda item: item["start_date"] or "", reverse=True)
        items.sort(key=lambda item: (0 if item["is_current"] else 1, int(item["sort_order"] or 0)))
        return {"total": len(items), "items": items,
                "current": next((item for item in items if item["is_current"]), None)}

    def save_work_history(self, payload, record_id=None):
        clean = {}
        for key in self.CAREER_WRITABLE:
            if key not in payload:
                continue
            value = payload[key]
            if key in ("salary", "salary_months", "sort_order"):
                if value in ("", None):
                    value = None
                else:
                    try:
                        value = int(value)
                    except (TypeError, ValueError):
                        raise ValueError("%s 需要整数" % key)
            elif key == "is_current":
                value = 1 if value else 0
            elif isinstance(value, str):
                value = value.strip() or None
            clean[key] = value
        if "company" not in clean and record_id is None:
            raise ValueError("公司不能为空")
        if "title" not in clean and record_id is None:
            raise ValueError("职位不能为空")
        start, end = clean.get("start_date"), clean.get("end_date")
        if start and end and end < start:
            raise ValueError("结束时间不能早于开始时间")
        if clean.get("is_current"):
            clean["end_date"] = None
            clean["sort_order"] = -1
        if record_id is None:
            clean.setdefault("origin", "user")
            clean.setdefault("employment_type", "full_time")
            clean.setdefault("salary_months", 12)
            record_id = self.store.insert("work_history", clean)
        else:
            self.store.update("work_history", record_id, clean)
        if clean.get("is_current"):
            for row in self.store.list("work_history", limit=100):
                if row["id"] != record_id and row.get("is_current"):
                    self.store.update("work_history", row["id"], {"is_current": 0})
        self.store.commit()
        return {"id": record_id, **self.career_history()}

    def delete_work_history(self, record_id):
        """软删除：历史是事实，删掉会让薪资与职责曲线出现空洞，所以只标记。"""
        self.store.soft_delete("work_history", record_id)
        self.store.commit()
        return {"id": record_id, **self.career_history()}

    def fixed_analysis_frame(self):
        """管理页设的岗位固定分析框架：按当前目标岗位标签匹配 fixed_codes。

        返回可直接交给 analysis_template.generate(fixed=) 的框架对象，没匹配返回 None。
        """
        settings = _admin_settings()
        codes = settings.get("fixed_codes") or []
        if not isinstance(codes, list) or not codes:
            return None
        tag = _primary_target_tag(self.store)
        if not tag:
            return None
        for entry in codes:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("tag") or "").strip() == str(tag).strip():
                dimensions = entry.get("dimensions")
                if isinstance(dimensions, list) and dimensions:
                    return {
                        "dimensions": dimensions,
                        "weights": entry.get("weights") if isinstance(
                            entry.get("weights"), dict) else {},
                        "watch": entry.get("watch") if isinstance(entry.get("watch"), dict) else {},
                        "lens": str(entry.get("lens") or ""),
                        "questions": entry.get("questions") if isinstance(
                            entry.get("questions"), dict) else {},
                        "misread": str(entry.get("misread") or ""),
                        "version": entry.get("version") or 1,
                    }
        return None

    def set_fixed_analysis(self, payload):
        """设定岗位固定分析框架：从已生成模板里取 dimensions 等，绑定岗位标签。"""
        if not isinstance(payload, dict):
            raise ValueError("固定框架设置必须是 JSON 对象")
        tag = _require_text(payload, "tag", "岗位标签")
        code = payload.get("code")
        if code:
            template = role_template_module.load(code)
        else:
            template = role_template_module.match(
                tag, directory=getattr(role_template_module, "ROLE_DIR", None))
        if not template:
            raise ValueError("找不到该岗位对应的模板，请先生成模板")
        analysis = template.get("analysis") or {}
        dimensions = template.get("dimensions") or analysis.get("market_dimensions") or []
        if not isinstance(dimensions, list) or not dimensions:
            raise ValueError("该模板没有可用的分析维度")
        settings = _admin_settings()
        codes = [item for item in (settings.get("fixed_codes") or [])
                 if isinstance(item, dict) and str(item.get("tag") or "").strip() != tag.strip()]
        codes.append({
            "tag": tag, "code": template.get("code"),
            "dimensions": dimensions,
            "weights": template.get("weights") or analysis.get("weights") or {},
            "watch": template.get("watch") or analysis.get("watch") or {},
            "lens": template.get("lens") or analysis.get("lens") or "",
            "misread": template.get("misread") or analysis.get("misread") or "",
            "questions": template.get("questions") or analysis.get("questions") or {},
            "version": _version_number(template.get("version")),
        })
        _save_admin_settings({"fixed_codes": codes})
        return {"tag": tag, "code": template.get("code"), "total": len(codes)}

    def report(self, persist=False, web=True):
        """分析报告：读最新 AI 快照；没有快照时给出空态，不在这里跑模型。

        跑模型只走 POST /api/report/run——一次调用几十秒，不能挂在 GET 上。
        """
        latest = self._latest_snapshot("ai")
        if latest:
            return latest
        return {"mode": "ai", "status": "empty", "scores": [], "gaps": [],
                "strengths": [], "next_steps": [], "headline": "",
                "positioning": {"fit": "", "risk": ""}, "growth": [], "insights": ""}

    def _latest_snapshot(self, mode):
        rows = self.store.list("growth_snapshot", limit=50, order_by="snapshot_at DESC")
        for row in rows:
            metrics = row.get("metrics")
            if isinstance(metrics, str):
                try:
                    metrics = json.loads(metrics)
                except (json.JSONDecodeError, TypeError):
                    continue
            if isinstance(metrics, dict) and metrics.get("mode") == mode:
                out = dict(metrics)
                out["snapshot_id"] = row.get("id")
                out["snapshot_at"] = row.get("snapshot_at")
                return self._adapt_legacy_report(out)
        return None

    @staticmethod
    def _adapt_legacy_report(data):
        """旧版快照（where/trajectory/evidence/basis）转成新叙事结构，避免升级后白屏。

        只做结构兜底：分数照旧给图用，旧 where 拆成定位判断，evidence 不再展示。
        跑一次新分析后自然被新版快照覆盖。
        """
        data = dict(data)
        if not isinstance(data.get("positioning"), dict):
            where = str(data.get("where") or "").strip()
            data["positioning"] = {
                "fit": where[:400],
                "risk": "（旧版快照，重新分析可看差距与下一步）",
            }
        if not isinstance(data.get("growth"), list):
            trajectory = data.get("trajectory") or []
            growth = []
            if isinstance(trajectory, list):
                for item in trajectory:
                    if not isinstance(item, dict):
                        continue
                    growth.append({
                        "name": str(item.get("title") or item.get("name") or "能力变化"),
                        "from": str(item.get("from") or ""),
                        "to": str(item.get("to") or ""),
                        "turning_point": str(item.get("turning_point") or ""),
                        "meaning": str(item.get("meaning") or item.get("analysis") or ""),
                    })
            data["growth"] = growth
        for key in ("gaps", "strengths"):
            rows = data.get(key)
            if not isinstance(rows, list):
                continue
            clean = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                row = {k: v for k, v in item.items() if k != "evidence"}
                if "priority" not in row:
                    row["priority"] = 3
                if "action" not in row:
                    row["action"] = "（旧版快照，重新分析可获得具体动作）"
                clean.append(row)
            data[key] = clean
        steps = data.get("next_steps")
        if isinstance(steps, list):
            data["next_steps"] = [
                {"title": str(item.get("title") or "") if isinstance(item, dict) else str(item),
                 "action": str(item.get("action") or "") if isinstance(item, dict) else "",
                 "priority": item.get("priority", 3) if isinstance(item, dict) else 3}
                for item in steps
            ]
        data.pop("basis", None)
        return data

    def target_roles(self):
        rows = self.store.list("target_role", limit=100)
        items = []
        for row in rows:
            keywords = row.get("keywords")
            if isinstance(keywords, str):
                try:
                    keywords = json.loads(keywords)
                except json.JSONDecodeError:
                    keywords = []
            items.append({
                "id": row["id"], "name": row.get("name"),
                "role_family": row.get("role_family"), "city": row.get("city"),
                "level": row.get("level"), "keywords": keywords or [],
                "is_primary": bool(row.get("is_primary")),
                "is_active": bool(row.get("is_active")),
                "notes": row.get("notes"),
            })
        items.sort(key=lambda item: (not item["is_primary"], not item["is_active"], item["name"] or ""))
        return {"total": len(items), "items": items,
                "role_families": [
                    {"code": code, "label": self.store.model.enum_label("role_family", code)}
                    for code in self.store.model.enum_values("role_family")]}

    def save_target_role(self, payload, role_id=None):
        clean = {}
        if role_id is None or "name" in payload:
            name = (payload.get("name") or "").strip()
            if not name:
                raise ValueError("岗位名称不能为空")
            clean["name"] = name
        if "role_family" in payload:
            family = payload["role_family"]
            if family not in self.store.model.enum_values("role_family"):
                raise ValueError("未知岗位族：%s" % family)
            clean["role_family"] = family
        for key in ("city", "level", "notes"):
            if key in payload:
                value = payload[key]
                clean[key] = value.strip() if isinstance(value, str) and value.strip() else None
        if "keywords" in payload:
            raw = payload["keywords"]
            if isinstance(raw, str):
                raw = [part.strip() for part in raw.replace("，", ",").split(",") if part.strip()]
            clean["keywords"] = [str(item).strip() for item in (raw or []) if str(item).strip()]
        for flag in ("is_primary", "is_active"):
            if flag in payload:
                clean[flag] = 1 if payload[flag] else 0
        if role_id is None:
            clean.setdefault("role_family", "product")
            clean.setdefault("is_active", 1)
            clean.setdefault("is_primary", 0)
            clean.setdefault("origin", "user")  # 界面上填的，来源就是本人
            role_id = self.store.insert("target_role", clean)
        else:
            self.store.update("target_role", role_id, clean)
        # 主要方向同时只能有一个：设了新的，就把旧的降级
        if clean.get("is_primary"):
            for row in self.store.list("target_role", limit=100):
                if row["id"] != role_id and row.get("is_primary"):
                    self.store.update("target_role", row["id"], {"is_primary": 0})
        self.store.commit()
        return {"id": role_id, **self.target_roles()}

    def delete_target_role(self, role_id):
        """停用而不是删除：历史采集数据仍按岗位名归属，删了就断链。"""
        self.store.update("target_role", role_id, {"is_active": 0, "is_primary": 0})
        self.store.commit()
        return {"id": role_id, **self.target_roles()}

    def goals(self):
        """成长目标：已持久化的目标 + 从真实数据算出的「该补什么」建议。

        - 能力证据缺项（capability_evidence.is_supplement_needed）
        - 事项没标领域（无法做领域分布）
        - 进行中项目没写目标（无法判断方向）
        - 只有一件事的项目（可能是碎片工作，需要合并或忽略）
        """
        suggestions = []
        items = self._items()
        projects = self._project_map()
        missing_domain = [item for item in items if not item.get("domain_id")]
        if missing_domain:
            suggestions.append({
                "id": "domain-gap", "kind": "data", "severity": "medium",
                "title": "%d 条事项未标注工作领域" % len(missing_domain),
                "rationale": "工作领域是成长分析的分组维度；未标注时无法计算领域分布与阶段对比。",
                "action": "在成长档案中逐条补全，或运行 AI 归类后确认",
                "count": len(missing_domain)})
        no_goal = [p for p in projects.values()
                   if p.get("status") in ("active", "in_progress", "planning")
                   and not (p.get("goal") or "").strip()]
        if no_goal:
            suggestions.append({
                "id": "goal-gap", "kind": "data", "severity": "medium",
                "title": "%d 个进行中项目未写目标" % len(no_goal),
                "rationale": "项目目标是取舍判断与阶段复盘的输入。",
                "action": "在项目详情中补充目标字段",
                "count": len(no_goal)})
        thin = [p for p in projects.values() if p.get("item_count") == 0]
        thin_projects = [p for p in projects.values()
                         if sum(1 for item in items if item.get("project_id") == p["id"]) == 1]
        if thin_projects:
            suggestions.append({
                "id": "thin-projects", "kind": "insight", "severity": "low",
                "title": "%d 个项目只有一条事项记录" % len(thin_projects),
                "rationale": "单条记录的项目可能属于一次性事务；合并到相邻项目或归档可减少统计噪声。",
                "action": "在项目页合并或归档",
                "count": len(thin_projects)})
        gaps = self.store.query(
            "SELECT capability_id, COUNT(*) AS n FROM capability_evidence "
            "WHERE is_supplement_needed = 1 GROUP BY capability_id")
        if gaps:
            suggestions.append({
                "id": "capability-gap", "kind": "growth", "severity": "high",
                "title": "%d 项能力证据待补" % len(gaps),
                "rationale": "能力判断需要工作证据支撑；缺少证据的能力不会进入画像与材料。",
                "action": "为对应能力补充事项或成果证据",
                "count": len(gaps)})
        if not self.store.count("capability"):
            suggestions.append({
                "id": "capability-empty", "kind": "growth", "severity": "high",
                "title": "能力词典尚未建立",
                "rationale": "没有能力词典时无法生成能力画像与成长目标。",
                "action": "运行 capability seed 建立能力词典",
                "count": 0})
        return {"generated_at": now_iso(), "goals": self._goal_cards(),
                "suggestions": suggestions, "persisted": True,
                "note": "goals 是可跟踪的成长目标（有周期、达成标准与进度）；"
                        "suggestions 是按真实数据算出的补全建议，确认后再转成目标。"}


PRESETS = [
    {"id": "siliconflow", "label": "硅基流动", "base_url": "https://api.siliconflow.cn/v1",
     "models": ["deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-ai/DeepSeek-V3.2",
                "deepseek-ai/DeepSeek-R1", "Qwen/Qwen3.8-27B"]},
    {"id": "custom", "label": "自定义（OpenAI 兼容）", "base_url": "", "models": []},
]


def _months_between(start, end):
    """任职时长（月）：结束为空时算到本月。只用于展示，不参与校验。"""
    if not start:
        return None
    try:
        begin = date.fromisoformat(str(start)[:10])
    except ValueError:
        return None
    if end:
        try:
            finish = date.fromisoformat(str(end)[:10])
        except ValueError:
            return None
    else:
        finish = date.today()
    return max(0, (finish.year - begin.year) * 12 + (finish.month - begin.month))


def _primary_target_tag(store):
    """当前主岗位标签：与 analysis_ai._primary_tag 同口径（去地域后缀）。"""
    rows = store.list("target_role", limit=100)
    primary = next((row for row in rows if row.get("is_primary") and row.get("is_active")), None)
    if not primary:
        primary = next((row for row in rows if row.get("is_active")), None)
    tag = str((primary or {}).get("name") or "").strip()
    for sep in ("（", "(", " - ", "·"):
        if sep in tag:
            tag = tag.split(sep)[0].strip()
            break
    return tag


def _admin_settings():
    """分析设置（联网/检索后端/固定框架映射），从 config.json 的 analysis 段读。"""
    settings = config_module.load().get("analysis")
    if not isinstance(settings, dict):
        settings = {}
    settings.setdefault("web", True)
    settings.setdefault("search_backend", "so")
    fixed = settings.get("fixed_codes")
    settings["fixed_codes"] = fixed if isinstance(fixed, list) else []
    return settings


def _save_admin_settings(patch):
    """写回 analysis 段：只合并白名单键，不碰其他配置。"""
    current = _admin_settings()
    for key in ("web", "search_backend", "fixed_codes"):
        if key in patch:
            current[key] = patch[key]
    config_module.save({"analysis": current})
    return _admin_settings()


def _admin_prompt():
    """提示词当前版本与全文（管理页用）。"""
    prompt = analysis_ai.load_prompt()
    return {"version": prompt.get("version"), "name": prompt.get("name"),
            "system_prompt": prompt.get("system_prompt", ""),
            "user_prompt_template": prompt.get("user_prompt_template", ""),
            "path": os.path.relpath(
                os.path.join(analysis_ai.PROMPT_DIR, analysis_ai.PROMPT_NAME), ROOT)}


def _save_admin_prompt(payload):
    """改提示词正文并 bump 版本后原子写回。"""
    if not isinstance(payload, dict):
        raise ValueError("提示词设置必须是 JSON 对象")
    prompt = analysis_ai.load_prompt()
    system = payload.get("system_prompt")
    user = payload.get("user_prompt_template")
    if system is not None:
        if not isinstance(system, str) or not system.strip():
            raise ValueError("system_prompt 必须是非空字符串")
        prompt["system_prompt"] = system
    if user is not None:
        if not isinstance(user, str) or not user.strip():
            raise ValueError("user_prompt_template 必须是非空字符串")
        prompt["user_prompt_template"] = user
    try:
        prompt["version"] = int(prompt.get("version") or 0) + 1
    except (ValueError, TypeError):
        prompt["version"] = 1
    path = os.path.join(analysis_ai.PROMPT_DIR, analysis_ai.PROMPT_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(prompt, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return _admin_prompt()


def _admin_history(store):
    """分析运行历史：时间/岗位/版本/摘要，不显示证据与过程统计。"""
    rows = store.list("analysis_run", limit=100, order_by="created_at DESC")
    items = []
    for row in rows:
        items.append({
            "run_id": row.get("id"), "created_at": row.get("created_at"),
            "target_tag": row.get("target_tag"), "headline": row.get("headline"),
            "model": row.get("model"), "prompt_version": row.get("prompt_version"),
            "template_version": row.get("template_version"),
            "template_source": row.get("template_source"),
        })
    return {"total": len(items), "items": items}


def _admin_insights(store):
    """能力画像/市场分析推理快照状态：版本、模型、生成时间。"""
    items = []
    for kind, label in (("capability", "能力画像"), ("market", "市场分析")):
        snap = ai_insight.latest(store, kind)
        items.append({
            "kind": kind,
            "label": label,
            "status": (snap or {}).get("status") or "empty",
            "headline": (snap or {}).get("headline") or "",
            "prompt_version": (snap or {}).get("prompt_version"),
            "model": (snap or {}).get("model") or "",
            "generated_at": (snap or {}).get("generated_at"),
        })
    return {"items": items}


def _admin_payload(api):
    """管理页聚合数据：提示词/模板/历史/设置/检索后端。"""
    from . import websearch
    templates = role_template_module.templates()
    return {
        "prompt": _admin_prompt(),
        "templates": {"total": len(templates), "items": templates},
        "history": _admin_history(api.store),
        "settings": _admin_settings(),
        "backends": [
            {"value": value, "label": label}
            for value, label in zip(websearch.BACKENDS,
                                    ("搜狗", "DuckDuckGo", "SearXNG"))
        ],
        "role_tags": [row.get("tag") for row in templates if row.get("tag")],
        "insights": _admin_insights(api.store),
    }


def llm_payload():
    """模型服务的当前设置：密钥只回掩码，附上常见服务商的默认值。"""
    return {"llm": config_module.describe(), "presets": PRESETS}


def save_llm(payload):
    """非敏感项写 config.json，密钥写系统钥匙串；api_key 留空表示不改。"""
    if not isinstance(payload, dict):
        raise ValueError("模型服务设置必须是 JSON 对象")
    patch = {key: payload[key] for key in ("provider", "base_url", "model", "timeout",
                                           "max_tokens")
             if payload.get(key) not in (None, "")}
    if patch:
        config_module.save(patch)
    key = payload.get("api_key")
    if isinstance(key, str) and key.strip():
        secrets_module.set(config_module.SECRET_LLM, key.strip())
    if config_module.describe()["legacy_has_key"]:
        # 旧版 data/llm.json 里的明文密钥一并搬走，别让它在仓库里继续躺着
        config_module.migrate()
    return llm_payload()


def test_llm():
    """真调一次模型：只回「能不能用 / 多久 / 回了什么」，不回密钥。"""
    client = llm_module.LLMClient(llm_module.resolve_config())
    reply = client.health_check()
    config = client.config.describe()
    return {"ok": True, "model": config["model"], "base_url": config["base_url"],
            "duration_ms": reply.duration_ms, "usage": reply.usage_summary(),
            "reply": (reply.text or "").strip()[:80]}


def _public_base(server=None, handler=None):
    """这个实例对外的地址；空串表示「就是本机」。

    只有两种情况算「部署在服务器上」：
    1. 显式配了 ``GROWTH_PUBLIC_ORIGIN``；
    2. 开了 ``behind_proxy``（部署模板里固定设 ``GROWTH_BEHIND_PROXY=1``）。

    不看 Host 头：本机访问时 Host 是 ``127.0.0.1:8765``，按它判断会把本机也当成远程。
    服务器模式下再按请求补全协议与主机，片段里的地址才是用户真正能连的那个。
    """
    origin = (getattr(server, "public_origin", "") or "").strip().rstrip("/")
    if origin:
        return origin
    if not getattr(server, "behind_proxy", False):
        return ""
    if handler is None:
        return ""
    host = (handler.headers.get("Host") or "").strip()
    if not host:
        return ""
    proto = (handler.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip()
    if not proto:
        proto = "https"
    return "%s://%s" % (proto, host)


def agent_link_status(params=None, server=None, handler=None):
    """连接 agent：本机装了哪些、连没连、片段长什么样。

    这是**本机功能**：agent 和它的配置文件都在用户自己电脑上，写配置只能在本机跑时做。
    部署在服务器上时如实说明「要在本机跑」，不假装能远程写。
    `?agent=cursor` 时只回那一段片段。
    """
    params = params or {}
    agent = (params.get("agent") or "").strip()
    if agent:
        return {"agent": agent, "snippet": agent_link_module.snippet(agent)}
    data = agent_link_module.status()
    data["server_mode"] = bool(_public_base(server, handler))
    return data


def agent_link_install(payload, server=None, handler=None):
    """把 growth 写进某个 agent 的配置：先备份，再写，再回读状态。

    只在本机跑时可用。服务器上改不了用户电脑的配置，直接说清楚。
    """
    if not isinstance(payload, dict):
        raise ValueError("连接 agent 的请求必须是 JSON 对象")
    if _public_base(server, handler):
        raise ValueError("连接 agent 要在你自己的电脑上操作："
                         "在本机跑 python -m app.cli agent install --agent <名字>")
    agent = _require_text(payload, "agent", "agent")
    dry_run = payload.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run 只能是 true / false")
    result = agent_link_module.install(agent, dry_run=dry_run)
    result["status"] = agent_link_module.status()
    return result


def knowledge_payload():
    """知识库配置 + 当前能不能读到。界面一进来就能看到真实状态。"""
    from . import kb_source

    settings = config_module.load().get("knowledge") or {}
    if not isinstance(settings, dict):
        settings = {}
    docs_dir = (settings.get("docs_dir") or "").strip()
    effective = kb_source.default_docs_dir()
    state = kb_source.probe(effective)
    return {
        "docs_dir": docs_dir,
        "effective_dir": effective,
        "label": settings.get("label") or "知识库",
        "only_reports": bool(settings.get("only_reports", False)),
        "from_env": not docs_dir and bool(os.environ.get("GROWTH_KB_DIR")),
        "state": state,
    }


def save_knowledge(payload):
    """保存知识库路径。空字符串表示回到环境变量/容器约定的默认位置。"""
    if not isinstance(payload, dict):
        raise ValueError("知识库设置必须是 JSON 对象")
    settings = config_module.load().get("knowledge") or {}
    if not isinstance(settings, dict):
        settings = {}
    patch = dict(settings)
    for key in ("docs_dir", "label"):
        if key in payload:
            value = payload.get(key)
            if value is not None and not isinstance(value, str):
                raise ValueError("%s 必须是字符串" % key)
            patch[key] = (value or "").strip()
    if "only_reports" in payload:
        if not isinstance(payload["only_reports"], bool):
            raise ValueError("only_reports 只能是 true / false")
        patch["only_reports"] = payload["only_reports"]
    config_module.save({"knowledge": patch})
    return knowledge_payload()


def knowledge_scan(payload):
    """扫一遍知识库，返回清单（不写库）。"""
    from . import kb_source

    payload = payload or {}
    docs_dir = (payload.get("docs_dir") or "").strip() or None
    only_reports = payload.get("only_reports")
    if only_reports is None:
        settings = config_module.load().get("knowledge") or {}
        only_reports = bool((settings or {}).get("only_reports", False))
    if not isinstance(only_reports, bool):
        raise ValueError("only_reports 只能是 true / false")
    items = kb_source.scan(docs_dir, only_reports=only_reports)
    return {"total": len(items), "only_reports": only_reports,
            "items": [{"title": item["title"], "doc_type": item["doc_type"],
                       "chars": len(item["text"]), "published": item["published"]}
                      for item in items]}


def knowledge_pull(store, payload):
    """把知识库文档导入档案库。dry_run=true 时只预览。"""
    from . import kb_source

    if not isinstance(payload, dict):
        raise ValueError("知识库导入必须是 JSON 对象")
    docs_dir = (payload.get("docs_dir") or "").strip() or None
    only_reports = payload.get("only_reports")
    if only_reports is None:
        settings = config_module.load().get("knowledge") or {}
        only_reports = bool((settings or {}).get("only_reports", False))
    if not isinstance(only_reports, bool):
        raise ValueError("only_reports 只能是 true / false")
    dry_run = payload.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run 只能是 true / false")
    handling = (payload.get("handling") or "new_version").strip()
    if handling not in ("new_version", "skip", "overwrite"):
        raise ValueError("handling 只能是 new_version / skip / overwrite")
    result = kb_source.import_all(store, docs_dir, only_reports=only_reports,
                                  duplicate_handling=handling, dry_run=dry_run)
    if not dry_run:
        store.commit()
    return result


def collector_payload():
    """采集器状态 + 上次任务的进度 + 保存的参数。页面一进来就有东西显示。"""
    from . import collector as collector_module

    settings = config_module.load().get("collector") or {}
    if not isinstance(settings, dict):
        settings = {}
    return {
        "state": collector_module.available(),
        "settings": {
            "platform": settings.get("platform") or "zhaopin",
            "city": settings.get("city") or "杭州",
            "roles": settings.get("roles") or "",
            "pages": int(settings.get("pages") or 1),
        },
        "job": collector_module.latest(),
        "schedule": collector_module.schedule_state(),
    }


def save_collector(payload):
    """记住上次用的采集参数，下次打开页面直接能点。"""
    if not isinstance(payload, dict):
        raise ValueError("采集设置必须是 JSON 对象")
    settings = config_module.load().get("collector") or {}
    if not isinstance(settings, dict):
        settings = {}
    patch = dict(settings)
    if "platform" in payload:
        value = (payload.get("platform") or "").strip()
        from . import collector as collector_module
        if value and value not in collector_module.PLATFORMS:
            raise ValueError("不认识的平台：%s" % value)
        patch["platform"] = value or "zhaopin"
    if "city" in payload:
        patch["city"] = (payload.get("city") or "").strip() or "杭州"
    if "roles" in payload:
        patch["roles"] = (payload.get("roles") or "").strip()
    if "pages" in payload:
        try:
            pages = int(payload.get("pages"))
        except (TypeError, ValueError):
            raise ValueError("pages 必须是整数")
        if pages < 1 or pages > 10:
            raise ValueError("pages 只能是 1–10")
        patch["pages"] = pages
    config_module.save({"collector": patch})
    return collector_payload()


def collector_start(payload):
    """起一次采集（后台跑）。立刻返回 job_id，进度用 GET /api/collector/job 查。"""
    from . import collector as collector_module

    if not isinstance(payload, dict):
        raise ValueError("采集请求必须是 JSON 对象")
    platform = (payload.get("platform") or "zhaopin").strip()
    city = (payload.get("city") or "杭州").strip()
    raw_roles = payload.get("roles") or ""
    if isinstance(raw_roles, str):
        roles = [item.strip() for item in raw_roles.split(",") if item.strip()]
    elif isinstance(raw_roles, list):
        roles = [str(item).strip() for item in raw_roles if str(item).strip()]
    else:
        raise ValueError("roles 必须是逗号分隔的字符串或列表")
    try:
        pages = int(payload.get("pages") or 1)
    except (TypeError, ValueError):
        raise ValueError("pages 必须是整数")
    job = collector_module.start(platform=platform, city=city, roles=roles, pages=pages)
    # 顺手记住这次用的参数，下次打开页面就是它
    try:
        save_collector({"platform": platform, "city": city,
                        "roles": ",".join(roles), "pages": pages})
    except ValueError:
        pass
    return job


def save_collector_schedule(payload):
    """保存定时采集：每周几、几点自动跑一次。"""
    from . import collector as collector_module

    return collector_module.save_schedule(payload)


def collector_job(params):
    """查一次采集的进度；没有 job_id 就返回最近那个。"""
    from . import collector as collector_module

    job_id = ((params or {}).get("id") or "").strip()
    if job_id:
        item = collector_module.job(job_id)
        if item is None:
            raise ValueError("没有这个采集任务：%s" % job_id)
        return item
    item = collector_module.latest()
    return item or {}


def diagnose(db_path=None):
    """自检：版本、路径、配置与密钥从哪来、要不要迁移、MCP 能不能连上。"""
    dirs = runtime.app_dirs()
    described = config_module.describe()
    runtime_info = runtime.read_runtime(dirs["runtime"], alive_only=True)
    model = ModelMeta.load()
    migrated = False
    if described["legacy_has_key"]:
        # 旧版 data/llm.json 里还有明文密钥：搬进钥匙串再从文件里抹掉
        migrated = config_module.migrate()["migrated"]
        described = config_module.describe()
    db = os.path.abspath(db_path or DEFAULT_DB)
    return {
        "app": {"version": APP_VERSION, "python": sys.version.split()[0],
                "platform": sys.platform},
        "paths": dirs,
        "config": described,
        "secrets": secrets_module.describe(),
        "model": {"path": os.path.join(ROOT, "schema", "model.json"),
                  "version": model.version,
                  "entities": len(model.entities), "enums": len(model.enums)},
        "database": {"path": db, "exists": os.path.exists(db)},
        "migration": {"needed": described["legacy_has_key"], "done": bool(migrated)},
        "auth": auth_module.describe(),
        "mcp": {
            "available": True,
            "command": "python -m app.mcp",
            "runtime": runtime_info,
            "connected": bool(runtime_info),
            "backend": (runtime_info or {}).get("url"),
        },
        "agents": agent_link_module.detect(),
        "presets": PRESETS,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = f"GrowthUI/{__version__}"

    def log_message(self, fmt, *args):  # 安静：只把 5xx 打到 stderr
        if args and str(args[1]).startswith("5"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---- 响应工具 ----------------------------------------------------
    def _send(self, status, body, content_type="application/json; charset=utf-8",
              extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, status=200, extra=None):
        self._send(status, payload, extra=extra)

    # ---- 访问控制 ----------------------------------------------------
    def _authorized(self):
        """三层校验：外壳一次性 token → API 令牌 → 浏览器会话 Cookie。

        一个都没配置（既没口令也没 --token）时保持原来的本地行为：放行。
        """
        token = getattr(self.server, "token", None)
        header = self.headers.get("Authorization") or ""
        if token:
            if header.startswith("Bearer ") and header[7:].strip() == token:
                return True
            if (self.headers.get("X-Growth-Token") or "") == token:
                return True
        if header.startswith("Bearer "):
            if auth_module.verify_token(header[7:].strip()):
                return True
        if auth_module.enabled():
            return self._session() is not None
        return not token

    def _session(self):
        cookie = self.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == auth_module.COOKIE_NAME:
                return auth_module.read_session(value.strip())
        return None

    def _deny(self):
        return self._json({"error": "unauthorized", "login": auth_module.enabled(),
                           "detail": "需要登录：先访问 /login，或用 Authorization: Bearer <令牌>"}, 401)

    def _security_headers(self):
        """所有响应都带的几个头；HTTPS 由反向代理终结，HSTS 交给代理加。"""
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")

    def _static(self, path):
        dist = self.server.dist
        rel = path.lstrip("/") or "index.html"
        target = os.path.normpath(os.path.join(dist, unquote(rel)))
        if not target.startswith(os.path.abspath(dist)):
            return self._json({"error": "forbidden"}, 403)
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not os.path.exists(target):
            # 前端资源（assets/index-<hash>.js）不能回退成首页：
            # 浏览器缓存了旧 index.html 时会请求已删除的旧哈希文件，
            # 把 HTML 当 JS 返回会让整页报语法错误、看起来像「执行失败」。
            if rel.startswith("assets/"):
                return self._json({"error": "not_found",
                                   "detail": "资源已更新，请刷新页面（%s）" % rel}, 404)
            if rel == "favicon.ico":
                # 没有图标就直接回 204，别让浏览器把它当页面拉一次
                return self._send(204, b"", "image/x-icon")
            # SPA 路由回退：/archive 这类路径交给前端路由
            target = os.path.join(dist, "index.html")
            if not os.path.exists(target):
                return self._json({"error": "界面还没构建：先在 web/ 执行 npm run build"}, 404)
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(target, "rb") as fp:
            body = fp.read()
        token = getattr(self.server, "token", None)
        if token and os.path.basename(target) == "index.html":
            # 外壳把令牌注入首页，前端据此带上请求头；token 为空时行为不变
            snippet = ('<script>window.__GROWTH_TOKEN__=%s</script>'
                       % json.dumps(token)).encode("utf-8")
            body = body.replace(b"</head>", snippet + b"</head>", 1)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # 前端每次构建都会换哈希名，让浏览器别拿旧的 index.html 缓存
        self.send_header("Cache-Control", "no-cache")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    # ---- 路由 --------------------------------------------------------
    # ---- 写接口（只开放「场景」：身份与目标岗位）---------------------
    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("请求体必须是 JSON 对象")
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _same_origin(self):
        """挡掉别的网页发起的写入；命令行与 MCP 没有 Origin，照常放行。"""
        origin = self.headers.get("Origin")
        if not origin:
            return True  # curl / 命令行
        host = self.headers.get("Host") or ""
        if origin.rstrip("/").endswith("//" + host):
            return True
        # 反向代理会把 Host 改成内部地址，允许用显式配置的外部地址兜底
        allowed = (getattr(self.server, "public_origin", None) or "").rstrip("/")
        return bool(allowed) and origin.rstrip("/") == allowed

    def _login(self):
        """口令换会话 Cookie；连续失败按来源地址限流。"""
        throttle = auth_module.throttle()
        key = self.client_address[0] if self.client_address else "-"
        wait = throttle.blocked(key)
        if wait:
            return self._json({"error": "too_many_attempts",
                               "detail": "尝试次数过多，请 %d 秒后再试" % wait}, 429)
        try:
            body = self._body()
        except ValueError as exc:
            return self._json({"error": "bad_request", "detail": str(exc)}, 400)
        if not auth_module.enabled():
            return self._json({"error": "no_password",
                               "detail": "还没有设置访问口令：在服务器上执行 "
                                         "python -m app.cli auth password"}, 409)
        if not self._same_origin():
            return self._json({"error": "forbidden", "detail": "只接受本站发起的登录"}, 403)
        if not auth_module.verify_password(body.get("password")):
            throttle.fail(key)
            return self._json({"error": "unauthorized", "detail": "口令不正确"}, 401)
        throttle.reset(key)
        ttl = auth_module.REMEMBER_TTL if body.get("remember") else auth_module.SESSION_TTL
        token = auth_module.issue_session(ttl=ttl)
        secure = self._is_secure() or (getattr(self.server, "behind_proxy", False)
                                       and (self.headers.get("X-Forwarded-Proto") or "").lower()
                                       == "https")
        cookie = "%s=%s; Path=%s; HttpOnly; SameSite=Lax; Max-Age=%d%s" % (
            auth_module.COOKIE_NAME, token,
            (getattr(self.server, "base_path", "") or "/"),
            ttl, "; Secure" if secure else "")
        return self._json({"ok": True, "expires_in": ttl}, extra={"Set-Cookie": cookie})

    def _logout(self):
        cookie = "%s=; Path=%s; HttpOnly; SameSite=Lax; Max-Age=0" % (
            auth_module.COOKIE_NAME, (getattr(self.server, "base_path", "") or "/"))
        return self._json({"ok": True}, extra={"Set-Cookie": cookie})

    def _is_secure(self):
        return bool(getattr(self.server, "secure", False))

    def _redirect(self, location):
        base = getattr(self.server, "base_path", "") or ""
        if base and location.startswith("/"):
            location = base + location
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()

    def _login_page(self):
        """一张不依赖前端构建的登录页：口令错了、锁了、没设口令都能说清楚。"""
        page = (LOGIN_HTML.replace("{{APP_VERSION}}", APP_VERSION)
                .replace("{{BASE}}", getattr(self.server, "base_path", "") or ""))
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def _write(self, handler):
        if not self._same_origin():
            return self._json({"error": "forbidden", "detail": "只接受本站发起的写入"}, 403)
        try:
            return self._json(handler())
        except ValueError as exc:
            return self._json({"error": "bad_request", "detail": str(exc)}, 400)
        except NotFound as exc:
            return self._json({"error": "not_found", "detail": str(exc)}, 404)
        except Conflict as exc:
            return self._json({"error": "conflict", "detail": str(exc)}, 409)
        except ModelError as exc:
            return self._json({"error": "invalid", "detail": str(exc)}, 400)
        except role_template_module.TemplateError as exc:
            # 模板不合规是用法问题，不是服务器坏了
            return self._json({"error": "invalid", "detail": str(exc)}, 400)
        except analysis_ai.AnalysisError as exc:
            return self._json({"error": "analysis_failed", "detail": str(exc)}, 502)
        except ai_insight.InsightError as exc:
            return self._json({"error": "insight_failed", "detail": str(exc)}, 502)
        except ExtractError as exc:
            # 提取失败（模型报错、输出不合契约）是上游问题，按 502 回；参数问题在下面
            return self._json({"error": "extract_failed", "detail": str(exc)}, 502)
        except Exception as exc:  # noqa: BLE001 - 本地单用户，返回可读错误更重要
            return self._json({"error": "internal_error", "detail": str(exc)}, 500)

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        api = self.server.api
        # 登录接口自己校验口令，不能被 _authorized() 先挡掉
        if path == "/api/auth/login":
            return self._login()
        if path == "/api/auth/logout":
            return self._logout()
        if not self._authorized():
            return self._deny()
        if path == "/api/profile":
            return self._write(lambda: api.save_profile(self._body()))
        if path == "/api/target-roles":
            return self._write(lambda: api.save_target_role(self._body()))
        if path == "/api/llm":
            return self._write(lambda: save_llm(self._body()))
        if path == "/api/knowledge":
            return self._write(lambda: save_knowledge(self._body()))
        if path == "/api/knowledge/scan":
            return self._write(lambda: knowledge_scan(self._body()))
        if path == "/api/knowledge/pull":
            return self._write(lambda: knowledge_pull(api.store, self._body()))
        if path == "/api/collector":
            return self._write(lambda: save_collector(self._body()))
        if path == "/api/collector/run":
            return self._write(lambda: collector_start(self._body()))
        if path == "/api/collector/schedule":
            return self._write(lambda: save_collector_schedule(self._body()))
        if path == "/api/report/run":
            def run_report():
                body = self._body()
                persist = body.get("persist", True)
                web = body.get("web", True)
                if not isinstance(persist, bool):
                    raise ValueError("persist 只能是 true / false")
                settings = config_module.load().get("analysis") or {}
                if not isinstance(settings, dict):
                    settings = {}
                if not isinstance(web, bool):
                    web = bool(settings.get("web", True))
                report = analysis_ai.run(
                    api.store, persist=persist, web=web,
                    backend=settings.get("search_backend") or None,
                    fixed=api.fixed_analysis_frame() or None)
                if persist:
                    api.store.commit()
                return report

            return self._write(run_report)
        if path == "/api/career":
            return self._write(lambda: api.save_work_history(self._body()))
        if path.startswith("/api/career/"):
            record_id = path.rsplit("/", 1)[-1]
            return self._write(lambda: api.save_work_history(self._body(), record_id))
        if path == "/api/llm/test":
            return self._write(lambda: test_llm())
        if path.startswith("/api/target-roles/"):
            role_id = path.rsplit("/", 1)[-1]
            return self._write(lambda: api.save_target_role(self._body(), role_id))
        if path == "/api/items/propose":
            return self._write(lambda: api.propose_items(self._body()))
        if path == "/api/documents/import":
            return self._write(lambda: api.import_document(self._body()))
        if path.startswith("/api/documents/") and path.endswith("/extract"):
            document_id = path[len("/api/documents/"):-len("/extract")].strip("/")
            def run_extract(document_id=document_id):
                body = self._body()
                force = bool(body.get("force"))
                max_fragments = body.get("max_fragments")
                if max_fragments is not None:
                    try:
                        max_fragments = int(max_fragments)
                    except (TypeError, ValueError):
                        raise ValueError("max_fragments 需要整数")
                # 提取只产 pending 建议；确认入库仍在服务器命令行（ai confirm）
                result = Extraction(api.store).run(
                    document_id, max_fragments=max_fragments,
                    trigger_type="agent_api", skip_existing=not force)
                api.store.commit()
                if result.get("skipped"):
                    return {"skipped": True, "document_id": document_id,
                            "reason": result.get("reason"),
                            "last_extracted_at": result.get("last_extracted_at"),
                            "next": "这份资料已经提取过；要重跑加 force=true"}
                return dict({key: result.get(key) for key in
                             ("job_id", "batch_id", "proposal_ids", "proposal_count",
                              "duration_ms", "usage", "model", "coverage", "notes")},
                            next="建议已落库但未生效：在服务器执行 "
                                 "python -m app.cli ai confirm <建议ID> 才会写进档案")
            return self._write(run_extract)
        if path == "/api/role-template/generate":
            return self._write(lambda: api.role_template_generate(self._body()))
        if path == "/api/role-template/check":
            return self._write(lambda: api.role_template_check(self._body()))
        if path == "/api/admin/prompt":
            return self._write(lambda: _save_admin_prompt(self._body()))
        if path == "/api/admin/fixed":
            return self._write(lambda: api.set_fixed_analysis(self._body()))
        if path == "/api/admin/search":
            def save_search():
                body = self._body()
                patch = {}
                if "web" in body:
                    if not isinstance(body["web"], bool):
                        raise ValueError("web 只能是 true / false")
                    patch["web"] = body["web"]
                if "search_backend" in body:
                    from . import websearch
                    backend = str(body["search_backend"]).strip()
                    if backend not in websearch.BACKENDS:
                        raise ValueError("检索后端只能是：%s" % "、".join(websearch.BACKENDS))
                    patch["search_backend"] = backend
                return _save_admin_settings(patch)
            return self._write(save_search)
        if path == "/api/insight/run":
            def run_insight():
                body = self._body()
                kind = str(body.get("kind") or "").strip()
                if kind not in ai_insight.PROMPTS:
                    raise ValueError("kind 只能是 capability / market")
                city = body.get("city") or None
                return ai_insight.generate(api.store, kind, city=city)

            return self._write(run_insight)
        if path == "/api/agent-link":
            return self._write(lambda: agent_link_install(self._body(), server=self.server, handler=self))
        return self._json({"error": "not found", "path": path}, 404)

    def do_DELETE(self):
        if not self._authorized():
            return self._deny()
        path = urlparse(self.path).path.rstrip("/") or "/"
        api = self.server.api
        if path.startswith("/api/target-roles/"):
            role_id = path.rsplit("/", 1)[-1]
            return self._write(lambda: api.delete_target_role(role_id))
        if path.startswith("/api/career/"):
            record_id = path.rsplit("/", 1)[-1]
            return self._write(lambda: api.delete_work_history(record_id))
        return self._json({"error": "not found", "path": path}, 404)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        params = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
        # 登录页与静态资源不校验会话；数据接口一律校验
        if path == "/api/auth/status":
            session = self._session()
            return self._json({"enabled": auth_module.enabled(),
                               "authenticated": self._authorized(),
                               "expires_in": (session or {}).get("expires_in"),
                               "token_auth": bool(getattr(self.server, "token", None))})
        if path.startswith("/api/") and not self._authorized():
            return self._deny()
        if auth_module.enabled() and not self._authorized():
            # 没登录时只给登录页：其余路径（含 SPA 路由与静态资源）一律跳过去
            if path == "/login":
                return self._login_page()
            return self._redirect("/login")
        if path == "/login":
            return self._redirect("/")
        if path == "/logout":
            return self._redirect("/login")
        api = self.server.api
        try:
            if path == "/api/health":
                return self._json(api.health())
            if path == "/api/diagnose":
                return self._json(diagnose(api.db_path))
            if path == "/api/agent-link":
                return self._json(agent_link_status(params, server=self.server, handler=self))
            if path == "/api/knowledge":
                return self._json(knowledge_payload())
            if path == "/api/collector":
                return self._json(collector_payload())
            if path == "/api/collector/job":
                return self._json(collector_job(params))
            if path == "/api/summary":
                return self._json(api.summary())
            if path == "/api/items":
                return self._json(api.items(params))
            if path == "/api/projects":
                return self._json(api.projects())
            if path.startswith("/api/projects/"):
                return self._json(api.project(path.rsplit("/", 1)[-1]))
            if path == "/api/documents":
                return self._json(api.documents(params))
            if path == "/api/growth":
                return self._json(api.growth(int(params.get("months") or 12)))
            if path == "/api/insights/trend":
                return self._json(api.trend(params))
            if path == "/api/insights/mix":
                return self._json(api.mix())
            if path == "/api/insights/heatmap":
                return self._json(api.heatmap(int(params.get("weeks") or 26)))
            if path == "/api/goals":
                return self._json(api.goals())
            if path == "/api/profile":
                return self._json(api.profile())
            if path == "/api/target-roles":
                return self._json(api.target_roles())
            if path == "/api/llm":
                return self._json(llm_payload())
            if path == "/api/career":
                return self._json(api.career_history())
            if path == "/api/report":
                return self._json(api.report())
            if path == "/api/market":
                return self._json(api.market(params.get("city")))
            if path == "/api/capabilities":
                return self._json(api.capabilities())
            if path.startswith("/api/capabilities/"):
                return self._json(api.capability(path.rsplit("/", 1)[-1]))
            if path == "/api/role-templates":
                return self._json(api.role_templates())
            if path.startswith("/api/role-templates/"):
                return self._json(api.role_template(unquote(path.rsplit("/", 1)[-1])))
            if path == "/api/admin":
                return self._json(_admin_payload(api))
            if path.startswith("/api/"):
                return self._json({"error": "not found", "path": path}, 404)
            return self._static(path)
        except FileNotFoundError as exc:
            return self._json({"error": "not found", "detail": str(exc)}, 404)
        except role_template_module.TemplateError as exc:
            return self._json({"error": "not_found", "detail": str(exc)}, 404)
        except agent_link_module.AgentLinkError as exc:
            return self._json({"error": "bad_request", "detail": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001 - 单用户本地服务，返回可读错误更重要
            return self._json({"error": "internal_error", "detail": str(exc)}, 500)


def make_server(db_path, port=8765, host="127.0.0.1", dist=DEFAULT_DIST, token=None,
                public_origin=None, behind_proxy=False, base_path=None):
    """建好但还没启动的服务；给 serve() 与一键启动脚本复用。

    port 传 0 时由系统分配空闲端口，真实端口从 ``server.server_address[1]`` 取。
    ``public_origin`` 是反向代理下的外部地址（如 ``https://growth.example.com``），
    用来放行同源写入；``behind_proxy`` 打开后信任 ``X-Forwarded-Proto`` 决定 Cookie 是否 Secure。
    """
    server = ThreadingHTTPServer((host, port), Handler)
    server.api = Api(db_path)
    server.dist = os.path.abspath(dist)
    server.token = token or None
    server.public_origin = (public_origin or os.environ.get("GROWTH_PUBLIC_ORIGIN") or "").strip()
    server.behind_proxy = bool(behind_proxy
                               or os.environ.get("GROWTH_BEHIND_PROXY") in ("1", "true", "yes"))
    # 部署在子路径（如 /growth/）时：nginx 已经剥掉前缀，这里只用于重定向与 Cookie 路径
    raw_base = (base_path or os.environ.get("GROWTH_BASE_PATH") or "").strip()
    server.base_path = ("/" + raw_base.strip("/")) if raw_base.strip("/") else ""
    return server


def serve(db_path, host="127.0.0.1", port=8765, dist=DEFAULT_DIST,
          token=None, runtime_path=None, public_origin=None, behind_proxy=False,
          base_path=None):
    server = make_server(db_path, port, host, dist, token=token,
                         public_origin=public_origin, behind_proxy=behind_proxy,
                         base_path=base_path)
    actual_port = server.server_address[1]
    url = "http://%s:%d/" % (host, actual_port)
    if token:
        runtime_path = runtime_path or runtime.app_dirs()["runtime"]
        runtime.write_runtime(runtime_path, {
            "port": actual_port, "token": token, "url": url,
            "db": os.path.abspath(db_path),
        })
        # 机器可读的一行，外壳/脚本据此连过来；人看的提示走 stderr
        print(json.dumps({"port": actual_port, "token": token,
                          "pid": os.getpid(), "url": url}), flush=True)
        print("个人成长档案界面：%s（Ctrl+C 停止）" % url, file=sys.stderr)
    else:
        print("个人成长档案界面：%s（Ctrl+C 停止）" % url)
    if not auth_module.enabled() and host not in ("127.0.0.1", "localhost", "::1"):
        print("警告：监听在 %s 但还没设访问口令，任何人都能打开。"
              "先执行 python -m app.cli auth password" % host, file=sys.stderr)
    # 定时采集：设置里开了才真的跑，没开时线程只是每小时看一眼
    try:
        from . import collector as collector_module

        collector_module.start_scheduler(log=lambda message: print(message, file=sys.stderr))
    except Exception as exc:  # noqa: BLE001 - 调度起不来不该影响服务
        print("定时采集没起来：%s" % exc, file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if token and runtime_path:
            runtime.clear_runtime(runtime_path, pid=os.getpid())


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m app.web",
        description="启动界面（默认 127.0.0.1；放到服务器上用 --host 0.0.0.0 并先设口令）")
    parser.add_argument("--db", default="data/growth.db", help="数据库路径")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认只监听本机）")
    parser.add_argument("--port", type=int, default=8765, help="端口")
    parser.add_argument("--dist", default=DEFAULT_DIST, help="前端构建产物目录")
    parser.add_argument("--token", default=None,
                        help="访问令牌；给了就要求请求带 Bearer，留空为本地开发的老行为")
    parser.add_argument("--runtime", default=None,
                        help="runtime.json 路径（默认 %%APPDATA%%/Growth/runtime.json）")
    parser.add_argument("--public-origin", default=None, dest="public_origin",
                        help="反向代理下的外部地址，如 https://growth.example.com")
    parser.add_argument("--behind-proxy", action="store_true", dest="behind_proxy",
                        help="信任 X-Forwarded-Proto：HTTPS 时给会话 Cookie 加 Secure")
    parser.add_argument("--base-path", default=None, dest="base_path",
                        help="部署在子路径时填前缀（如 /growth），用于重定向与 Cookie 路径")
    args = parser.parse_args(argv)
    if not os.path.exists(args.db):
        print("找不到数据库：%s（先执行 python -m app.cli init）" % args.db, file=sys.stderr)
        return 2
    token = args.token
    if token is None and args.port == 0:
        token = runtime.new_token()  # 随机端口通常是壳在拉起，顺手生成令牌
    serve(args.db, args.host, args.port, args.dist, token=token,
          runtime_path=args.runtime, public_origin=args.public_origin,
          behind_proxy=args.behind_proxy, base_path=args.base_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
