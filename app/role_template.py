# -*- coding: utf-8 -*-
"""岗位模板：结构、体检、生成与比对（WP4）。

模板不是给人读的文档，是**提示词参数**：抽取时注入活动清单，标注时注入能力维度与
5 级锚点，分析时注入视角与权重（见 `docs/技术架构.md` §8.3）。因此它的结构必须能被
代码校验，缺字段就不该进流水线。

一个模板五段（`docs/技术架构.md` §8.1）：

  identity      边界：负责什么、不负责什么
  activities    活动 + 产出物 + 反例
  competencies  能力项 + 5 级锚点 + 每级反例 + 证据规则
  scoring       聚合规则、最低证据数、unknown 策略、权重
  analysis      哪些维度比市场、权重

三道体检（§8.2）：

  1. schema   字段完整、恰好 5 级、每级有反例
  2. JD 覆盖  每条 JD 要求能落到某个能力项；能力项要有 JD 原话支撑
  3. 历史覆盖 能力项在本人事项里 ≥1 条命中，否则标 uncalibrated（默认不参与评分）

只依赖标准库与同项目的 `market` / `capability`；不引 LLM 也能跑体检（`check`），
`generate` 有模型时用模型起草，没有就按语料出确定性草稿。
"""
import json
import os
import re
from datetime import datetime, timezone

from . import market

SCHEMA_VERSION = 1
ROLE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roles")
TAXONOMY_DIR = os.path.join(ROLE_DIR, "_taxonomy")

LEVELS = 5
# 每级必须有的两样东西：锚点（做到什么算这一级）与反例（什么样不算）
LEVEL_NAMES = ("参与", "独立常规", "独立复杂", "定标准", "定义方向")

LEVEL_ANCHORS = (
    "在他人指导下参与「%s」相关工作，产出需要他人复核",
    "能独立完成常规的「%s」工作，按既定做法交付",
    "能独立负责复杂的「%s」工作，对结果负责并处理异常",
    "能为团队定义「%s」的标准与做法，带人按标准完成",
    "能在「%s」上定义方向，并被外部（客户/行业）验证",
)

LEVEL_COUNTERS = (
    "只是旁听、转达或整理别人结论，没有自己的产出",
    "需要他人反复指导才能完成，或只能照抄模板",
    "只做执行不承担结果，出问题靠别人兜底",
    "带人只是挂名，没有形成可复用的标准或做法",
    "所谓方向只在自己团队内部成立，拿不到外部验证",
)

ENGINE_FIELDS = ("id", "created_at", "updated_at", "revision", "deleted_at",
                 "origin", "review_status", "reviewed_at", "confidence")


class TemplateError(Exception):
    """模板不合规或无法生成。message 直接给人看。"""


# ---- 读盘与目录 ------------------------------------------------------
def slug(tag):
    """岗位标签 → 文件名。中文保留，只压掉空白与危险字符。"""
    text = re.sub(r"[\\/:*?\"<>|\s]+", "-", (tag or "").strip()).strip("-")
    return text or "template"


def code_for(tag):
    """模板 code：英文标签转小写连字符；中文标签原样保留（比强制转拼音可读）。"""
    text = (tag or "").strip()
    if not text:
        return "template"
    if re.search(r"[\u4e00-\u9fff]", text):
        return text
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "template"


def template_path(name, directory=None):
    """`ai-application-pm` 或 `ai-application-pm.json` 都接受。"""
    directory = directory or ROLE_DIR
    base = os.path.basename(str(name or "").strip())
    if not base:
        raise TemplateError("模板名不能为空")
    if not base.endswith(".json"):
        base += ".json"
    return os.path.join(directory, base)


def templates(directory=None):
    """列出已有模板（不含 `_taxonomy`）。"""
    directory = directory or ROLE_DIR
    if not os.path.isdir(directory):
        return []
    out = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, ValueError):
            continue
        out.append({
            "file": name,
            "code": data.get("code") or name[:-5],
            "tag": data.get("tag") or "",
            "version": data.get("version") or "",
            "draft": bool(data.get("draft")),
            "competencies": len(data.get("competencies") or []),
            "activities": len(data.get("activities") or []),
        })
    return out


def load(name, directory=None):
    path = template_path(name, directory)
    if not os.path.exists(path):
        raise TemplateError("没有这个模板：%s" % os.path.basename(path))
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except ValueError as exc:
        raise TemplateError("模板不是合法 JSON：%s（%s）" % (os.path.basename(path), exc))


