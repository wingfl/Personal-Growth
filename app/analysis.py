"""分析层：把「场景 + 证据 + 市场」合成一组能直接看的结论。

分析不是把指标再算一遍，而是回答五个问题：

1. 我现在在哪 —— 薪资位置、匹配度、离下一档差多少；
2. 差在哪 —— 高薪岗位真正看重、我证据最薄的能力；
3. 凭什么 —— 我已经长出来的能力，各自到什么强度；
4. 怎么变的 —— 任职分段 + 月度证据，看到积累的节奏；
5. 下一步 —— 三条带引用的建议，而不是泛泛的「继续努力」。

所有数字都能回溯：证据来自 `capability_evidence.statement`，
市场数字来自 `job_posting`，薪资分位来自 `salary_benchmark` 或爬虫样本。

只读 + 可选落快照，不写档案事实。
"""

import json
from datetime import date, datetime

from . import market
from .ids import now_iso

BAND_ORDER = ("low", "mid", "high")
STRENGTH_LABELS = ["参与", "独立完成常规", "独立负责复杂", "定标准/带人", "定义方向"]


def _months_between(start, end=None):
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


def _profile(store):
    rows = store.list("user_profile", limit=1)
    if not rows:
        return {}
    row = rows[0]
    return {
        "name": row.get("display_name") or "我",
        "title": row.get("current_title"),
        "city": row.get("location_city"),
        "industry": row.get("industry"),
        "years": row.get("years_of_experience"),
        "current_salary": row.get("current_salary"),
        "expected_salary": row.get("expected_salary"),
        "target_position": row.get("target_position"),
    }


def _primary_role(store):
    rows = store.list("target_role", limit=50)
    active = [row for row in rows if row.get("is_active")]
    active.sort(key=lambda row: (not row.get("is_primary"), row.get("name") or ""))
    if not active:
        return None
    row = active[0]
    keywords = row.get("keywords")
    if isinstance(keywords, str):
        try:
            keywords = json.loads(keywords)
        except json.JSONDecodeError:
            keywords = []
    return {
        "id": row["id"], "name": row.get("name"),
        "family": row.get("role_family"), "city": row.get("city"),
        "level": row.get("level"), "keywords": keywords or [],
        "is_primary": bool(row.get("is_primary")),
    }


def _evidence(store):
    """按能力聚合证据：条数、真凭实据、平均强度、最近一次、最近一条原文。"""
    caps = {}
    for row in store.list("capability", limit=200):
        caps[row["id"]] = {"code": row.get("code"), "name": row.get("name")}

    agg = {}
    for row in store.list("capability_evidence", limit=5000):
        meta = caps.get(row.get("capability_id"))
        if not meta:
            continue
        key = meta["code"]
        bucket = agg.setdefault(key, {
            "code": key, "name": meta["name"], "count": 0, "fact_count": 0,
            "strengths": [], "last_at": None, "statement": None, "months": {},
        })
        bucket["count"] += 1
        if row.get("is_fact"):
            bucket["fact_count"] += 1
        try:
            bucket["strengths"].append(int(row.get("strength") or 0))
        except (TypeError, ValueError):
            pass
        at = row.get("occurred_at")
        if at and (bucket["last_at"] is None or at > bucket["last_at"]):
            bucket["last_at"] = at
            bucket["statement"] = row.get("statement")
        if at:
            bucket["months"][at[:7]] = bucket["months"].get(at[:7], 0) + 1
    for bucket in agg.values():
        values = bucket.pop("strengths")
        bucket["avg_strength"] = round(sum(values) / len(values), 1) if values else None
    return agg


def _tenure(store):
    rows = store.list("work_history", limit=100)
    items = []
    for row in rows:
        items.append({
            "company": row.get("company"), "title": row.get("title"),
            "start": row.get("start_date"), "end": row.get("end_date"),
            "is_current": bool(row.get("is_current")),
            "salary": row.get("salary"),
            "months": _months_between(row.get("start_date"), row.get("end_date")),
        })
    # 当前任职在最前，其余按开始时间倒序（越近越靠上）
    items.sort(key=lambda item: item["start"] or "", reverse=True)
    items.sort(key=lambda item: 0 if item["is_current"] else 1)
    return items


def _monthly(store):
    counter = {}
    for row in store.list("capability_evidence", limit=5000):
        at = row.get("occurred_at")
        if at:
            counter[at[:7]] = counter.get(at[:7], 0) + 1
    return [{"month": key, "count": counter[key]} for key in sorted(counter)]


