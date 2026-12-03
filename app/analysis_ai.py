"""AI 分析师模式（内置两阶段工作流）。

阶段 1：根据目标岗位标签，让模型推理出「这个岗位该怎么看一个人」的分析模板
        （app/analysis_template.py：看重哪些维度、权重、看什么、五块提问重点）。
阶段 2：把模板 + 从数据层汇总的档案简报交给模型，按固定结构输出分析，
        其中 scores 是可直接可视化的数值（my_score / market_demand）。

判断、数字与非确定结论都交给模型：scores 的 my_score / market_demand 是模型
判断，不带依据、不显示过程统计。每次分析落 analysis_run 留版本、模板与检索原文，
使非确定结论可回溯；growth_snapshot 通过 run_id 指向那一次运行。
"""
import json
import os

from .extract import parse_json_reply
from .ids import now_iso
from .llm import LLMError

PROMPT_NAME = "analysis.v1.json"
PROMPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")


class AnalysisError(Exception):
    def __init__(self, message, code="invalid_input"):
        super().__init__(message)
        self.code = code


def _clip(text, limit=200):
    text = str(text or "").replace("\n", " ").strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    return []


def load_prompt():
    path = os.path.join(PROMPT_DIR, PROMPT_NAME)
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def _profile(store):
    rows = store.list("user_profile", limit=1)
    if not rows:
        return {}
    row = rows[0]
    keys = ("display_name", "current_title", "current_company", "industry", "location_city",
            "years_of_experience", "work_start_date", "current_salary", "expected_salary",
            "target_position", "summary")
    return {key: row.get(key) for key in keys if row.get(key) not in (None, "")}


def _roles(store):
    return [
        {key: row.get(key) for key in ("name", "role_family", "level", "city", "keywords")
         if row.get(key) not in (None, "")}
        for row in store.list("target_role", limit=20) if row.get("is_active")
    ]


def _tenure(store):
    rows = store.list("work_history", limit=50)
    rows.sort(key=lambda row: (row.get("start_date") or "", bool(row.get("is_current"))))
    return [
        {key: _clip(row.get(key), 80) if key in ("summary", "achievements") else row.get(key)
         for key in ("company", "title", "start_date", "end_date", "is_current",
                     "salary", "summary", "achievements")
         if row.get(key) not in (None, "")}
        for row in rows
    ]


def _projects(store):
    rows = [row for row in store.list("project", limit=200) if not row.get("deleted_at")]
    rows.sort(key=lambda row: (bool(row.get("is_representative")), row.get("start_date") or ""),
              reverse=True)
    return [
        {key: _clip(row.get(key), 100) for key in
         ("name", "my_role", "start_date", "status", "intro", "outcome_summary")
         if row.get(key) not in (None, "")}
        for row in rows[:8]
    ]


def _evidence(store, per_cap=2):
    """按能力聚合：总体画像 + 每条能力挑最强的若干条原文。"""
    caps = {}
    for row in store.list("capability", limit=200):
        caps[row["id"]] = {"code": row.get("code"), "name": row.get("name"),
                           "definition": _clip(row.get("definition"), 80)}

    targets = {}
    for entity in ("work_item", "project"):
        for row in store.list(entity, limit=5000):
            targets[row["id"]] = row.get("title") or row.get("name") or ""

    agg = {}
    months = {}
    for row in store.list("capability_evidence", limit=20000):
        if row.get("deleted_at"):
            continue
        cap = caps.get(row.get("capability_id"))
        if not cap:
            continue
        at = row.get("occurred_at") or ""
        if at:
            months[at[:7]] = months.get(at[:7], 0) + 1
        bucket = agg.setdefault(cap["code"], {
            "name": cap["name"], "definition": cap["definition"],
            "count": 0, "fact_count": 0, "strengths": [], "samples": [],
        })
        bucket["count"] += 1
        if row.get("is_fact"):
            bucket["fact_count"] += 1
        try:
            strength = int(row.get("strength") or 0)
        except (TypeError, ValueError):
            strength = 0
        bucket["strengths"].append(strength)
        target = targets.get(row.get("target_id"), "")
        bucket["samples"].append({
            "strength": strength, "at": at, "type": row.get("evidence_type"),
            "target": _clip(target, 40), "statement": _clip(row.get("statement"), 100),
            "is_fact": bool(row.get("is_fact")),
        })

    out = []
    for code, bucket in agg.items():
        strengths = bucket["strengths"]
        bucket["samples"].sort(key=lambda item: (-item["strength"], -_month_rank(item["at"])))
        out.append({
            "code": code, "name": bucket["name"], "definition": bucket["definition"],
            "count": bucket["count"], "fact_count": bucket["fact_count"],
            "avg_strength": round(sum(strengths) / len(strengths), 1) if strengths else None,
            "max_strength": max(strengths) if strengths else None,
            "samples": bucket["samples"][:per_cap],
        })
    out.sort(key=lambda item: (-item["count"], item["code"]))
    timeline = [{"month": key, "count": months[key]} for key in sorted(months)]
    return out, timeline


