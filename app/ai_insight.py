"""能力画像与市场分析的 AI 推理层。

与 app/analysis_ai.py 同一路子：把原始数据（能力证据、真实招聘样本、薪资分布）
交给模型，由模型给出水平判断、市场门槛与差距建议。关键词/正则规则只用于
「把原始数据整理成简报」，不参与任何结论判断。

每次推理落一条 ai_insight 快照（kind + scope + payload + 版本 + 模型），
展示层只读快照：GET 不跑模型，重新生成走管理页的 POST。
"""
import json
import os

from .extract import parse_json_reply
from .ids import now_iso
from .llm import LLMClient, LLMError

PROMPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")
PROMPTS = {
    "capability": "capability_ai.v1.json",
    "market": "market_ai.v1.json",
}
DEFAULT_SCOPE = "all"


class InsightError(Exception):
    def __init__(self, message, code="invalid_input"):
        super().__init__(message)
        self.code = code


def _clip(text, limit=160):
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


def _render(value):
    return json.dumps(value, ensure_ascii=False, indent=1)


def _num(value, lo=0.0, hi=5.0, default=0.0):
    try:
        return round(max(lo, min(hi, float(value))), 1)
    except (TypeError, ValueError):
        return default


def load_prompt(kind):
    name = PROMPTS.get(kind)
    if not name:
        raise InsightError("未知的洞察类型：%s" % kind)
    with open(os.path.join(PROMPT_DIR, name), encoding="utf-8") as fp:
        return json.load(fp)


# ---- 简报：只整理原始数据，不做判断 -------------------------------------

def _profile(store):
    rows = store.list("user_profile", limit=1)
    if not rows:
        return {}
    row = rows[0]
    keys = ("display_name", "current_title", "current_company", "industry", "location_city",
            "years_of_experience", "current_salary", "expected_salary", "target_position", "summary")
    return {key: row.get(key) for key in keys if row.get(key) not in (None, "")}


def _capability_evidence(store, per_cap=3):
    """按能力聚合证据陈述与强度信号；保留原始信号，不给结论。"""
    caps = {row["id"]: {"code": row.get("code"), "name": row.get("name"),
                        "definition": _clip(row.get("definition"), 80)}
            for row in store.list("capability", limit=200)}
    targets = {}
    for entity in ("work_item", "project"):
        for row in store.list(entity, limit=5000):
            targets[row["id"]] = row.get("title") or row.get("name") or ""
    agg = {}
    for row in store.list("capability_evidence", limit=20000):
        if row.get("deleted_at"):
            continue
        cap = caps.get(row.get("capability_id"))
        if not cap:
            continue
        bucket = agg.setdefault(cap["code"], {
            "code": cap["code"], "name": cap["name"], "definition": cap["definition"],
            "signals": [],
        })
        try:
            strength = int(row.get("strength") or 0)
        except (TypeError, ValueError):
            strength = 0
        bucket["signals"].append({
            "strength": strength,
            "at": row.get("occurred_at") or "",
            "target": _clip(targets.get(row.get("target_id"), ""), 40),
            "statement": _clip(row.get("statement"), 100),
        })
    out = []
    for bucket in agg.values():
        bucket["signals"].sort(key=lambda item: -item["strength"])
        bucket["signals"] = bucket["signals"][:per_cap]
        out.append(bucket)
    out.sort(key=lambda item: item["code"])
    return out


def _samples(store, city=None, limit=14):
    """按薪资从高到低挑一批真实岗位样本（跨档），不是按关键词筛能力。"""
    from .market import _as_list as market_list, _mid, relevant
    rows = [row for row in store.list("job_posting", limit=5000)
            if (not city or row.get("city") == city) and relevant(row)]
    rows.sort(key=lambda row: -(_mid(row) or 0))
    return [{
        "title": _clip(row.get("title"), 50),
        "company": _clip(row.get("company"), 24),
        "salary": row.get("salary_text") or (("%s-%s" % (row.get("salary_min"), row.get("salary_max")))
                                             if row.get("salary_min") else ""),
        "city": row.get("city") or "",
        "experience": row.get("experience") or "",
        "degree": row.get("degree") or "",
        "tags": market_list(row.get("tags"))[:8],
        "jd": _clip(row.get("jd_text"), 140),
    } for row in rows[:limit]]