def match(name, directory=None):
    """按名字找模板：先精确，再 code，最后按标签包含关系兜底。

    档案里的岗位常带城市（「AI 产品经理（杭州）」），模板标签不带，
    所以允许「一个包含另一个」的匹配；仍找不到返回 None，交给调用方决定。
    """
    text = (name or "").strip()
    if not text:
        return None
    for candidate in (text, code_for(text)):
        try:
            return load(candidate, directory)
        except TemplateError:
            continue
    lowered = text.lower()
    best = None
    for row in templates(directory):
        tag = (row.get("tag") or "").strip()
        if not tag:
            continue
        if tag.lower() in lowered or lowered in tag.lower():
            if best is None or len(tag) > len(best[0]):
                best = (tag, row)
    if best:
        try:
            return load(best[1]["file"], directory)
        except TemplateError:
            return None
    return None


def save(template, directory=None):
    """写盘：先校验，再原子替换。不合规的模板不允许落盘。"""
    problems = validate(template)
    if problems:
        raise TemplateError("模板不合规，未保存：" + "；".join(problems[:5]))
    directory = directory or ROLE_DIR
    os.makedirs(directory, exist_ok=True)
    path = template_path(template.get("code") or template.get("tag") or "", directory)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(template, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    os.replace(tmp, path)
    return path


def taxonomy(name):
    """读 `roles/_taxonomy/<name>.json`；没有就返回空 dict。"""
    path = os.path.join(TAXONOMY_DIR, "%s.json" % name)
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return {}


# ---- 体检 1：schema --------------------------------------------------
def validate(template):
    """返回问题列表；空列表表示合规。"""
    problems = []
    if not isinstance(template, dict):
        return ["模板必须是 JSON 对象"]

    for key in ("schema", "code", "tag", "identity", "activities", "competencies", "scoring"):
        if key not in template:
            problems.append("缺少 %s" % key)
    if problems:
        return problems

    if template.get("schema") != SCHEMA_VERSION:
        problems.append("schema 应为 %d（实际 %r）" % (SCHEMA_VERSION, template.get("schema")))

    identity = template["identity"]
    if not isinstance(identity, dict):
        problems.append("identity 必须是对象")
    else:
        for key in ("responsible_for", "not_responsible_for"):
            value = identity.get(key)
            if not isinstance(value, list) or not value:
                problems.append("identity.%s 必须是非空数组" % key)
        # 边界写不出来，等于模板没定义清楚适用范围
        if isinstance(identity.get("responsible_for"), list) and isinstance(
                identity.get("not_responsible_for"), list):
            shared = set(identity["responsible_for"]) & set(identity["not_responsible_for"])
            if shared:
                problems.append("identity 里「负责」与「不负责」重叠：%s" % "、".join(sorted(shared)))

    activities = template["activities"]
    if not isinstance(activities, list) or not activities:
        problems.append("activities 必须是非空数组")
    else:
        seen = set()
        for index, activity in enumerate(activities, 1):
            if not isinstance(activity, dict):
                problems.append("activities[%d] 必须是对象" % index)
                continue
            for key in ("id", "name", "outputs", "counter_examples"):
                if key not in activity:
                    problems.append("activities[%d] 缺少 %s" % (index, key))
            aid = activity.get("id")
            if aid in seen:
                problems.append("activities 的 id 重复：%s" % aid)
            seen.add(aid)
            if isinstance(activity.get("outputs"), list) and not activity["outputs"]:
                problems.append("activities[%s] 的 outputs 不能为空" % aid)
            if isinstance(activity.get("counter_examples"), list) and not activity["counter_examples"]:
                problems.append("activities[%s] 必须有 counter_examples（否则无法判定没做）" % aid)

    competencies = template["competencies"]
    if not isinstance(competencies, list) or not competencies:
        problems.append("competencies 必须是非空数组")
    else:
        codes = set()
        for index, item in enumerate(competencies, 1):
            if not isinstance(item, dict):
                problems.append("competencies[%d] 必须是对象" % index)
                continue
            code = item.get("code")
            if not code:
                problems.append("competencies[%d] 缺少 code" % index)
            elif code in codes:
                problems.append("competencies 的 code 重复：%s" % code)
            codes.add(code)
            levels = item.get("levels")
            if not isinstance(levels, list):
                problems.append("competencies[%s] 缺少 levels" % code)
                continue
            if len(levels) != LEVELS:
                problems.append("competencies[%s] 必须恰好 %d 级（实际 %d）"
                                % (code, LEVELS, len(levels)))
            got = sorted(level.get("level") for level in levels if isinstance(level, dict))
            if got != list(range(1, LEVELS + 1)):
                problems.append("competencies[%s] 的级别必须是 1–%d 各一条（实际 %s）"
                                % (code, LEVELS, got))
            for level in levels:
                if not isinstance(level, dict):
                    continue
                if not str(level.get("anchor") or "").strip():
                    problems.append("competencies[%s] 第 %s 级缺少 anchor"
                                    % (code, level.get("level")))
                if not str(level.get("counter_example") or "").strip():
                    problems.append("competencies[%s] 第 %s 级缺少 counter_example"
                                    % (code, level.get("level")))
            if not str(item.get("evidence_rule") or "").strip():
                problems.append("competencies[%s] 缺少 evidence_rule" % code)

    scoring = template["scoring"]
    if not isinstance(scoring, dict):
        problems.append("scoring 必须是对象")
    else:
        aggregate = scoring.get("aggregate")
        if aggregate not in ("weighted_mean", "max", "evidence_count"):
            problems.append("scoring.aggregate 只能是 weighted_mean / max / evidence_count（实际 %r）"
                            % aggregate)
        if scoring.get("unknown_policy") not in ("uncalibrated", "zero", "ignore"):
            problems.append("scoring.unknown_policy 只能是 uncalibrated / zero / ignore（实际 %r）"
                            % scoring.get("unknown_policy"))
        min_evidence = scoring.get("min_evidence")
        if not isinstance(min_evidence, int) or min_evidence < 1:
            problems.append("scoring.min_evidence 必须 ≥1 的整数（实际 %r）" % min_evidence)

    return problems


# ---- 体检 2：JD 覆盖 ------------------------------------------------
# 「一条要求」的切分口径：JD 正文的任职要求通常按行或分号并列，一行一要求。
SPLIT_RE = re.compile(r"[\n；;。]+")
BULLET_RE = re.compile(r"^\s*(\d+[.、)]|[-*·•])\s*")


def jd_requirements(row):
    """把一条岗位样本拆成「要求」句子；没正文时退回标题+标签+关键词。"""
    text = row.get("jd_text") or ""
    parts = []
    for line in SPLIT_RE.split(text):
        line = BULLET_RE.sub("", line).strip()
        if len(line) >= 4:
            parts.append(line)
    if not parts:
        fallback = " ".join([row.get("title") or "", row.get("keyword") or "",
                             " ".join(str(tag) for tag in market._as_list(row.get("tags")))])
        if fallback.strip():
            parts = [fallback.strip()]
    return parts


def jd_coverage(template, rows):
    """每条 JD 要求落到哪个能力项；返回 {per_code, zero, unmapped, total, ...}。

    覆盖是按「要求」算的，不是按「岗位」算：一个 B 端系统产品岗可能整条 JD 都不含
    AI 产品能力信号，那是岗位方向不同，不该算成模板漏了能力项。
    """
    codes = [item.get("code") for item in template.get("competencies") or []]
    per_code = {code: {"postings": 0, "quotes": []} for code in codes}
    unmapped, unmapped_postings, total, total_reqs = [], [], 0, 0
    for row in rows:
        total += 1
        seen = set()
        for line in jd_requirements(row):
            total_reqs += 1
            probe = {"title": row.get("title"), "jd_text": line, "keyword": row.get("keyword"),
                     "tags": [], "degree": row.get("degree"), "experience": row.get("experience")}
            hits = market.requirements_of(probe)
            matched = False
            for code, needle in hits:
                if code not in per_code:
                    continue
                matched = True
                if code not in seen:
                    seen.add(code)
                    per_code[code]["postings"] += 1
                if len(per_code[code]["quotes"]) < 3:
                    per_code[code]["quotes"].append({"job": (row.get("title") or "")[:40],
                                                     "word": needle})
            if not matched and len(unmapped) < 20:
                unmapped.append({"id": row.get("id"), "title": (row.get("title") or "")[:40],
                                 "text": line[:60]})
        if not seen:
            unmapped_postings.append({"id": row.get("id"),
                                      "title": (row.get("title") or "")[:40],
                                      "keyword": row.get("keyword") or ""})
    zero = [code for code, stat in per_code.items() if stat["postings"] == 0]
    return {"total": total, "requirements": total_reqs, "per_code": per_code,
            "zero": zero, "unmapped": unmapped, "unmapped_postings": unmapped_postings,
            "unmapped_ratio": (len(unmapped_postings) / total) if total else 0.0}


# ---- 体检 3：历史覆盖 ----------------------------------------------
def history_coverage(store, template):
    """每个能力项在本人已确认证据里有多少条；0 命中的标 uncalibrated。"""
    from . import capability as capability_module

    counts = {}
    for row in capability_module.capabilities(store):
        counts[row["code"]] = {"fact": row["fact_count"], "inferred": row["inferred_count"],
                               "avg_strength": row["fact_avg_strength"]}
    per_code, uncalibrated = {}, []
    for item in template.get("competencies") or []:
        code = item.get("code")
        stat = counts.get(code)
        if stat is None:
            per_code[code] = {"fact": 0, "inferred": 0, "known": False}
            uncalibrated.append(code)
            continue
        per_code[code] = dict(stat, known=True)
        if stat["fact"] + stat["inferred"] < 1:
            uncalibrated.append(code)
    return {"per_code": per_code, "uncalibrated": uncalibrated}


# ---- 汇总体检 -------------------------------------------------------
# 允许「这条 JD 要求挂不上任何能力」的比例上限：招聘写法千奇百怪，
# 要求 100% 命中等于要求模板能解释所有岗位，那不现实。超过这个比例
# 说明模板的能力集确实太窄，需要补。
UNMAPPED_LIMIT = 0.25


def check(store, name, directory=None):
    """三道体检一起跑，返回可直接打印/返回给界面的 dict。"""
    template = load(name, directory)
    problems = validate(template)
    report = {
        "file": os.path.basename(template_path(name, directory)),
        "code": template.get("code"),
        "tag": template.get("tag"),
        "version": template.get("version"),
        "draft": bool(template.get("draft")),
        "schema": {"ok": not problems, "problems": problems},
        "jd": None,
        "history": None,
        "ok": False,
    }
    if store is not None:
        rows = [row for row in store.list("job_posting", limit=5000) if market.relevant(row)]
        report["jd"] = jd_coverage(template, rows)
        report["history"] = history_coverage(store, template)
        # 只有 analysis.market_dimensions 里声明要跟市场比的能力，才要求 JD 命中。
        # 「复盘迁移」这类能力在 JD 里几乎不写，硬要求命中等于逼着模板编造要求。
        declared = set((template.get("analysis") or {}).get("market_dimensions") or [])
        report["jd"]["zero_required"] = [code for code in report["jd"]["zero"]
                                         if code in declared]
        report["jd"]["zero_declared"] = [code for code in report["jd"]["zero"]
                                         if code not in declared]
        # 本机没有 JD 语料时这一项无从判断，直接标 skipped——别把「没采集」
        # 说成「模板零命中」，那是两件事。
        report["jd"]["skipped"] = report["jd"]["total"] == 0
    jd = report["jd"]
    report["ok"] = bool(
        report["schema"]["ok"]
        and (jd is None or jd["skipped"]
             or (not jd["zero_required"] and jd["unmapped_ratio"] <= UNMAPPED_LIMIT))
        and (report["history"] is None or not report["history"]["uncalibrated"]))
    return report


def render(report):
    """把体检结果排成人能读的表（CLI 用）。"""
    lines = []
    lines.append("模板：%s" % (report.get("file") or "—"))
    if report.get("tag"):
        lines.append("岗位：%s（%s%s）" % (report["tag"], report.get("version") or "未标版本",
                                         "，草稿" if report.get("draft") else ""))
    schema = report.get("schema") or {}
    lines.append("")
    lines.append("[1/3 schema] %s" % ("通过" if schema.get("ok") else "不通过"))
    for problem in schema.get("problems") or []:
        lines.append("    ✗ %s" % problem)

    jd = report.get("jd")
    if jd and jd.get("skipped"):
        lines.append("")
        lines.append("[2/3 JD 覆盖] 本机还没有 JD 语料，这项跳过（不是零命中）")
    elif jd:
        lines.append("")
        lines.append("[2/3 JD 覆盖] 样本 %d 条 / 要求 %d 句" % (jd["total"], jd["requirements"]))
        for code, stat in jd["per_code"].items():
            mark = "✓" if stat["postings"] else "✗"
            words = "、".join(quote["word"] for quote in stat["quotes"]) or "—"
            lines.append("    %s %-4s 命中 %3d 条   原话：%s" % (mark, code, stat["postings"], words))
        if jd.get("zero_declared"):
            lines.append("    · 零命中但已声明不由市场驱动：%s" % "、".join(jd["zero_declared"]))
        if jd.get("zero_required"):
            lines.append("    ✗ 零命中能力：%s" % "、".join(jd["zero_required"]))
        ratio = jd["unmapped_ratio"]
        lines.append("    挂不上能力的要求：%d 句 / 整条挂不上的岗位 %d 条（%.0f%%）"
                     % (len(jd["unmapped"]), len(jd["unmapped_postings"]), ratio * 100))
        for row in jd["unmapped"][:5]:
            lines.append("      · %s" % row["text"])
        if ratio > UNMAPPED_LIMIT:
            lines.append("    ✗ 挂不上的比例超过 %.0f%%，模板能力集偏窄" % (UNMAPPED_LIMIT * 100))

    history = report.get("history")
    if history:
        lines.append("")
        lines.append("[3/3 历史覆盖] 本人证据")
        for code, stat in history["per_code"].items():
            if not stat.get("known"):
                lines.append("    ! %-4s 能力词典里没有这个 code" % code)
                continue
            mark = "✓" if stat["fact"] + stat["inferred"] else "✗"
            avg = stat.get("avg_strength")
            lines.append("    %s %-4s 确认 %3d 条 / 推断 %3d 条%s"
                         % (mark, code, stat["fact"], stat["inferred"],
                            "" if avg is None else "（均强度 %.2f）" % avg))
        if history["uncalibrated"]:
            lines.append("    ✗ 未校准（0 条证据，默认不参与评分）：%s"
                         % "、".join(history["uncalibrated"]))

    lines.append("")
    lines.append("结论：%s" % ("可以进流水线" if report.get("ok") else "还需要改模板"))
    return "\n".join(lines)


# ---- 生成 -----------------------------------------------------------
def _clip(text, limit=60):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:limit]


