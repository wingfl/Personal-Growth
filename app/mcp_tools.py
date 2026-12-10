"""MCP 工具定义。

每个工具都是一层薄封装：调 `app/web.py` 已有的接口，把响应裁成 agent 好读的形状。
不在这里做业务计算——分析口径留在 `app/analysis_ai.py`，避免出现第二个真相。

工具分三类：
- 读：scenario_get、items_search、item_get、projects_list、capabilities_get、
      market_position、report_get、role_template_get、diagnose、documents_list。
- 写提案：items_propose（候选事项 → pending 建议）、document_import（导入原始资料）、
  document_extract（对一份已导入资料跑一次 AI 提取，产出 pending 建议）。
  它们都不改正式档案：建议要用户 `ai confirm` 之后才变成事项。每条候选必须带
  指向真实片段的 quote，`idempotency_key` 相同只建一条建议。
- 岗位模板：role_template_generate（按标签起草）、template_check（三道体检）。
  模板是分析口径的输入参数，不是档案事实；生成后要人看过再用。
- 其余写：report_run（重算分析报告并落快照）——报告是派生数据，不碰档案；
  scenario_set（改身份/薪资/目标岗位）——场景是分析输入，不是档案事实。
- 探活：llm_test（真调一次模型，只回能不能用、多久、回了什么）。
"""

from __future__ import annotations

import json
from urllib.parse import quote


class ToolError(Exception):
    """工具层错误：参数不合法、资源不存在。"""

    def __init__(self, code: str, detail: str):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- 参数校验

def _int(args, key, default, low=0, high=1000):
    value = args.get(key, default)
    if value is None:
        return default
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ToolError("E_VALIDATION", "%s 需要整数" % key)
    if value < low or value > high:
        raise ToolError("E_VALIDATION", "%s 需要在 %d–%d 之间" % (key, low, high))
    return value


def _str(args, key, default="", limit=120):
    value = args.get(key, default)
    if value is None:
        return default
    value = str(value).strip()
    if len(value) > limit:
        raise ToolError("E_VALIDATION", "%s 过长（上限 %d 字）" % (key, limit))
    return value


# ---------------------------------------------------------------- 读工具

def scenario_get(client, args):
    profile = client.get("/api/profile")
    roles = client.get("/api/target-roles")
    career = client.get("/api/career")
    return {
        "identity": {
            "title": profile.get("current_title"),
            "city": profile.get("city"),
            "industry": profile.get("industry"),
            "years": profile.get("years_of_experience"),
            "current_salary": profile.get("current_salary"),
            "expected_salary": profile.get("expected_salary"),
            "target_position": profile.get("target_position"),
        },
        "target_roles": [
            {"name": item["name"], "family": item["role_family"], "city": item.get("city"),
             "level": item.get("level"), "keywords": item.get("keywords"),
             "primary": item.get("is_primary"), "active": item.get("is_active")}
            for item in roles.get("items", [])
        ],
        "career": [
            {"company": item.get("company"), "title": item.get("title"),
             "start": item.get("start_date"), "end": item.get("end_date"),
             "current": item.get("is_current"), "months": item.get("months"),
             "salary": item.get("salary")}
            for item in career.get("items", [])
        ],
    }


PROFILE_TEXT_FIELDS = (
    # (入参名, 上限字数, 接口字段名)
    ("display_name", 60, "display_name"),
    ("current_title", 60, "current_title"),
    ("company", 80, "current_company"),
    ("industry", 40, "industry"),
    ("city", 40, "location_city"),
    ("target_position", 60, "target_position"),
    ("summary", 1000, "summary"),
)
PROFILE_INT_FIELDS = (
    ("years_of_experience", 0, 80),
    ("current_salary", 0, 10000000),
    ("expected_salary", 0, 10000000),
)


def _profile_body(args):
    """把 agent 传来的场景字段翻成接口字段（city → location_city，company → current_company）。"""
    body = {}
    for arg, limit, column in PROFILE_TEXT_FIELDS:
        value = _str(args, arg, "", limit)
        if value:
            body[column] = value
    for arg, low, high in PROFILE_INT_FIELDS:
        if args.get(arg) is not None:
            body[arg] = _int(args, arg, None, low, high)
    return body