def _month_rank(at):
    try:
        return int(str(at)[:4]) * 12 + int(str(at)[5:7])
    except (ValueError, TypeError, IndexError):
        return 0


def _market(store, profile):
    from . import market
    analysis = market.analyze(store, city=profile.get("location_city"),
                              salary=profile.get("current_salary"))
    payload = {
        "samples": analysis.get("samples"),
        "p25": analysis.get("p25"), "p50": analysis.get("p50"), "p75": analysis.get("p75"),
        "percentile": analysis.get("percentile"), "band_name": analysis.get("band_name"),
        "fit": analysis.get("fit"), "gaps": analysis.get("gaps"),
        "bands": analysis.get("bands"),
    }
    rows = [row for row in store.list("job_posting", limit=5000) if market.relevant(row)]
    mids = []
    for row in rows:
        lo, hi = row.get("salary_min"), row.get("salary_max")
        if lo and hi:
            mids.append(((lo + hi) / 2.0, row))
    mids.sort(key=lambda item: -item[0])
    payload["数据说明"] = (
        "以上数字与 JD 样本都是本地 SQLite 里已采集的招聘信息，不是实时联网检索；"
        "market_demand 请按这些 JD 写明的技能要求估计，并在文字里说清依据是哪些 JD。")
    payload["high_salary_examples"] = [
        {"title": _clip(row.get("title"), 40), "company": _clip(row.get("company"), 24),
         "salary": row.get("salary_text"), "tags": _as_list(row.get("tags"))[:8],
         "jd": _clip(row.get("jd_text"), 80)}
        for _, row in mids[:5]
    ]
    return payload


def build_brief(store, per_cap=2):
    """把档案汇总成一份模型能通读的简报。不做任何结论判断。"""
    profile = _profile(store)
    evidence, months = _evidence(store, per_cap=per_cap)
    return {
        "场景": {
            "个人档案": profile,
            "目标岗位": _roles(store),
            "工作履历": _tenure(store),
        },
        "能力证据": evidence,
        "证据月度节奏": months,
        "代表项目": _projects(store),
        "招聘市场": _market(store, profile),
    }


def _render(value):
    return json.dumps(value, ensure_ascii=False, indent=1)


def _primary_tag(store, brief):
    roles = brief["场景"]["目标岗位"]
    tag = roles[0].get("name") if roles else (brief["场景"]["个人档案"] or {}).get("target_position")
    tag = str(tag or "").strip()
    # 去掉「（杭州）」这类地域后缀，拿纯岗位标签去推理模板
    for sep in ("（", "(", " - ", "·"):
        if sep in tag:
            tag = tag.split(sep)[0].strip()
            break
    return tag


def _num(value, lo=0.0, hi=100.0, default=None):
    try:
        number = float(value)
        return max(lo, min(hi, number))
    except (TypeError, ValueError):
        return default