def _levels(name):
    return [{"level": index + 1,
             "anchor": LEVEL_ANCHORS[index] % name,
             "counter_example": LEVEL_COUNTERS[index]}
            for index in range(LEVELS)]


def draft_from_corpus(store, tag, capability_codes=None):
    """不调模型时的确定性草稿：岗位链路 + JD 语料 + 能力词典拼出五段。

    `draft: true` 用来提示「这份模板还没经过模型起草与人工校准」。
    """
    from . import capability as capability_module
    from . import roles as roles_module

    dictionary = {row["code"]: row for row in capability_module.capabilities(store)}
    codes = capability_codes or list(dictionary)
    if not codes:
        raise TemplateError("能力词典里没有任何能力项，先生成/初始化能力词典再起草岗位模板")
    missing = [code for code in codes if code not in dictionary]
    if missing:
        raise TemplateError("能力词典里没有这些 code：%s" % "、".join(missing))

    rows = [row for row in store.list("job_posting", limit=5000) if market.relevant(row)]
    cover = jd_coverage({"competencies": [{"code": code} for code in codes]}, rows)

    role_name, stages = roles_module.playbook(tag)
    taxonomy_mehta = taxonomy("mehta")
    groups = (taxonomy_mehta.get("groups") or {})

    activities = []
    for index, (stage, triggers, _caps) in enumerate(stages, 1):
        activities.append({
            "id": "A%d" % index,
            "name": stage,
            "triggers": triggers,
            "outputs": ["%s阶段的产出物（待校准）" % stage],
            "counter_examples": ["只在会上提到过，没有留下可核对的产出"],
        })

    competencies = []
    for code in codes:
        row = dictionary[code]
        group = (groups.get(row["category"]) or {}).get("code") or row["category"]
        competencies.append({
            "code": code,
            "name": row["name"],
            "group": group,
            "definition": row["definition"],
            "levels": _levels(row["name"]),
            "evidence_rule": "证据必须来自已确认事项；quote 逐字摘自原文；"
                             "只有职责描述、没有具体做法的，强度取 1。",
        })

    # 权重按 JD 命中比例分：命中多的能力在市场上更常被要求，权重就高。
    # 一条都没命中时平均分，避免全 0 让后续聚合无意义。
    weights = {}
    hits = {code: stat["postings"] for code, stat in cover["per_code"].items()}
    total = sum(hits.values())
    for code in codes:
        weights[code] = round(hits.get(code, 0) / total, 3) if total else round(1.0 / len(codes), 3)

    aipm = taxonomy("aipm")
    return {
        "schema": SCHEMA_VERSION,
        "code": code_for(tag),
        "tag": tag,
        "version": "1.0.0",
        "draft": True,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": {
            "framework": ["O*NET（活动词表子集）", "SFIA（级别动词）",
                          "Mehta（12 项能力分组）", "AI PM 五维（及格/优秀线）"],
            "jd_count": len(rows),
            "playbook": role_name,
        },
        "identity": {
            "responsible_for": ["%s 的核心职责（待校准）" % tag],
            "not_responsible_for": ["不在 %s 职责范围内的工作（待校准）" % tag],
            "seniority_hint": (aipm.get("seniority_hint") or ""),
        },
        "activities": activities,
        "competencies": competencies,
        "scoring": {
            "aggregate": "weighted_mean",
            "min_evidence": 2,
            "unknown_policy": "uncalibrated",
            "weights": weights,
            "rule": "能力值由代码按证据聚合，不交给模型打分。",
        },
        "analysis": {
            "market_dimensions": codes,
            "weights": weights,
            "baseline": (aipm.get("dimensions") or {}),
        },
    }