def _role_body(raw, index):
    """单个目标岗位：name 必填，其余可选；keywords 可给数组或逗号串。"""
    if not isinstance(raw, dict):
        raise ToolError("E_VALIDATION", "target_roles[%d] 必须是对象" % index)
    body = {}
    for key, limit in (("name", 60), ("role_family", 40), ("city", 40),
                       ("level", 40), ("notes", 500)):
        value = _str(raw, key, "", limit)
        if value:
            body[key] = value
    if "role_id" in raw and raw.get("role_id"):
        body["role_id"] = str(raw["role_id"]).strip()
    if "keywords" in raw:
        keywords = raw["keywords"]
        if isinstance(keywords, str):
            keywords = [part.strip() for part in keywords.replace("，", ",").split(",")]
        if not isinstance(keywords, list) or not all(isinstance(item, str) for item in keywords):
            raise ToolError("E_VALIDATION", "target_roles[%d].keywords 必须是字符串数组" % index)
        body["keywords"] = [item.strip() for item in keywords if item.strip()][:20]
    for flag in ("is_primary", "is_active"):
        if flag in raw:
            if not isinstance(raw[flag], bool):
                raise ToolError("E_VALIDATION",
                                "target_roles[%d].%s 只能是 true / false" % (index, flag))
            body[flag] = raw[flag]
    return body


def scenario_set(client, args):
    """改身份/薪资/目标岗位。场景是分析输入，不是档案事实，所以允许 agent 直接写。"""
    profile = _profile_body(args)
    roles = args.get("target_roles")
    if roles is not None:
        if not isinstance(roles, list):
            raise ToolError("E_VALIDATION", "target_roles 必须是数组")
        if len(roles) > 20:
            raise ToolError("E_VALIDATION", "一次最多改 20 个目标岗位")
        roles = [body for body in (_role_body(raw, index) for index, raw in enumerate(roles))
                 if body]
    if not profile and not roles:
        raise ToolError("E_VALIDATION",
                        "没有要改的字段：给 city/target_position/… 或 target_roles")
    changed = []
    if profile:
        client.post("/api/profile", profile, timeout=30)
        changed.extend(sorted(profile))
    role_names = []
    for body in roles or []:
        role_id = body.pop("role_id", None)
        path = "/api/target-roles/%s" % quote(role_id) if role_id else "/api/target-roles"
        client.post(path, body, timeout=30)
        role_names.append("%s%s" % (body.get("name") or role_id or "(未命名)",
                                    "（更新）" if role_id else "（新增）"))
    current = scenario_get(client, {})
    return {
        "changed": {"profile": changed, "target_roles": role_names},
        "identity": current["identity"],
        "target_roles": current["target_roles"],
        "next": "场景是分析输入，改完重跑 report_run 才会反映到报告；档案事实（事项/证据）没动",
    }


def items_search(client, args):
    limit = _int(args, "limit", 20, 1, 100)
    params = {
        "q": _str(args, "q", "", 60) or None,
        "type": _str(args, "type", "", 20) or None,
        "from": _str(args, "from", "", 10) or None,
        "to": _str(args, "to", "", 10) or None,
        "project_id": _str(args, "project_id", "", 40) or None,
        "offset": _int(args, "offset", 0, 0, 100000),
        "limit": limit,
    }
    data = client.get("/api/items", params)
    return {
        "total": data.get("total"),
        "returned": len(data.get("items", [])),
        "items": [
            {"id": item["id"], "date": (item.get("occurred_at") or "")[:10],
             "title": item.get("title"), "type": item.get("item_type"),
             "project": item.get("project_name"),
             "capabilities": [{"name": cap["name"], "strength": cap.get("avg_strength")}
                              for cap in item.get("capabilities", [])],
             "quote": (item.get("quote") or "")[:160]}
            for item in data.get("items", [])
        ],
    }


def item_get(client, args):
    item_id = _str(args, "id", "", 40)
    if not item_id:
        raise ToolError("E_VALIDATION", "需要 id")
    data = client.get("/api/items", {"limit": 200})
    for item in data.get("items", []):
        if item["id"] == item_id:
            return item
    # 翻页兜底：最近 200 条之外的事项
    offset = 200
    while offset < min(int(data.get("total") or 0), 2000):
        page = client.get("/api/items", {"limit": 200, "offset": offset})
        for item in page.get("items", []):
            if item["id"] == item_id:
                return item
        offset += 200
    raise ToolError("E_NOT_FOUND", "没有 id 为 %s 的事项" % item_id)