def _salary_reference(store, city=None):
    """薪资分布，全部换算成百分比口径（分位数写成「低于 X% 的样本」）。"""
    from .market import _mid, _percentile, relevant
    mids = sorted([_mid(row) for row in store.list("job_posting", limit=5000)
                   if (not city or row.get("city") == city) and relevant(row) and _mid(row)])
    if not mids:
        return "暂无可用薪资样本"
    profile = _profile(store)
    cur = profile.get("current_salary")
    parts = []
    for label, q in (("低位", 0.25), ("中位", 0.50), ("高位", 0.75)):
        v = _percentile(mids, q)
        parts.append("%s数=%s元（超过 %.0f%% 的样本）" % (label, int(v), q * 100))
    if cur:
        below = len([m for m in mids if m < cur]) * 100.0 / len(mids)
        parts.append("当前薪资=%s元（超过 %.0f%% 的样本）" % (cur, below))
    return "；".join(parts)


def build_brief(store, kind, city=None):
    profile = _profile(store)
    if kind == "capability":
        return {
            "evidence": _capability_evidence(store),
            "samples": _samples(store, city or profile.get("location_city")),
            "profile": profile,
        }
    if kind == "market":
        return {
            "profile": profile,
            "samples": _samples(store, city or profile.get("location_city")),
            "evidence": _capability_evidence(store, per_cap=2),
            "salary": _salary_reference(store, city or profile.get("location_city")),
        }
    raise InsightError("未知的洞察类型：%s" % kind)


# ---- 归一化：只做结构校验与边界收敛，不改判断 ----------------------------

def _normalize_capability(data, caps):
    known = {c["code"]: c["name"] for c in caps}
    out = []
    for item in data.get("capabilities") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if code not in known:
            continue
        out.append({
            "code": code,
            "name": known[code],
            "level": _num(item.get("level")),
            "market_demand": _num(item.get("market_demand")),
            "judgement": _clip(item.get("judgement"), 120),
        })
    if not out:
        # 模型没给可用结构：回退成只有名字、水平为 0 的骨架，界面仍可渲染
        out = [{"code": code, "name": name, "level": 0.0, "market_demand": 0.0,
                "judgement": ""} for code, name in known.items()]
    return {
        "headline": _clip(data.get("headline"), 60),
        "portrait": _clip(data.get("portrait"), 300),
        "capabilities": out,
    }


def _money(value):
    """模型给的薪资：只接受能落成月薪整数的值，其它一律当没给。"""
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return number if 1000 <= number <= 500000 else None


def _normalize_ladder(items):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        lo = _money(item.get("from"))
        hi = _money(item.get("to"))
        if not lo or not hi:
            continue
        if hi < lo:
            lo, hi = hi, lo
        if hi == lo:
            continue
        key = str(item.get("key") or "").strip().lower()
        if key not in ("low", "mid", "high"):
            key = "mid"
        out.append({
            "key": key,
            "name": _clip(item.get("name"), 12) or key,
            "from": lo,
            "to": hi,
            "judgement": _clip(item.get("judgement"), 60),
        })
    order = {"low": 0, "mid": 1, "high": 2}
    out.sort(key=lambda row: order.get(row["key"], 1))
    return out[:3]


def _normalize_directions(items):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = _clip(item.get("name"), 24)
        lo = _money(item.get("salary_from"))
        hi = _money(item.get("salary_to"))
        if not name or not lo or not hi:
            continue
        if hi < lo:
            lo, hi = hi, lo
        out.append({
            "name": name,
            "salary_from": lo,
            "salary_to": hi,
            "judgement": _clip(item.get("judgement"), 60),
        })
    return out[:5]