def _text(value, limit=400):
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _normalize(data, template=None):
    """模型输出规整成定位+成长叙事；scores 保留给前端画图。

    模型自报的 my_score / market_demand 原样保留（0–5，兼容 0–100），只做刻度归一；
    不标依据、不写证据条数与样本量，判断和取舍完全由模型负责。
    """
    if not isinstance(data, dict):
        raise AnalysisError("模型回复不是对象")

    def section(key, limit=400):
        return _text(data.get(key), limit)

    def demand5(value):
        raw = _num(value, 0, 100, None)
        if raw is None:
            return None
        return raw / 20.0 if raw > 5 else raw

    scores = []
    for item in data.get("scores") or []:
        if not isinstance(item, dict) or not item.get("code"):
            continue
        mine = _num(item.get("my_score"), 0, 5)
        demand = demand5(item.get("market_demand"))
        if mine is None or demand is None:
            continue
        scores.append({
            "code": str(item["code"]), "name": _text(item.get("name"), 40) or str(item["code"]),
            "my_score": mine, "market_demand": demand,
        })
    # 模板点名但模型漏掉的维度补零，保证图能画满；排序按市场需求降序
    if template:
        known = {item["code"] for item in scores}
        for code in template.get("dimensions", []):
            if code not in known:
                scores.append({"code": code, "name": code,
                               "my_score": 0.0, "market_demand": 0.0})
    scores.sort(key=lambda item: -item["market_demand"])

    positioning = data.get("positioning")
    positioning = {
        "fit": _text(positioning.get("fit"), 400) if isinstance(positioning, dict) else "",
        "risk": _text(positioning.get("risk"), 200) if isinstance(positioning, dict) else "",
    }

    growth = []
    for item in data.get("growth") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        growth.append({
            "name": _text(item.get("name"), 40),
            "from": _text(item.get("from"), 100),
            "to": _text(item.get("to"), 100),
            "turning_point": _text(item.get("turning_point"), 200),
            "meaning": _text(item.get("meaning"), 200),
        })

    def items(key, with_action=False):
        out = []
        for item in data.get(key) or []:
            if not isinstance(item, dict):
                continue
            row = {
                "code": _text(item.get("code"), 20),
                "name": _text(item.get("name"), 40),
                "analysis": _text(item.get("analysis"), 300),
            }
            if with_action:
                row["priority"] = int(_num(item.get("priority"), 1, 99, 99))
                row["action"] = _text(item.get("action"), 200)
            out.append(row)
        return out

    strengths = items("strengths")
    gaps = items("gaps", with_action=True)
    gaps.sort(key=lambda item: item["priority"])
    # 同一维度不能既算优势又算差距，以差距为准（用户看到重复会当成 bug）
    gap_codes = {item["code"] for item in gaps if item["code"]}
    strengths = [item for item in strengths if item.get("code") not in gap_codes]

    steps = []
    for index, item in enumerate(data.get("next_steps") or [], 1):
        if isinstance(item, dict) and item.get("title"):
            steps.append({
                "title": _text(item["title"], 100),
                "action": _text(item.get("action"), 300),
                "priority": int(_num(item.get("priority"), 1, 99, index)),
            })
    steps.sort(key=lambda item: item["priority"])

    payload = {
        "mode": "ai",
        "headline": section("headline", 100),
        "positioning": positioning,
        "scores": scores,
        "growth": growth,
        "gaps": gaps,
        "strengths": strengths,
        "next_steps": steps,
        "insights": section("insights", 300),
    }
    if template:
        payload["template"] = {
            "tag": template.get("tag"), "dimensions": template.get("dimensions"),
            "weights": template.get("weights"), "lens": template.get("lens"),
            "source": template.get("source"),
        }
    return payload


def _store_run(store, payload, brief, tag, template, prompt, web_rows):
    """固化本次分析的运行记录（版本/模板/检索原文），返回 run_id。"""
    return store.insert("analysis_run", {
        "target_tag": str(tag or ""),
        "prompt_version": int(prompt.get("version") or 0),
        "template_version": int(template.get("version") or 1),
        "template_source": template.get("source") if template.get("source") in (
            "model", "fallback", "fixed") else "model",
        "template_snapshot": template,
        "web_results": [
            {"title": row.get("title"), "summary": row.get("summary")}
            for row in (web_rows or [])
        ],
        "model": payload.get("model") or "",
        "headline": payload.get("headline") or "",
    })


def _store_snapshot(store, payload, brief, run_id=None):
    from datetime import date

    months = brief.get("证据月度节奏") or []
    period_start = months[0]["month"] + "-01" if months else date.today().replace(day=1).isoformat()
    period_end = months[-1]["month"] + "-01" if months else date.today().isoformat()
    snapshot = {
        "scope_type": "global",
        "period_start": period_start,
        "period_end": period_end,
        "snapshot_at": payload.get("generated_at") or now_iso(),
        "metrics": payload,
        "data_coverage": {},
        "metric_definitions": {
            "mode": "ai：两阶段（岗位推理模板 + 档案分析），结果非确定、不可复现",
        },
        "summary_text": payload.get("headline") or "",
        "origin": "system",
    }
    if run_id:
        snapshot["run_id"] = run_id
    return store.insert("growth_snapshot", snapshot)


CAP_NAMES = {"PU1": "用户研究", "PU2": "产品设计", "PU3": "数据分析", "DQ1": "项目推进",
             "DQ2": "质量与验收", "DQ3": "风险处理", "CO1": "跨团队协作", "CO2": "沟通表达",
             "CG1": "行业知识", "CG2": "复盘沉淀"}


def _focus(template, top=2):
    """模板权重最高的几个维度名：问「这个岗位在这个维度上卡什么」。"""
    weights = (template or {}).get("weights") or {}
    codes = sorted(weights, key=lambda code: -float(weights.get(code) or 0))[:top]
    return [CAP_NAMES[code] for code in codes if code in CAP_NAMES]