def projects_list(client, args):
    data = client.get("/api/projects")
    return {
        "span": data.get("span"),
        "projects": [
            {"id": item["id"], "name": item.get("name"), "status": item.get("status"),
             "summary": (item.get("summary") or "")[:160],
             "items": item.get("item_count"),
             "span": [item.get("span_start"), item.get("span_end")],
             "capabilities": [{"name": cap["name"], "strength": cap.get("avg_strength")}
                              for cap in item.get("capabilities", [])]}
            for item in data.get("items", [])
        ],
    }


def capabilities_get(client, args):
    data = client.get("/api/capabilities")
    return {
        "items": [
            {"code": item["code"], "name": item["name"], "group": item.get("group"),
             "strength": item.get("avg_strength"), "statement": item.get("statement")}
            for item in data.get("items", [])
        ],
        "demand": data.get("demand"),
    }


def market_position(client, args):
    data = client.get("/api/market")
    return {
        "city": data.get("city"),
        "salary": {"p25": data.get("p25"), "p50": data.get("p50"), "p75": data.get("p75")},
        "band": data.get("band"),
        "gaps": [
            {"name": gap.get("name"), "share": gap.get("high_share"),
             "strength": gap.get("avg_strength")}
            for gap in data.get("fit", [])
        ],
        "caveat": "样本来自公开招聘列表，薪资按岗位写明的区间统计",
    }


def report_get(client, args):
    return client.get("/api/report")


def documents_list(client, args):
    """已导入的资料清单：id、标题、类型、期间、片段数、待审建议数。"""
    params = {"limit": _int(args, "limit", 50, 1, 200),
              "offset": _int(args, "offset", 0, 0, 100000)}
    payload = client.get("/api/documents", params)
    return {
        "total": payload.get("total"),
        "offset": payload.get("offset"),
        "limit": payload.get("limit"),
        "items": [
            {"id": item.get("id"), "title": item.get("title"),
             "doc_type": item.get("doc_type"),
             "period_start": item.get("period_start"),
             "period_end": item.get("period_end"),
             "fragment_count": item.get("fragment_count"),
             "proposals": item.get("proposal_counts") or {}}
            for item in payload.get("items") or []
        ],
    }


def role_template_get(client, args):
    """模板由 WP4 生成；这里读的是生成结果本身，不做任何起草。"""
    payload = client.get("/api/role-templates")
    name = _str(args, "name", "", 60)
    if name:
        for item in payload.get("items") or []:
            if name in (item.get("file"), item.get("code"), item.get("tag")):
                return client.get("/api/role-templates/%s" % quote(name))
        raise ToolError("E_NOT_FOUND", "没有名为 %s 的岗位模板" % name)
    return {"available": bool(payload.get("items")), "dir": payload.get("dir"),
            "total": payload.get("total"), "templates": payload.get("items") or []}


def diagnose(client, args):
    health = client.get("/api/health")
    return {
        "backend": client.base_url,
        "ok": health.get("ok"),
        "db": health.get("db"),
        "counts": health.get("counts"),
        "generated_at": health.get("generated_at"),
    }


# ---------------------------------------------------------------- 写提案

def _quote_rows(raw):
    """把候选里的 evidences 规范化：每条必须有 fragment_id 与 quote。"""
    if not isinstance(raw, list) or not raw:
        raise ToolError("E_VALIDATION", "每条候选都要带 evidences（含 fragment_id 与 quote）")
    rows = []
    for index, row in enumerate(raw[:20]):
        if not isinstance(row, dict):
            raise ToolError("E_VALIDATION", "evidences[%d] 必须是对象" % index)
        fragment_id = str(row.get("fragment_id") or "").strip()
        quote = str(row.get("quote") or "").strip()
        if not fragment_id or not quote:
            raise ToolError("E_VALIDATION",
                            "evidences[%d] 缺少 fragment_id 或 quote" % index)
        clean = {"fragment_id": fragment_id, "quote": quote[:2000]}
        relevance = row.get("relevance_type")
        if relevance:
            clean["relevance_type"] = str(relevance)
        if row.get("quote_char_start") is not None:
            clean["quote_char_start"] = row["quote_char_start"]
        rows.append(clean)
    return rows