def _role_scope(store, role=None):
    """当前岗位模板的分析口径：只算模板声明的市场维度。

    模板里 `analysis.market_dimensions` 是本岗位真正跟市场比的那几项；
    没进这个列表的能力（如复盘迁移）不参与匹配度，避免用「JD 不写它」
    去扣分。没有模板时返回 None，行为与 v1 一致。
    """
    from . import role_template as role_template_module
    from .roles import role_of

    name = (role or {}).get("name") if isinstance(role, dict) else None
    if not name:
        try:
            name = role_of(store)
        except Exception:
            name = None
    if not name:
        name = (_primary_role(store) or {}).get("name")
    if not name:
        return None
    template = role_template_module.match(name)
    if not template:
        return None
    analysis = template.get("analysis") or {}
    dimensions = [code for code in (analysis.get("market_dimensions") or []) if code]
    weights = analysis.get("weights") or {}
    if not dimensions:
        return None
    return {
        "tag": template.get("tag"),
        "code": template.get("code") or template.get("tag"),
        "version": template.get("version"),
        "dimensions": dimensions,
        "weights": weights,
    }


def _match(store, profile, role, scope=None):
    """匹配度：高薪岗位要求里，我已经有证据的那部分的加权覆盖率。

    只回答「够不够得着」，不预测能不能拿到 offer。有岗位模板时只算模板
    声明的维度，并把零证据的维度排除在分母外（uncalibrated 不参与扣分）。
    """
    analysis = market.analyze(store, city=profile.get("city"),
                              salary=profile.get("current_salary"))
    fit = analysis.get("fit") or []
    detail = {"dimensions": None, "excluded": [], "covered": 0.0, "total": 0.0}
    if scope:
        allowed = set(scope["dimensions"])
        fit = [item for item in fit if item["code"] in allowed]
        detail["dimensions"] = scope["dimensions"]
        detail["template"] = scope.get("tag")
    uncalibrated = [item["code"] for item in fit if not item.get("evidence")]
    kept = [item for item in fit if item.get("evidence")]
    detail["excluded"] = uncalibrated
    if not kept:
        detail["total"] = sum(item["high_share"] for item in fit)
        return analysis, None, detail
    weights = (scope or {}).get("weights") or {}
    total = sum(item["high_share"] * (weights.get(item["code"]) or 1.0) for item in kept)
    if not total:
        detail["total"] = 0.0
        return analysis, None, detail
    covered = sum(item["high_share"] * (weights.get(item["code"]) or 1.0)
                  * min(item["evidence"], 20) / 20.0 for item in kept)
    detail["covered"] = covered
    detail["total"] = total
    return analysis, round(covered * 100.0 / total), detail


def _actions(analysis, evidence, profile, monthly, scope=None):
    """三条建议，每条都带依据；没有依据就不给建议。"""
    steps = []
    gaps = [item for item in (analysis.get("gaps") or []) if item.get("high_share")]
    if scope:
        allowed = set(scope.get("dimensions") or [])
        gaps = [item for item in gaps if item["code"] in allowed]
    if gaps:
        top = gaps[0]
        steps.append({
            "title": "把「%s」补成一段能讲的经历" % top["name"],
            "why": "高薪岗位里 %.1f%% 要求它，你现在的能力值是 %.1f/5"
                   % (top["high_share"], (evidence.get(top["code"]) or {}).get("avg_strength") or 0),
            "action": "下一个周期主动接一件要用到它的完整事项，做完把结果写进周报",
            "ref": {"kind": "capability", "code": top["code"]},
        })

    salary = profile.get("current_salary")
    if salary and analysis.get("p50") and analysis.get("p75"):
        if salary < analysis["p50"]:
            steps.append({
                "title": "先解决位置：你在市场后半段",
                "why": "当前 ¥%s，市场中位 ¥%s，差 ¥%s"
                       % (f"{salary:,}", f"{analysis['p50']:,}",
                          f"{analysis['p50'] - salary:,}"),
                "action": "把这一年的交付整理成一页战绩，下次评审按市场中位谈",
                "ref": {"kind": "market", "salary": analysis["p50"]},
            })
        elif salary < analysis["p75"]:
            steps.append({
                "title": "下一档的门槛是 ¥%s" % f"{analysis['p75']:,}",
                "why": "你在市场中位与高位之间；高位以上岗位的样本只有 %s 条，要求更集中"
                       % (analysis.get("high_postings") or 0),
                "action": "对照「差在哪」里的头两项补证据，再谈调薪或看机会",
                "ref": {"kind": "market", "salary": analysis["p75"]},
            })

    low_strength = [item for item in evidence.values()
                    if item.get("avg_strength") and item["avg_strength"] < 2.5 and item["count"] >= 5]
    if low_strength:
        example = sorted(low_strength, key=lambda item: -item["count"])[0]
        steps.append({
            "title": "强度停在「独立完成」这一档",
            "why": "%s 现在是 %.1f/5，说明大多是按流程完成，还没有形成自己的方法"
                   % (example["name"], example["avg_strength"]),
            "action": "挑其中一条，补上「我定的标准 / 我改的流程 / 结果被谁采用」，强度会自然上去",
            "ref": {"kind": "capability", "code": example["code"]},
        })

    return steps[:3]