PROMPT_NAME = "role_template.v1.json"
PROMPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")


def load_prompt():
    path = os.path.join(PROMPT_DIR, PROMPT_NAME)
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def generate(store, tag, llm=None, capability_codes=None, save_to=None, temperature=0.2,
             max_tokens=8192):
    """生成模板：有 llm 让它按 schema 起草，没有就用语料草稿。

    无论哪条路，生成后都跑一遍 schema 体检；不通过就退回草稿而不是写坏文件。
    """
    baseline = draft_from_corpus(store, tag, capability_codes)
    if llm is None:
        path = save(baseline, save_to) if save_to is not False else None
        return {"template": baseline, "path": path, "drafted_by": "corpus"}

    prompt = load_prompt()
    rows = [row for row in store.list("job_posting", limit=5000) if market.relevant(row)]
    corpus = "\n".join(
        "%s | %s | %s" % (_clip(row.get("title"), 30), _clip(row.get("keyword"), 12),
                          _clip(row.get("jd_text"), 300))
        for row in rows[:40])
    messages = [
        {"role": "system", "content": prompt["system_prompt"]},
        {"role": "user", "content": prompt["user_prompt_template"].replace("{tag}", tag)
            .replace("{schema_json}", json.dumps(_schema_hint(), ensure_ascii=False, indent=1))
            .replace("{capabilities}", "\n".join(
                "%s | %s | %s" % (item["code"], item["name"], _clip(item["definition"], 40))
                for item in baseline["competencies"]))
            .replace("{corpus}", corpus or "（本机没有 JD 语料）")},
    ]
    reply = llm.chat(messages, temperature=temperature, max_tokens=max_tokens,
                     json_object=True, feature="role_template")
    from .extract import parse_json_reply
    data = parse_json_reply(reply.text)
    if isinstance(data, dict) and isinstance(data.get("template"), dict):
        data = data["template"]
    if not isinstance(data, dict):
        raise TemplateError("模型回复不是对象")

    merged = _merge(baseline, data, tag)
    problems = validate(merged)
    drafted_by = "model"
    if problems:
        # 模型漏字段是常态：缺的部分保留草稿值，但把问题写进来源说明
        merged = _fill_missing(merged, baseline)
        drafted_by = "model+corpus"
        merged.setdefault("sources", {})["model_problems"] = problems[:8]
    path = save(merged, save_to) if save_to is not False else None
    return {"template": merged, "path": path, "drafted_by": drafted_by,
            "problems": validate(merged)}