def items_propose(client, args):
    """把候选事项提交为 pending 建议；重复调用不重复建建议。"""
    candidates = args.get("items")
    if not isinstance(candidates, list) or not candidates:
        raise ToolError("E_VALIDATION", "items 必须是非空数组")
    if len(candidates) > 50:
        raise ToolError("E_VALIDATION", "一次最多提交 50 条候选")
    shared = _str(args, "idempotency_key", "", 200) or None

    clean = []
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            raise ToolError("E_VALIDATION", "items[%d] 必须是对象" % index)
        evidences = _quote_rows(raw.get("evidences"))
        payload = raw.get("payload")
        if payload is not None and not isinstance(payload, dict):
            raise ToolError("E_VALIDATION", "items[%d].payload 必须是对象" % index)
        entity = str(raw.get("entity") or "work_item").strip()
        body = {"entity": entity, "evidences": evidences}
        if payload is not None:
            body["payload"] = payload
        else:
            body.update({k: v for k, v in raw.items()
                         if k not in ("entity", "payload", "idempotency_key",
                                      "evidences", "reason", "job_id", "batch_id")})
        key = str(raw.get("idempotency_key") or shared or "").strip()
        if key:
            if len(key) > 200:
                raise ToolError("E_VALIDATION", "items[%d].idempotency_key 过长" % index)
            body["idempotency_key"] = key
        if raw.get("reason"):
            body["reason"] = str(raw["reason"])[:500]
        clean.append(body)

    result = client.post("/api/items/propose", {"items": clean}, timeout=60)
    return {
        "created": result.get("created"),
        "duplicated": result.get("duplicated"),
        "skipped": result.get("skipped"),
        "pending_total": result.get("pending_total"),
        "items": [{"id": item["id"], "entity": item.get("entity"),
                   "name": item.get("name"), "summary": item.get("summary"),
                   "status": item.get("status"),
                   "idempotency_key": item.get("idempotency_key"),
                   "requirements": item.get("requirements"),
                   "evidence_count": item.get("evidence_count")}
                  for item in result.get("items", [])],
        "duplicates": result.get("duplicates", []),
        "skips": result.get("skips", []),
        "next": "建议已落库但未生效；用户 `python -m app.cli ai confirm <id>` 确认后才会变成事项",
    }


def document_import(client, args):
    """导入一份原始资料（文件路径或正文），落库后需要再跑提取才有建议。"""
    path = _str(args, "path", "", 500)
    text = args.get("text")
    if path and isinstance(text, str) and text.strip():
        raise ToolError("E_VALIDATION", "path 与 text 只能给一个")
    if not path and not (isinstance(text, str) and text.strip()):
        raise ToolError("E_VALIDATION", "path 与 text 至少给一个")
    body = {"duplicate_handling": _str(args, "duplicate_handling", "skip", 20) or "skip"}
    for key, limit in (("doc_type", 30), ("title", 200), ("period_start", 10),
                       ("period_end", 10), ("external_id", 200), ("external_url", 500),
                       ("format", 20)):
        value = _str(args, key, "", limit)
        if value:
            body[key] = value
    if path:
        body["path"] = path
    else:
        body["text"] = text
    result = client.post("/api/documents/import", body, timeout=60)
    return {
        "status": result.get("status"),
        "document_id": result.get("document_id"),
        "title": result.get("title"),
        "doc_type": result.get("doc_type"),
        "fragment_count": result.get("fragment_count"),
        "version_no": result.get("version_no"),
        "content_hash": result.get("content_hash"),
        "duplicate": result.get("status") == "duplicate",
        "next": ("资料已在库里；要对它跑提取，把 document_id 传给 document_extract"
                 if result.get("document_id") else None),
    }