def _normalize_market(data):
    gaps = []
    seen = set()
    for item in data.get("gaps") or []:
        if not isinstance(item, dict):
            continue
        name = _clip(item.get("name"), 40)
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            priority = max(1, int(item.get("priority") or len(gaps) + 1))
        except (TypeError, ValueError):
            priority = len(gaps) + 1
        gaps.append({
            "code": str(item.get("code") or "").strip(),
            "name": name,
            "priority": priority,
            "analysis": _clip(item.get("analysis"), 160),
            "action": _clip(item.get("action"), 120),
        })
    gaps.sort(key=lambda item: item["priority"])
    try:
        percent = int(round(float(data.get("position_percent"))))
    except (TypeError, ValueError):
        percent = None
    if percent is not None:
        percent = max(0, min(100, percent))
    return {
        "headline": _clip(data.get("headline"), 60),
        "threshold": _clip(data.get("threshold"), 300),
        "position": _clip(data.get("position"), 240),
        "gaps": gaps,
        "salary_judgement": _clip(data.get("salary_judgement"), 200),
        "salary_ladder": _normalize_ladder(data.get("salary_ladder")),
        "directions": _normalize_directions(data.get("directions")),
        "position_percent": percent,
    }


# ---- 快照读写 -----------------------------------------------------------

def latest(store, kind, scope=DEFAULT_SCOPE):
    rows = store.list("ai_insight", where={"kind": kind, "scope": scope}, limit=1)
    if not rows:
        return None
    row = rows[0]
    try:
        payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    payload.setdefault("status", "ready")
    payload.setdefault("prompt_version", row.get("prompt_version"))
    payload.setdefault("model", row.get("model"))
    payload.setdefault("generated_at", row.get("created_at"))
    return payload


def _save(store, kind, scope, payload, prompt):
    """覆盖式写：同 kind+scope 只保留最新一条（旧的软删），然后提交。"""
    for row in store.list("ai_insight", where={"kind": kind, "scope": scope}, limit=100):
        store.soft_delete("ai_insight", row["id"])
    return store.insert("ai_insight", {
        "kind": kind,
        "scope": scope,
        "payload": json.dumps(payload, ensure_ascii=False),
        "prompt_version": int(prompt.get("version") or 0),
        "model": payload.get("model") or "",
        "headline": payload.get("headline") or "",
    })


# ---- 主入口 -------------------------------------------------------------

def generate(store, kind, llm=None, persist=True, city=None, max_tokens=1800,
             temperature=0.2):
    """跑一次模型推理，返回可直接渲染的 payload；persist 时落快照并提交。"""
    prompt = load_prompt(kind)
    brief = build_brief(store, kind, city=city)
    variables = {"%s" % key: _render(value) for key, value in brief.items()}
    user = prompt["user_prompt_template"]
    for key, value in variables.items():
        user = user.replace("{%s}" % key, value)
    messages = [
        {"role": "system", "content": prompt["system_prompt"]},
        {"role": "user", "content": user},
    ]
    client = llm or LLMClient()
    try:
        reply = client.chat(messages, temperature=temperature, max_tokens=max_tokens,
                            json_object=True, feature="insight_%s" % kind)
        try:
            parsed = parse_json_reply(reply.text)
        except LLMError:
            retry = messages + [
                {"role": "assistant", "content": reply.text[:1200]},
                {"role": "user", "content": "上面这版被截断了。请重新输出完整 JSON："
                                            "按结构写全字段，每条判断一句话，删掉可有可无的解释。"},
            ]
            reply = client.chat(retry, temperature=temperature, max_tokens=max_tokens,
                                json_object=True, feature="insight_%s_retry" % kind)
            parsed = parse_json_reply(reply.text)
    except LLMError as exc:
        raise InsightError("模型推理失败：%s" % exc, code=exc.code)

    if kind == "capability":
        payload = _normalize_capability(parsed, brief["evidence"])
    else:
        payload = _normalize_market(parsed)
    payload.update({
        "status": "ready",
        "generated_at": now_iso(),
        "model": client.config.model,
        "prompt_version": int(prompt.get("version") or 0),
        "kind": kind,
    })
    if persist:
        scope = DEFAULT_SCOPE
        insight_id = _save(store, kind, scope, payload, prompt)
        store.commit()
        payload["insight_id"] = insight_id
    return payload