def _schema_hint():
    """给模型看的骨架：只给结构与字段名，不给现成答案。"""
    return {
        "identity": {"responsible_for": ["…"], "not_responsible_for": ["…"]},
        "activities": [{"id": "A1", "name": "…", "outputs": ["…"], "counter_examples": ["…"]}],
        "competencies": [{"code": "PU1", "name": "…",
                          "levels": [{"level": 1, "anchor": "…", "counter_example": "…"}],
                          "evidence_rule": "…"}],
        "scoring": {"aggregate": "weighted_mean", "min_evidence": 2,
                    "unknown_policy": "uncalibrated", "weights": {"PU1": 0.1}},
        "analysis": {"market_dimensions": ["PU1"], "weights": {"PU1": 0.1}},
    }


def _merge(baseline, data, tag):
    """模型产物叠加在草稿上：只接受结构合法的段，代码与能力清单以草稿为准。"""
    out = dict(baseline)
    out["draft"] = False
    out["tag"] = tag
    for key in ("identity", "activities", "competencies", "scoring", "analysis"):
        value = data.get(key)
        if isinstance(value, (dict, list)) and value:
            out[key] = value
    if data.get("version"):
        out["version"] = str(data["version"])
    # 能力 code 与分类不能被模型换掉：下游分析按 code 关联证据
    allowed = {item["code"]: item for item in baseline["competencies"]}
    fixed = []
    for item in out.get("competencies") or []:
        code = item.get("code")
        if code not in allowed:
            continue
        merged = dict(allowed[code])
        merged.update({key: item[key] for key in ("levels", "evidence_rule", "definition")
                       if item.get(key)})
        fixed.append(merged)
    out["competencies"] = fixed or baseline["competencies"]
    out.setdefault("sources", {})["jd_count"] = baseline["sources"]["jd_count"]
    return out