def document_extract(client, args):
    """对一份已导入资料跑一次 AI 提取，产出 pending 建议（不写正式档案）。"""
    document_id = _str(args, "document_id", "", 60)
    if not document_id:
        raise ToolError("E_VALIDATION", "document_id 不能为空")
    body = {"force": bool(args.get("force"))}
    if args.get("max_fragments") is not None:
        body["max_fragments"] = _int(args, "max_fragments", 0, 1, 2000)
    result = client.post("/api/documents/%s/extract" % quote(document_id, safe=""),
                         body, timeout=600)
    if result.get("skipped"):
        return {"skipped": True, "document_id": document_id,
                "reason": result.get("reason"),
                "last_extracted_at": result.get("last_extracted_at"),
                "next": "这份资料已经提取过；要重跑加 force=true"}
    return {
        "document_id": document_id,
        "job_id": result.get("job_id"),
        "batch_id": result.get("batch_id"),
        "proposal_count": result.get("proposal_count"),
        "proposal_ids": result.get("proposal_ids"),
        "model": result.get("model"),
        "duration_ms": result.get("duration_ms"),
        "usage": result.get("usage"),
        "coverage": result.get("coverage"),
        "notes": result.get("notes"),
        "next": "建议已落库但未生效；用户在服务器上执行 "
                "python -m app.cli ai confirm <建议ID> 确认后才会写进档案",
    }


def role_template_generate(client, args):
    """按岗位标签起草一份模板；默认用本机语料（不调模型），save=false 只预览。"""
    tag = _str(args, "tag", "", 60)
    if not tag:
        raise ToolError("E_VALIDATION", "tag 不能为空")
    body = {"tag": tag}
    codes = args.get("codes")
    if codes is not None:
        if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
            raise ToolError("E_VALIDATION", "codes 必须是字符串数组")
        body["codes"] = [code.strip() for code in codes if code.strip()]
    for key in ("save", "use_llm"):
        if key in args:
            value = args[key]
            if not isinstance(value, bool):
                raise ToolError("E_VALIDATION", "%s 只能是 true / false" % key)
            body[key] = value
    # 调模型起草要跑几轮生成，比写提案慢；给足 120 s
    result = client.post("/api/role-template/generate", body, timeout=120)
    return {
        "code": result.get("code"),
        "path": result.get("path"),
        "drafted_by": result.get("drafted_by"),
        "draft": result.get("draft"),
        "competencies": result.get("competencies"),
        "activities": result.get("activities"),
        "problems": result.get("problems") or [],
        "template": result.get("template"),
        "next": ("模板已落盘，跑 template_check 看三道体检" if result.get("path")
                 else "只做了预览；要保存请传 save=true"),
    }


def template_check(client, args):
    """岗位模板体检：schema、JD 覆盖、本人证据覆盖，一次说清能不能进流水线。"""
    name = _str(args, "name", "", 60)
    if not name:
        raise ToolError("E_VALIDATION", "name 不能为空")
    report = client.post("/api/role-template/check", {"name": name}, timeout=60)
    jd = report.get("jd") or {}
    history = report.get("history") or {}
    return {
        "file": report.get("file"),
        "tag": report.get("tag"),
        "version": report.get("version"),
        "draft": report.get("draft"),
        "ok": report.get("ok"),
        "schema": report.get("schema"),
        "jd": {"samples": jd.get("total"), "requirements": jd.get("requirements"),
               "skipped": jd.get("skipped"),
               "unmapped_ratio": jd.get("unmapped_ratio"),
               "zero_required": jd.get("zero_required"),
               "zero_declared": jd.get("zero_declared")},
        "history": {"uncalibrated": history.get("uncalibrated"),
                    "per_code": history.get("per_code")},
        "next": ("可以进流水线" if report.get("ok")
                 else "先按上面的问题改模板，再跑一次 template_check"),
    }


def report_run(client, args):
    """重算分析报告并落一份快照；报告是派生数据，不改档案事实。"""
    persist = args.get("persist", True)
    if not isinstance(persist, bool):
        raise ToolError("E_VALIDATION", "persist 只能是 true / false")
    report = client.post("/api/report/run", {"persist": persist}, timeout=180)
    return {
        "persist": persist,
        "generated_at": report.get("generated_at"),
        "snapshot_id": report.get("snapshot_id"),
        "headline": report.get("headline"),
        "method": report.get("method"),
        "basis": report.get("basis"),
        "scores": report.get("scores"),
        "gaps": report.get("gaps"),
        "strengths": report.get("strengths"),
        "next_steps": report.get("next_steps"),
        "next": "报告已按当前档案重算；要让它变化，先确认新的事项或能力证据",
    }


