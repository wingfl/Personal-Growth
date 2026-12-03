"""阶段 1：让模型根据岗位标签推理出分析模板。

工作流的第一步：用户标签 → 模型推理 → 「这个岗位该怎么看一个人」的模板。
模板不是能力清单复述，而是分析视角：看重哪些维度、每个维度看什么、五块各问什么。
模型失败时回退到 roles/ 下已生成的能力模板，保证工作流不断。
"""
import json
import os

from .extract import parse_json_reply

PROMPT_NAME = "analysis_template.v1.json"
PROMPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")
ROLE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roles")


class TemplateError(Exception):
    def __init__(self, message, code="invalid_input"):
        super().__init__(message)
        self.code = code


def load_prompt():
    path = os.path.join(PROMPT_DIR, PROMPT_NAME)
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def _clip(text, limit=80):
    text = str(text or "").replace("\n", " ").strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def capability_lines(store):
    rows = store.list("capability", limit=200)
    rows.sort(key=lambda row: row.get("code") or "")
    return [
        "%s | %s | %s" % (row.get("code"), _clip(row.get("name"), 20),
                           _clip(row.get("definition"), 50))
        for row in rows
        if row.get("code") and row.get("name")
    ]


def corpus_lines(store, limit=12):
    from . import market
    rows = [row for row in store.list("job_posting", limit=5000) if market.relevant(row)]
    return [
        "%s | %s | %s" % (_clip(row.get("title"), 30), _clip(row.get("keyword"), 12),
                           _clip(row.get("jd_text"), 80))
        for row in rows[:limit]
    ]


def fallback(tag, store):
    """模型不可用时的退化模板：直接沿用角色模板的 analysis 段。"""
    from . import role_template
    # 用 role_template 自己的目录（测试会 patch 它），拿不到再用本模块的默认值
    template = role_template.match(tag, directory=getattr(role_template, "ROLE_DIR", ROLE_DIR)) or {}
    analysis = template.get("analysis") or {}
    dims = analysis.get("market_dimensions") or []
    weights = analysis.get("weights") or {}
    if not dims:
        # 角色模板也没有：用能力清单前 6 个兜底，权重等分
        dims = [line.split(" | ")[0] for line in capability_lines(store)[:6]]
        weights = {code: round(1.0 / len(dims), 3) for code in dims} if dims else {}
    return {
        "tag": tag, "dimensions": dims, "weights": weights,
        "watch": {}, "lens": "",
        "questions": {key: "" for key in ("where", "gaps", "strengths", "trajectory", "next_steps")},
        "source": "fallback",
    }