def run(store, persist=False):
    """跑一次分析。persist=True 时把结果写进 growth_snapshot 供以后对比。"""
    profile = _profile(store)
    role = _primary_role(store)
    evidence = _evidence(store)
    tenure = _tenure(store)
    monthly = _monthly(store)
    scope = _role_scope(store, role)
    analysis, match, match_detail = _match(store, profile, role, scope)

    strengths = sorted(
        [item for item in evidence.values() if item["count"]],
        key=lambda item: (-(item["avg_strength"] or 0), -item["count"]),
    )[:5]

    gaps = []
    ordered = sorted(analysis.get("gaps") or [],
                     key=lambda item: (-item["high_share"], item["evidence"]))
    for item in ordered[:5]:
        gaps.append({
            "code": item["code"], "name": item["name"],
            "high_share": item["high_share"], "high_count": item["high_count"],
            "evidence": item["evidence"], "score": item.get("score"),
            "avg_strength": (evidence.get(item["code"]) or {}).get("avg_strength"),
            "examples": item.get("examples") or [],
        })

    milestones = []
    for segment in tenure:
        milestones.append({
            "at": segment["start"], "title": "%s · %s" % (segment["company"], segment["title"]),
            "note": "至今" if segment["is_current"] else (segment["end"] or ""),
            "kind": "tenure",
        })
    for project in store.list("project", limit=200):
        span = project.get("start_date")
        if span:
            milestones.append({"at": span, "title": project.get("name") or "",
                               "note": project.get("status") or "", "kind": "project"})
    milestones.sort(key=lambda item: item["at"] or "")

    strongest_month = max(monthly, key=lambda item: item["count"]) if monthly else None

    position = {
        "salary": profile.get("current_salary"),
        "expected_salary": profile.get("expected_salary"),
        "p25": analysis.get("p25"), "p50": analysis.get("p50"), "p75": analysis.get("p75"),
        "percentile": analysis.get("percentile"),
        "band_name": analysis.get("band_name"),
        "next_band_at": analysis.get("next_band_at"),
        "to_next_band": analysis.get("to_next_band"),
        "samples": analysis.get("samples"),
        "high_postings": analysis.get("high_postings"),
        "match": match,
        "match_detail": match_detail,
        "verdict": _verdict(profile, analysis, match),
    }

    payload = {
        "generated_at": now_iso(),
        "scope": {"profile": profile, "role": role, "template": scope},
        "position": position,
        "gaps": gaps,
        "strengths": strengths,
        "timeline": {
            "tenure": tenure,
            "months": monthly,
            "milestones": milestones[-24:],
            "strongest_month": strongest_month,
        },
        "next_steps": _actions(analysis, evidence, profile, monthly, scope),
        "coverage": {
            "evidence": sum(item["count"] for item in evidence.values()),
            "capabilities": len([item for item in evidence.values() if item["count"]]),
            "months": len(monthly),
            "postings": analysis.get("samples") or 0,
            "note": "证据只统计已确认的档案事实；市场数字来自已采集的公开招聘样本",
        },
    }

    if persist:
        payload["snapshot_id"] = _store_snapshot(store, payload)
    return payload


def _verdict(profile, analysis, match):
    salary = profile.get("current_salary")
    p50, p75 = analysis.get("p50"), analysis.get("p75")
    if not salary or not p50:
        return "补齐当前薪资与城市，才能算出你在市场里的位置"
    if salary < p50:
        return "当前薪资低于市场中位数，先解决位置，再谈能力"
    if salary < p75:
        return "已经在市场中位数以上，下一档的关键是证据强度而不是数量"
    return "薪资已在市场前四分之一，重点转向「可讲的故事」与外部验证"


def _store_snapshot(store, payload):
    months = payload["timeline"]["months"]
    period_start = months[0]["month"] + "-01" if months else date.today().replace(day=1).isoformat()
    period_end = months[-1]["month"] + "-01" if months else date.today().isoformat()
    summary = payload["position"]["verdict"]
    snapshot = {
        "scope_type": "global",
        "period_start": period_start,
        "period_end": period_end,
        "snapshot_at": payload["generated_at"],
        "metrics": payload,
        "data_coverage": payload["coverage"],
        "metric_definitions": {
            "match": "高薪岗位要求的加权覆盖率（证据封顶 20 条；有岗位模板时只算模板声明的市场维度，"
                     "零证据的维度不计入分母）",
            "percentile": "当前薪资在样本中的分位（按岗位薪资区间中位数的下界）",
        },
        "summary_text": summary,
        "origin": "system",
    }
    return store.insert("growth_snapshot", snapshot)