def _queries(tag, template):
    """检索词：先问岗位要什么，再问关键维度卡什么。别撒网。"""
    from . import websearch

    tag = str(tag or "").strip()
    if not tag:
        return []
    return websearch.capability_queries(tag, _focus(template), limit=5)


def _web(brief, tag, template, timeout=8, existing=None, backend=None):
    """检索并放进简报；失败静默返回空（本地优先，网络只是增强）。

    existing 是上一轮已经拿到的结果：补搜时接着累加，不重复计。
    """
    if os.environ.get("GROWTH_ANALYSIS_WEBSEARCH", "1").strip() in ("0", "false", "off"):
        return list(existing or [])
    try:
        from . import websearch
    except ImportError:
        return list(existing or [])
    try:
        rows = websearch.search_many(_queries(tag, template), limit_each=2,
                                     timeout=timeout, backend=backend)
    except Exception:  # noqa: BLE001 - 网络问题不该拖垮分析
        return list(existing or [])
    merged, seen = [], set()
    for row in list(existing or []) + rows:
        key = str(row.get("title") or "")[:40]
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(row)
    rows = merged
    brief["联网参考"] = [
        {"标题": row.get("title"), "摘要": row.get("summary")} for row in rows[:10]
    ]
    brief.setdefault("招聘市场", {})["数据说明"] = (
        "本地 JD 样本 %s 条 + 本次联网检索 %d 条（公开网页摘要，可能过时）。"
        % ((brief.get("招聘市场") or {}).get("samples") or 0, len(rows)))
    return rows


def run(store, llm=None, persist=False, max_tokens=4096, temperature=0.3, per_cap=2,
        web=True, timeout=8, backend=None, fixed=None):
    """跑一次 AI 分析（两阶段工作流）。llm 可注入以便离线测试；persist 落快照。

    backend 来自管理页选的检索后端；fixed 是管理页设的岗位固定分析框架。
    """
    from .llm import LLMClient
    from . import analysis_template

    client = llm or LLMClient()
    prompt = load_prompt()

    # 阶段 0：联网检索（可选）。先搜再推模板，模板才知道市场侧重点。
    brief = build_brief(store, per_cap=per_cap)
    tag = _primary_tag(store, brief)
    rows = _web(brief, tag, {}, timeout=timeout, backend=backend) if web else []

    # 阶段 1：岗位标签 + 市场摘要 → 模型推理分析模板（或管理页固定框架）
    template = analysis_template.generate(store, tag, llm=client, web=rows, fixed=fixed)

    # 阶段 1.5：按模板权重补搜关键维度（模板没出来就不补）
    if web and template.get("weights"):
        extra = _web(brief, tag, template, timeout=timeout, existing=rows, backend=backend)
        if extra:
            brief["联网参考"] = [
                {"标题": row.get("title"), "摘要": row.get("summary")} for row in extra[:10]
            ]

    # 阶段 2：模板 + 档案简报 → 模型输出可可视化的分析结构
    messages = [
        {"role": "system", "content": prompt["system_prompt"]},
        {"role": "user", "content": prompt["user_prompt_template"]
            .replace("{template}", _render(template))
            .replace("{brief}", _render(brief))},
    ]
    reply = client.chat(messages, temperature=temperature, max_tokens=max_tokens,
                        json_object=True, feature="analysis")
    try:
        parsed = parse_json_reply(reply.text)
    except LLMError:
        # 输出被截断是最常见的失败：用同样的输入再要一次，明确要求更短
        retry = messages + [
            {"role": "assistant", "content": reply.text[:2000]},
            {"role": "user", "content": "上面这版被截断了。请重新输出完整 JSON："
                                        "按结构写全字段，每条分析一句话，删掉可有可无的解释。"},
        ]
        try:
            reply = client.chat(retry, temperature=temperature, max_tokens=max_tokens,
                                json_object=True, feature="analysis_retry")
            parsed = parse_json_reply(reply.text)
        except LLMError:
            # 重试仍失败：给空结构让上层仍能渲染，不把错误抛到界面
            parsed = {}
    payload = _normalize(parsed, template=template)
    payload["generated_at"] = now_iso()
    payload["model"] = client.config.model
    payload["prompt_version"] = int(prompt.get("version") or 0)
    payload["template_version"] = int(template.get("version") or 1)
    payload["template_source"] = template.get("source") or "model"
    if persist:
        payload["run_id"] = _store_run(store, payload, brief, tag, template, prompt, rows)
        payload["snapshot_id"] = _store_snapshot(store, payload, brief, payload["run_id"])
    return payload