def _normalize(data, tag, store):
    if not isinstance(data, dict):
        raise TemplateError("模型回复不是对象")
    codes = {line.split(" | ")[0] for line in capability_lines(store)}

    # dimensions 两种形态都要认：["PU3", ...] 或 [{code, name, weight, look_for}, ...]
    # 模型常按后者输出，并顺带把权重与「看什么」塞进对象里，不能因此判成无效维度。
    raw_dims = data.get("dimensions") or []
    dims, dim_weight, dim_watch = [], {}, {}
    if isinstance(raw_dims, list):
        for item in raw_dims:
            if isinstance(item, dict):
                code = str(item.get("code") or "").strip()
                if code not in codes:
                    continue
                dims.append(code)
                try:
                    dim_weight[code] = max(0.0, float(item["weight"]))
                except (TypeError, ValueError, KeyError):
                    pass
                if item.get("look_for"):
                    dim_watch[code] = str(item["look_for"])
            else:
                code = str(item).strip()
                if code in codes:
                    dims.append(code)
    dims = list(dict.fromkeys(dims))[:6]
    if not dims:
        raise TemplateError("模型没选出有效维度")

    # 权重优先取 dimensions 对象里的 weight，再退回顶层 weights
    raw_weights = data.get("weights") if isinstance(data.get("weights"), dict) else {}
    weights = {}
    for code in dims:
        try:
            weights[code] = max(0.0, float(dim_weight.get(code, raw_weights.get(code, 0))))
        except (TypeError, ValueError):
            weights[code] = 0.0
    total = sum(weights.values())
    if total > 0:
        weights = {code: round(value / total, 3) for code, value in weights.items()}
    else:
        even = round(1.0 / len(dims), 3)
        weights = {code: even for code in dims}

    # 「看什么」：dimensions 里的 look_for 优先，再合并顶层 watch
    watch = dict(dim_watch)
    top_watch = data.get("watch") if isinstance(data.get("watch"), dict) else {}
    for k, v in top_watch.items():
        if str(k) in codes:
            watch[str(k)] = str(v)

    # 五块提问重点：兼容英文 questions 与中文 five_blocks
    questions = data.get("questions") if isinstance(data.get("questions"), dict) else {}
    blocks = data.get("five_blocks") if isinstance(data.get("five_blocks"), dict) else {}
    zh = {"where": "我在哪", "gaps": "差在哪", "strengths": "凭什么",
          "trajectory": "怎么变", "next_steps": "下一步"}
    base_q = {key: "" for key in zh}
    for key in base_q:
        value = questions.get(key) or blocks.get(zh[key])
        if value:
            base_q[key] = str(value)

    return {
        "tag": tag, "dimensions": dims, "weights": weights, "watch": watch,
        "lens": str(data.get("lens") or ""), "questions": base_q,
        "source": "model",
    }


def _web_lines(rows, limit=8):
    """联网摘要压成几行给模型看：它要自己判断哪些是硬门槛。"""
    out = []
    for row in list(rows or [])[:limit]:
        title = _clip(row.get("title"), 40)
        summary = _clip(row.get("summary"), 100)
        if title and summary:
            out.append("%s | %s" % (title, summary))
    return "\n".join(out)


def generate(store, tag, llm=None, max_tokens=1024, temperature=0.2, web=None,
             fixed=None):
    """根据岗位标签推理分析模板。llm 可注入以便离线测试；web 是已检索到的摘要行。

    fixed 是管理页指定的「岗位固定框架」（模板 code 列表）：命中时直接用固定维度，
    不让模型每次重新推理，保证同一岗位的分析视角稳定。
    """
    from .llm import LLMClient, LLMError

    client = llm or LLMClient()
    fixed = fixed or {}
    if fixed.get("dimensions"):
        dims = [code for code in fixed["dimensions"] if code]
        weights = fixed.get("weights") or {}
        total = sum(float(weights.get(code) or 0) for code in dims)
        weights = ({code: round(float(weights.get(code) or 0) / total, 3) for code in dims}
                   if total > 0 else {code: round(1.0 / len(dims), 3) for code in dims})
        return {
            "tag": tag, "dimensions": dims, "weights": weights,
            "watch": fixed.get("watch") or {}, "lens": fixed.get("lens") or "",
            "questions": fixed.get("questions") or {},
            "source": "fixed", "version": int(fixed.get("version") or 1),
        }
    prompt = load_prompt()
    caps = "\n".join(capability_lines(store)) or "（本机没有能力清单）"
    corpus = "\n".join(corpus_lines(store)) or "（本机没有 JD 语料）"
    online = _web_lines(web) or "（未联网，或没检索到可用结果）"
    schema = json.dumps(prompt["output_schema"], ensure_ascii=False, indent=1)
    messages = [
        {"role": "system", "content": prompt["system_prompt"]},
        {"role": "user", "content": prompt["user_prompt_template"]
            .replace("{tag}", tag)
            .replace("{capabilities}", caps)
            .replace("{corpus}", corpus)
            .replace("{web}", online)
            .replace("{schema_json}", schema)},
    ]
    try:
        reply = client.chat(messages, temperature=temperature, max_tokens=max_tokens,
                            json_object=True, feature="analysis_template")
        return _normalize(parse_json_reply(reply.text), tag, store)
    except (LLMError, TemplateError, ValueError) as exc:
        return fallback(tag, store)