def llm_test(client, args):
    """真调一次模型：只回能不能用、多久、回了什么，不回密钥。"""
    result = client.post("/api/llm/test", {}, timeout=120)
    return {
        "ok": result.get("ok"),
        "model": result.get("model"),
        "base_url": result.get("base_url"),
        "duration_ms": result.get("duration_ms"),
        "usage": result.get("usage"),
        "reply": result.get("reply"),
        "next": ("模型可用；提取、分析、重标都能跑" if result.get("ok")
                 else "模型没回话：先看 diagnose 的 config/secrets 段，再确认网络与密钥"),
    }


TOOLS = [
    {
        "name": "scenario_get",
        "description": "读当前场景：身份与薪资参数、目标岗位列表、工作经历分段。分析前先调它。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": scenario_get,
    },
    {
        "name": "scenario_set",
        "description": "改场景：身份与薪资参数、目标岗位（可新增/更新/设为主要方向）。"
                       "场景是分析输入，不是档案事实，所以这里直接写；改完重跑 report_run。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "display_name": {"type": "string"},
                "current_title": {"type": "string", "description": "当前职位"},
                "company": {"type": "string", "description": "当前公司"},
                "industry": {"type": "string"},
                "city": {"type": "string", "description": "所在城市"},
                "years_of_experience": {"type": "integer", "minimum": 0, "maximum": 80},
                "current_salary": {"type": "integer", "minimum": 0,
                                   "description": "月薪（元）"},
                "expected_salary": {"type": "integer", "minimum": 0,
                                    "description": "月薪（元）"},
                "target_position": {"type": "string"},
                "summary": {"type": "string", "description": "自我描述"},
                "target_roles": {
                    "type": "array",
                    "description": "目标岗位；带 role_id 是更新，不带是新增",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role_id": {"type": "string"},
                            "name": {"type": "string"},
                            "role_family": {"type": "string",
                                            "description": "岗位族代码，默认 product"},
                            "city": {"type": "string"},
                            "level": {"type": "string"},
                            "keywords": {
                                "description": "检索关键词，数组或逗号分隔字符串",
                                "oneOf": [{"type": "array",
                                           "items": {"type": "string"}},
                                          {"type": "string"}],
                            },
                            "is_primary": {"type": "boolean",
                                           "description": "设为主要方向（同时只有一个）"},
                            "is_active": {"type": "boolean"},
                            "notes": {"type": "string"},
                        },
                    },
                },
            },
            "additionalProperties": False,
        },
        "handler": scenario_set,
    },
    {
        "name": "items_search",
        "description": "按关键词/类型/时间/项目检索工作事项，返回每条事项挂的能力与原文引用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "标题关键词"},
                "type": {"type": "string", "description": "事项类型，如 开发/发布/复盘"},
                "from": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
                "to": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
                "project_id": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
        "handler": items_search,
    },
    {
        "name": "item_get",
        "description": "按 id 取一条工作事项的完整记录。",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
        "handler": item_get,
    },
    {
        "name": "projects_list",
        "description": "项目列表：状态、起止跨度、事项数、挂上的能力。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": projects_list,
    },
    {
        "name": "capabilities_get",
        "description": "能力值：每项能力的当前强度（1–5）与市场要求占比。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": capabilities_get,
    },
    {
        "name": "market_position",
        "description": "市场位置：同城同岗薪资分位、档位、能力需求与我的能力值差距。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": market_position,
    },
    {
        "name": "report_get",
        "description": "分析报告全量：位置、差距、优势、时间线、下一步。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": report_get,
    },
    {
        "name": "report_run",
        "description": "按当前档案重算分析报告，默认落一份快照（persist=false 只算不存）；"
                       "返回结论、位置、差距、优势与下一步。派生数据，不改档案事实。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "persist": {"type": "boolean",
                            "description": "是否把结果写进 growth_snapshot，默认 true"},
            },
            "additionalProperties": False,
        },
        "handler": report_run,
    },
    {
        "name": "role_template_get",
        "description": "岗位模板：已生成的模板全文，或可用模板清单。",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                        "additionalProperties": False},
        "handler": role_template_get,
    },
    {
        "name": "role_template_generate",
        "description": "按岗位标签起草岗位模板（身份边界 / 活动 / 能力锚点 / 评分口径）。"
                       "默认用本机语料起草，use_llm=true 才请模型起草（慢，且要模型配置）；"
                       "save=false 只预览不落盘。生成后跑 template_check 看体检结论。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {"type": "string", "description": "岗位标签，如「AI 产品经理」"},
                "codes": {"type": "array", "items": {"type": "string"},
                          "description": "只保留这些能力 code，默认用整个能力词典"},
                "save": {"type": "boolean", "description": "是否落盘，默认 true"},
                "use_llm": {"type": "boolean", "description": "是否请模型起草，默认 false"},
            },
            "required": ["tag"],
            "additionalProperties": False,
        },
        "handler": role_template_generate,
    },
    {
        "name": "template_check",
        "description": "岗位模板三道体检：schema 结构、JD 覆盖（市场是否要求这些能力）、"
                       "本人证据覆盖（有没有证据可校准）。返回 ok 与具体问题。",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "模板名、code 或 tag"}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "handler": template_check,
    },
    {
        "name": "documents_list",
        "description": "已导入的原始资料清单：id、标题、类型、期间、片段数、待审建议数。"
                       "把周报投稿进来后先用它拿 document_id。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0},
            },
            "additionalProperties": False,
        },
        "handler": documents_list,
    },
    {
        "name": "document_extract",
        "description": "对一份已导入的资料跑 AI 提取，产出待确认建议（pending），"
                       "不直接写档案。同一条资料默认不重复提取，要重跑加 force=true。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string", "description": "documents_list 返回的 id"},
                "force": {"type": "boolean",
                          "description": "已提取过也重跑（会再次调用模型）"},
                "max_fragments": {"type": "integer", "minimum": 1, "maximum": 2000,
                                  "description": "只送前 N 个片段，控制成本"},
            },
            "required": ["document_id"],
            "additionalProperties": False,
        },
        "handler": document_extract,
    },
    {
        "name": "diagnose",
        "description": "体检：后端地址、数据库、记录数、快照时间。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": diagnose,
    },
    {
        "name": "llm_test",
        "description": "测模型连通性：真调一次，返回是否可用、模型名、耗时、用量与回复片段；不回密钥。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": llm_test,
    },
    {
        "name": "items_propose",
        "description": "把候选工作事项提交为待确认建议（不直接写档案）。每条候选必须带 "
                       "evidences（fragment_id + quote 原文引用）；同一 idempotency_key "
                       "重复调用只建一条建议。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "description": "候选数组，最多 50 条",
                    "items": {
                        "type": "object",
                        "properties": {
                            "entity": {"type": "string",
                                       "description": "建议实体，默认 work_item"},
                            "payload": {"type": "object",
                                        "description": "实体字段，如 title/occurred_at/content/item_type"},
                            "evidences": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "fragment_id": {"type": "string"},
                                        "quote": {"type": "string"},
                                        "relevance_type": {"type": "string"},
                                        "quote_char_start": {"type": "integer"},
                                    },
                                    "required": ["fragment_id", "quote"],
                                },
                            },
                            "reason": {"type": "string"},
                            "idempotency_key": {"type": "string"},
                        },
                        "required": ["evidences"],
                    },
                },
                "idempotency_key": {"type": "string",
                                    "description": "整批共用的幂等键，单条也可各自给"},
            },
            "required": ["items"],
            "additionalProperties": False,
        },
        "handler": items_propose,
    },
    {
        "name": "document_import",
        "description": "导入一份原始资料（本地文件路径或正文文本），返回 document_id 与片段数；"
                       "判重按 sha256，重复时 status=duplicate。导入后需另跑提取才有建议。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "本地文件路径，与 text 二选一"},
                "text": {"type": "string", "description": "正文，与 path 二选一"},
                "title": {"type": "string"},
                "doc_type": {"type": "string", "description": "如 weekly_report / monthly_report"},
                "period_start": {"type": "string"},
                "period_end": {"type": "string"},
                "external_id": {"type": "string"},
                "external_url": {"type": "string"},
                "format": {"type": "string", "description": "markdown 或 plain"},
                "duplicate_handling": {"type": "string",
                                       "description": "skip / new_version / import_anyway"},
            },
            "additionalProperties": False,
        },
        "handler": document_import,
    },
]

BY_NAME = {tool["name"]: tool for tool in TOOLS}