def _fill_missing(model_template, baseline):
    out = dict(model_template)
    for key in ("schema", "code", "tag", "version", "identity", "activities",
                "competencies", "scoring"):
        if not out.get(key) and baseline.get(key):
            out[key] = baseline[key]
    out.setdefault("analysis", baseline.get("analysis"))
    return out


# ---- 比对 -----------------------------------------------------------
def diff(left, right, left_name="left", right_name="right"):
    """两份模板的差异：新增/删除的能力项、级别锚点改动、权重变化。"""
    a = load(left) if isinstance(left, str) else left
    b = load(right) if isinstance(right, str) else right
    ac = {item["code"]: item for item in a.get("competencies") or []}
    bc = {item["code"]: item for item in b.get("competencies") or []}
    added = [code for code in bc if code not in ac]
    removed = [code for code in ac if code not in bc]
    changed = []
    for code in (code for code in bc if code in ac):
        before = {level["level"]: level.get("anchor") for level in ac[code].get("levels") or []}
        after = {level["level"]: level.get("anchor") for level in bc[code].get("levels") or []}
        levels = [{"level": level, "from": before.get(level), "to": after.get(level)}
                  for level in sorted(set(before) | set(after))
                  if before.get(level) != after.get(level)]
        rules = (ac[code].get("evidence_rule") != bc[code].get("evidence_rule"))
        if levels or rules:
            changed.append({"code": code, "levels": levels, "evidence_rule": rules})
    weights = []
    aw = ((a.get("scoring") or {}).get("weights") or {})
    bw = ((b.get("scoring") or {}).get("weights") or {})
    for code in sorted(set(aw) | set(bw)):
        if abs((aw.get(code) or 0) - (bw.get(code) or 0)) > 1e-9:
            weights.append({"code": code, "from": aw.get(code), "to": bw.get(code)})
    return {"left": left_name, "right": right_name, "added": added, "removed": removed,
            "changed": changed, "weights": weights,
            "identical": not (added or removed or changed or weights)}


def render_diff(result):
    lines = ["比对：%s → %s" % (result["left"], result["right"])]
    if result["identical"]:
        lines.append("    两份模板完全一致")
        return "\n".join(lines)
    if result["added"]:
        lines.append("    新增能力：%s" % "、".join(result["added"]))
    if result["removed"]:
        lines.append("    删除能力：%s" % "、".join(result["removed"]))
    for item in result["changed"]:
        lines.append("    改动 %s（%d 级锚点%s）" % (
            item["code"], len(item["levels"]), "，证据规则也变了" if item["evidence_rule"] else ""))
        for level in item["levels"]:
            lines.append("      L%d  %s → %s" % (level["level"], _clip(level["from"], 30),
                                                _clip(level["to"], 30)))
    for item in result["weights"]:
        lines.append("    权重 %s：%s → %s" % (item["code"], item["from"], item["to"]))
    return "\n".join(lines)
