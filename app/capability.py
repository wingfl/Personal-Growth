# -*- coding: utf-8 -*-
"""能力词典与能力证据（第 5 步）。

设计原则（对应产品四原则与架构原则⑥）：
  * 记录优先：证据只能来自已确认的工作事项、项目或成果，不凭空生成能力分。
  * 数据有来源：每条证据带原文 quote（strength_basis）与目标记录 id，可回溯。
  * 时间主线：证据带 occurred_at，可按月份看变化。
  * 长期回顾：能力画像按「证据数量 + 强度」呈现，不造总分。

流程：seed() 建词典（builtin）→ CapabilityMapper 把事项映射成证据建议
（change_proposal，target=capability_evidence）→ 人工 confirm 后才是正式证据。
"""
import json
import re
import time

from .extract import ExtractError, parse_json_reply, render_prompt
from .ids import now_iso, uuid7
from .roles import INFERRED_STRENGTH, chain_text, implied_stages, pick_capability, role_of
from .llm import LLMClient, LLMError


def _accumulate_usage(total, reply):
    """把一次回复的用量累加进作业级账本（字段口径同 Reply.usage_summary）。"""
    summary = reply.usage_summary() if hasattr(reply, "usage_summary") else {}
    for key in ("input", "output", "total"):
        value = summary.get(key)
        if isinstance(value, int):
            total[key] = total.get(key, 0) + value
    for key in ("cached_input", "reasoning_output"):
        value = summary.get(key)
        if isinstance(value, int):
            total[key] = total.get(key, 0) + value
    return total

FRAMEWORK = "产品经理能力框架（自建 v1）"
LEVEL_SCALE = "1 参与｜2 独立完成常规｜3 独立负责复杂｜4 定标准/带人｜5 定义方向并被外部验证"

# 5 级的短标签：与岗位模板的级别名一致（app/role_template.py LEVEL_NAMES）。
# 标注时模型可以只给级别词，代码按这张表换算成 1–5 的强度。
LEVEL_NAMES = ("参与", "独立常规", "独立复杂", "定标准", "定义方向")
LEVEL_WORDS = {
    "参与": 1,
    "独立常规": 2,
    "独立复杂": 3,
    "定标准": 4,
    "定义方向": 5,
    # 旧口径（内建框架与 v1 提示词里用过），保证历史输出仍能解析
    "1": 1, "2": 2, "3": 3, "4": 4, "5": 5,
    "独立完成常规": 2,
    "独立负责复杂": 3,
    "定标准/带人": 4,
    "定义方向并被外部验证": 5,
}


def strength_of_level(value, level_names=None):
    """把级别词（或数字）换算成 1–5 的强度；认不出返回 None。

    先按模板给的级别名精确匹配，再按内建词表，最后做包含匹配——
    模型偶尔会写「独立复杂（三级）」这种带括号的口径。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 5 else None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        return number if 1 <= number <= 5 else None
    names = list(level_names or LEVEL_NAMES)
    if text in names:
        return names.index(text) + 1
    if text in LEVEL_WORDS:
        return LEVEL_WORDS[text]
    for index, name in enumerate(names, start=1):
        if name and (name in text or text in name):
            return index
    return None


# 分类 code → (名称, 描述)
CATEGORIES = [
    ("PU", "产品与用户", "判断做什么：用户、场景、方案与数据"),
    ("DQ", "交付与质量", "把事做成：推进、验收与风险"),
    ("CO", "协作与影响", "通过他人拿结果：协作与表达"),
    ("CG", "复盘与迁移", "把经历变成能力：领域知识与复盘"),
]

# (code, 分类, 名称, 定义, 典型行为)
CAPABILITIES = [
    ("PU1", "PU", "用户洞察", "从真实用户场景与反馈中识别问题与需求，而不是从功能清单出发。",
     "能说清目标用户是谁、在什么场景下遇到什么问题，并给出判断依据。"),
    ("PU2", "PU", "产品设计", "把需求转成可交付的方案：范围、流程、验收标准与取舍。",
     "方案里写清做什么、不做什么、怎么验收，开发能直接照此排期。"),
    ("PU3", "PU", "数据分析", "用数据定位问题、验证假设，并让判断可被复核。",
     "先定义指标与口径，再给结论；能量化收益或问题规模。"),
    ("DQ1", "DQ", "项目推进", "拆解、排期、跟进，让多方按节奏交付。",
     "有里程碑与责任人，阻塞能提前暴露并推动解决。"),
    ("DQ2", "DQ", "质量与验收", "定义验收标准并验证上线质量，而不是只看出包。",
     "上线前有验收清单与回归范围，问题闭环有记录。"),
    ("DQ3", "DQ", "风险处理", "提前识别风险、给出取舍，并在需要时升级。",
     "说清风险影响与备选方案，决策有记录。"),
    ("CO1", "CO", "跨团队协作", "对齐目标、处理分歧，推动跨团队共同交付。",
     "能让不同角色对同一目标达成一致，并对齐接口与节奏。"),
    ("CO2", "CO", "沟通表达", "把复杂问题讲清楚，形成可执行的结论与记录。",
     "文档/汇报能让读者快速抓住结论、依据与下一步。"),
    ("CG1", "CG", "领域知识", "在业务与行业上的持续积累，能迁移到新问题。",
     "能解释行业规则与约束，并据此调整方案。"),
    ("CG2", "CG", "复盘迁移", "从经历中提炼可复用方法，并改进下一次做法。",
     "复盘写出有效/无效动作与下次改动，而不只是罗列过程。"),
]

EVIDENCE_TYPES = ("responsibility", "performance", "complexity", "contribution")
EVIDENCE_TYPE_LABEL = {
    "responsibility": "职责常态",
    "performance": "结果突出",
    "complexity": "复杂度高",
    "contribution": "关键贡献",
}
MAX_QUOTE = 300


def _now():
    return now_iso()


class CapabilityError(Exception):
    """能力词典或证据流程中的错误。"""


def seed(store):
    """幂等写入能力分类与词典。返回 (新增分类, 新增能力)。"""
    existing_categories = {row["name"]: row for row in store.list("capability_category", limit=200)}
    category_ids = {}
    created_categories = 0
    for index, (code, name, description) in enumerate(CATEGORIES):
        row = existing_categories.get(name)
        if row:
            category_ids[code] = row["id"]
            continue
        rid = store.insert("capability_category", {
            "name": name,
            "description": description,
            "sort_order": index,
            "category_path": name,
            "level_depth": 1,
            "is_assignable": True,
            "origin": "system",
        })
        category_ids[code] = rid
        created_categories += 1

    existing_capabilities = {row["code"]: row for row in store.list("capability", limit=500)}
    created_capabilities = 0
    for code, category, name, definition, behavior in CAPABILITIES:
        if code in existing_capabilities:
            continue
        store.insert("capability", {
            "code": code,
            "name": name,
            "category_id": category_ids[category],
            "definition": definition,
            "source_type": "builtin",
            "status": "active",
            "is_core": True,
            "framework_name": FRAMEWORK,
            "level_scale_note": LEVEL_SCALE,
            "typical_behavior": behavior,
            "origin": "system",
        })
        created_capabilities += 1
    store.commit()
    return created_categories, created_capabilities


def capabilities(store):
    """按分类聚合能力词典（带证据数量与平均强度）。"""
    rows = store.query(
        """
        SELECT c.id, c.code, c.name, c.definition, c.typical_behavior,
               cc.name AS category_name, cc.sort_order AS category_order,
               COUNT(e.id) AS evidence_count,
               SUM(CASE WHEN e.is_fact = 0 THEN 1 ELSE 0 END) AS inferred_count,
               SUM(CASE WHEN e.is_fact = 1 THEN 1 ELSE 0 END) AS fact_count,
               AVG(e.strength) AS avg_strength,
               AVG(CASE WHEN e.is_fact = 1 THEN e.strength END) AS fact_avg_strength,
               MAX(e.occurred_at) AS last_evidence_at
          FROM capability c
          JOIN capability_category cc ON cc.id = c.category_id
          LEFT JOIN capability_evidence e
                 ON e.capability_id = c.id AND e.deleted_at IS NULL
         WHERE c.deleted_at IS NULL
         GROUP BY c.id
         ORDER BY cc.sort_order, c.code
        """
    )
    out = []
    for row in rows:
        out.append({
            "id": row["id"],
            "code": row["code"],
            "name": row["name"],
            "definition": row["definition"],
            "typical_behavior": row["typical_behavior"],
            "category": row["category_name"],
            "evidence_count": row["evidence_count"] or 0,
            "inferred_count": row["inferred_count"] or 0,
            "fact_count": row["fact_count"] or 0,
            "avg_strength": round(row["avg_strength"], 2) if row["avg_strength"] is not None else None,
            "fact_avg_strength": (round(row["fact_avg_strength"], 2)
                                  if row["fact_avg_strength"] is not None else None),
            "last_evidence_at": row["last_evidence_at"],
        })
    return out


def evidence(store, capability_id, limit=200):
    rows = store.query(
        """
        SELECT e.id, e.evidence_type, e.strength, e.statement, e.strength_basis,
               e.occurred_at, e.target_type, e.target_id, e.origin,
               e.is_fact, e.fact_basis,
               i.title AS item_title, i.project_id, p.name AS project_name, p.goal AS project_goal,
               e.created_at
          FROM capability_evidence e
          LEFT JOIN work_item i ON i.id = e.target_id AND e.target_type = 'work_item'
          LEFT JOIN project p ON p.id = i.project_id
         WHERE e.capability_id = ? AND e.deleted_at IS NULL
         ORDER BY e.occurred_at DESC, e.created_at DESC
         LIMIT ?
        """,
        (capability_id, limit),
    )
    return [dict(row) for row in rows]


def infer_chain(store, role=None, limit=None, dry_run=False):
    """按岗位链路补出「一句话里程碑」背后的常规环节，计入本人能力（fact_basis 注明来源）。

    只对已经确认的事项做；同一事项 + 同一能力已有证据或待审建议时跳过。
    返回 {"role","chain","items","proposals","by_stage"}。
    """
    role = role or role_of(store)
    caps = {row["code"]: row for row in capabilities(store) if row["evidence_count"] >= 0}
    if not caps:
        raise CapabilityError("能力词典为空：先运行 python -m app.cli capability seed")

    covered = set()
    for row in store.query(
            "SELECT target_id, capability_id FROM capability_evidence WHERE deleted_at IS NULL"):
        covered.add((row["target_id"], row["capability_id"]))
    for row in store.query(
            "SELECT proposed_payload FROM change_proposal WHERE target_entity_type = "
            "'capability_evidence' AND status = 'pending' AND deleted_at IS NULL"):
        try:
            payload = json.loads(row["proposed_payload"] or "{}")
        except ValueError:
            continue
        covered.add((payload.get("target_id"), payload.get("capability_id")))

    items = store.query(
        "SELECT id, title, content, occurred_at, is_routine FROM work_item "
        "WHERE deleted_at IS NULL AND review_status = 'confirmed' AND is_routine = 0 "
        "ORDER BY occurred_at ASC")
    plan = []
    for item in items:
        text = "%s\n%s" % (item["title"] or "", item["content"] or "")
        if len(text.strip()) < 10:
            continue
        matched = implied_stages(text, role)
        if not matched:
            continue
        # 一句话的落点在最后一个命中阶段；补「它 + 前一环」两段，最像一个真实链路
        picked = matched[-2:] if len(matched) > 1 else matched[-1:]
        for stage, stage_caps in picked:
            # 每个阶段按文本线索挑一项能力：稳定、可预期，不会因为已覆盖就滑到下一个
            code, name = pick_capability(text, stage_caps)
            cap = caps.get(code)
            if not cap or (item["id"], cap["id"]) in covered:
                continue
            covered.add((item["id"], cap["id"]))
            plan.append((item, stage, cap, name))
        if limit and len({entry[0]["id"] for entry in plan}) >= limit:
            break

    by_stage = {}
    for _item, stage, _cap, _name in plan:
        by_stage[stage] = by_stage.get(stage, 0) + 1
    summary = {"role": role, "chain": chain_text(role),
               "items": len({entry[0]["id"] for entry in plan}),
               "proposals": len(plan), "by_stage": by_stage}
    if dry_run or not plan:
        return summary

    batch_id = uuid7()
    job_id = store.insert("ai_job", {
        "job_type": "capability_evidence",
        "trigger_type": "manual",
        "input_scope": json.dumps({"batch_id": batch_id, "mode": "role_chain",
                                   "role": role,
                                   "item_ids": sorted({entry[0]["id"] for entry in plan})},
                                  ensure_ascii=False),
        "status": "succeeded",
        "result_summary": "按岗位常规环节补全 %d 条能力证据（计入本人能力）" % len(plan),
    })
    for item, stage, cap, _name in plan:
        store.insert("change_proposal", {
            "job_id": job_id,
            "batch_id": batch_id,
            "change_type": "create",
            "target_entity_type": "capability_evidence",
            "proposed_payload": json.dumps({
                "capability_id": cap["id"],
                "evidence_type": "performance",
                "target_type": "work_item",
                "target_id": item["id"],
                "statement": "完成「%s」通常包含%s环节" % ((item["title"] or "")[:40], stage),
                "occurred_at": item["occurred_at"],
                "strength": INFERRED_STRENGTH,
                "strength_basis": (item["title"] or "")[:200],
                "aspect_focus": cap["name"],
                "is_fact": 1,
                "fact_basis": "按%s的岗位常规环节补全（依据事项「%s」），不是原文逐字" % (role, (item["title"] or "")[:40]),
            }, ensure_ascii=False),
            "diff_summary": "补全能力证据：%s · %s" % (cap["name"], item["title"] or ""),
            "reason": "岗位常规环节，计入你本人的能力；如与实际不符可在确认前删改",
            "status": "pending",
            "priority": 4,
        })
    store.commit()
    summary["job_id"] = job_id
    return summary


class CapabilityMapper:
    """把已确认的工作事项映射成能力证据建议（不直接写正式证据）。

    标注口径来自岗位模板（`roles/<岗位>.json`）：能力项、5 级锚点与反例都
    从模板读，不再写死在提示词里。没有模板时退回内建框架的词表，行为与
    v1 一致（不影响老库）。
    """

    def __init__(self, store, llm=None, template_name=None):
        self.store = store
        self.llm = llm or LLMClient()
        self.template_name = template_name

    def template(self):
        """取当前启用的标注提示词：有 v2 用 v2，否则退回最新一版。"""
        rows = self.store.list("prompt_template",
                               {"job_type": "capability_evidence", "is_active": 1},
                               limit=20, order_by="version DESC")
        if not rows:
            raise CapabilityError("提示词模板缺失：先运行 python -m app.cli ai seed")
        return rows[0]

    def role_template(self):
        """取岗位模板；找不到返回 None（不是错误，退回内建词表）。"""
        from . import role_template as role_template_module

        name = self.template_name
        if not name:
            try:
                from .roles import role_of
                name = role_of(self.store)
            except Exception:
                name = None
        if not name:
            return None
        return role_template_module.match(name)

    def _role_template_text(self, template):
        """把模板压成提示词里的一段文字：身份边界 + 活动 + 每项能力的 5 级锚点。"""
        from .role_template import LEVEL_NAMES as TEMPLATE_LEVELS

        if not template:
            return "（没有岗位模板，按内建能力框架的通用口径标注）"
        lines = ["岗位：%s（%s）" % (template.get("tag") or "", template.get("version") or "未标版本")]
        identity = template.get("identity") or {}
        responsible = identity.get("responsible_for") or []
        not_responsible = identity.get("not_responsible_for") or []
        if responsible:
            lines.append("负责：" + "；".join(str(x)[:40] for x in responsible[:6]))
        if not_responsible:
            lines.append("不负责：" + "；".join(str(x)[:40] for x in not_responsible[:6]))
        activities = template.get("activities") or []
        if activities:
            lines.append("主要活动：" + "；".join(
                "%s（产出：%s）" % ((item.get("name") or "")[:20],
                                  "、".join(str(o)[:16] for o in (item.get("outputs") or [])[:3]))
                for item in activities[:8]))
        blocks = []
        for item in template.get("competencies") or []:
            levels = []
            for row in item.get("levels") or []:
                number = row.get("level")
                name = TEMPLATE_LEVELS[number - 1] if isinstance(number, int) and 1 <= number <= 5 else ""
                anchor = (row.get("anchor") or "").strip()
                counter = (row.get("counter_example") or "").strip()
                if not anchor:
                    continue
                piece = "  L%s %s：%s" % (number, name, anchor[:70])
                if counter:
                    piece += "（反例：%s）" % counter[:40]
                levels.append(piece)
            if levels:
                blocks.append("%s %s：\n%s" % (item.get("code"), item.get("name"),
                                               "\n".join(levels)))
        if blocks:
            lines.append("能力项与 5 级锚点：")
            lines.extend(blocks)
        return "\n".join(lines)

    def remap_preview(self, limit=None):
        """重标前的影响面：不调模型，只数会动到多少条证据。"""
        role_template = self.role_template()
        codes = None
        if role_template:
            declared = [item.get("code") for item in (role_template.get("competencies") or [])
                        if item.get("code")]
            if declared:
                codes = set(declared)
        items = self._remap_items(limit)
        index = self._evidence_index()
        affected = sum(len(index.get(item["id"]) or {}) for item in items)
        return {"items": len(items), "evidence": affected,
                "template": (role_template or {}).get("tag"),
                "codes": sorted(codes) if codes else None}

    def _items(self, limit=None, remap=False):
        done = self.store.query(
            "SELECT DISTINCT target_id FROM capability_evidence WHERE deleted_at IS NULL")
        done_ids = {row["target_id"] for row in done}
        if remap:
            # remap：重跑已有证据的事项，用新模板重新判断强度
            return self._remap_items(limit)
        # 已经生成过、还没确认的建议也跳过，避免重跑时同一事项被标注两次
        pending = self.store.query(
            "SELECT proposed_payload FROM change_proposal "
            "WHERE target_entity_type = 'capability_evidence' AND status = 'pending' "
            "AND deleted_at IS NULL")
        for row in pending:
            try:
                target = json.loads(row["proposed_payload"] or "{}").get("target_id")
            except ValueError:
                continue
            if target:
                done_ids.add(target)
        rows = self.store.query(
            """
            SELECT i.id, i.title, i.content, i.item_type, i.occurred_at, i.project_id,
                   p.name AS project_name
              FROM work_item i
              LEFT JOIN project p ON p.id = i.project_id
             WHERE i.deleted_at IS NULL
             ORDER BY i.occurred_at ASC, i.created_at ASC
            """
        )
        items = [dict(row) for row in rows if row["id"] not in done_ids]
        if limit:
            items = items[:limit]
        return items

    def _remap_items(self, limit=None):
        """remap 用的候选：已经确认过证据的事项，带上现有证据，便于逐条重判。"""
        rows = self.store.query(
            """
            SELECT DISTINCT i.id, i.title, i.content, i.item_type, i.occurred_at, i.project_id,
                   p.name AS project_name
              FROM work_item i
              LEFT JOIN project p ON p.id = i.project_id
              JOIN capability_evidence e ON e.target_id = i.id AND e.deleted_at IS NULL
             WHERE i.deleted_at IS NULL
             ORDER BY i.occurred_at ASC, i.created_at ASC
            """
        )
        items = [dict(row) for row in rows]
        if limit:
            items = items[:limit]
        return items

    def _evidence_index(self):
        """{事项 id: {能力 code: 证据 id}}，remap 时判断该改哪一条。"""
        caps = {row["id"]: row["code"] for row in self.store.list("capability", limit=500)}
        index = {}
        for row in self.store.list("capability_evidence", limit=5000):
            code = caps.get(row.get("capability_id"))
            if not code:
                continue
            index.setdefault(row.get("target_id"), {})[code] = row["id"]
        return index

    def _capability_lines(self, codes=None):
        rows = capabilities(self.store)
        if not rows:
            raise CapabilityError("能力词典为空：先运行 python -m app.cli capability seed")
        if codes:
            rows = [row for row in rows if row["code"] in codes]
            if not rows:
                raise CapabilityError("岗位模板里的能力项在本机能力词典里都找不到："
                                      "先跑 python -m app.cli capability seed")
        return "\n".join(
            "%s | %s | %s | %s" % (row["code"], row["name"], row["definition"], row["typical_behavior"])
            for row in rows
        ), {row["code"]: row for row in rows}

    @staticmethod
    def _item_lines(items):
        lines = []
        for item in items:
            content = re.sub(r"\s+", " ", item.get("content") or "").strip()[:200]
            lines.append("%s | %s | %s | %s | %s | %s" % (
                item["id"], item.get("occurred_at") or "", item.get("item_type") or "",
                item.get("project_name") or "—", item.get("title") or "", content))
        return "\n".join(lines)

    def run(self, limit=None, batch_size=40, dry_run=False, temperature=None, max_tokens=None,
            remap=False):
        template = self.template()
        role_template = self.role_template()
        items = self._items(limit, remap=remap)
        codes = None
        if role_template:
            declared = [item.get("code") for item in (role_template.get("competencies") or [])
                        if item.get("code")]
            if declared:
                codes = set(declared)
        capability_text, by_code = self._capability_lines(codes)
        template_text = self._role_template_text(role_template)
        level_names = LEVEL_NAMES
        evidence_index = self._evidence_index() if remap else {}
        scope = {
            "capabilities": capability_text,
            "items": self._item_lines(items[:batch_size]),
            "role_template": template_text,
            "level_scale": "｜".join(LEVEL_NAMES),
        }
        if not items:
            return {"items": 0, "proposals": 0, "message": "没有待标注的事项"}
        if dry_run:
            messages = [
                {"role": "system", "content": template["system_prompt"]},
                {"role": "user", "content": render_prompt(
                    template["user_prompt_template"], scope)},
            ]
            return {"dry_run": True, "items": len(items), "remap": bool(remap),
                    "template": (role_template or {}).get("tag"),
                    "messages": messages}

        batch_id = uuid7()
        job_id = self.store.insert("ai_job", {
            "job_type": "capability_evidence",
            "trigger_type": "manual",
            "input_scope": json.dumps({"batch_id": batch_id, "remap": bool(remap),
                                       "role_template": (role_template or {}).get("code"),
                                       "item_ids": [i["id"] for i in items]},
                                      ensure_ascii=False),
            "model_provider": self.llm.config.provider,
            "model_name": self.llm.config.model,
            "prompt_template_id": template["id"],
            "status": "running",
            "started_at": now_iso(),
            "input_fragment_count": len(items),
        })
        self.store.commit()

        made, skipped, calls = 0, 0, []
        started = time.time()
        usage = {"input": 0, "output": 0, "total": 0, "cached_input": 0, "reasoning_output": 0}
        try:
            for start in range(0, len(items), batch_size):
                chunk = items[start:start + batch_size]
                scope["items"] = self._item_lines(chunk)
                messages = [
                    {"role": "system", "content": template["system_prompt"]},
                    {"role": "user", "content": render_prompt(
                        template["user_prompt_template"], scope)},
                ]
                reply = self._chat(messages, temperature, max_tokens)
                try:
                    data = parse_json_reply(reply.text)
                except LLMError as exc:
                    # 批变大后更容易被 length 截断：预算翻倍重试一次（与 extract 一致）
                    if exc.code != "parse_failed" or reply.finish_reason != "length":
                        raise
                    budget = min((max_tokens or self.llm.config.max_tokens) * 2, 65536)
                    reply = self._chat(messages, temperature, budget,
                                       feature="capability_map_retry")
                    data = parse_json_reply(reply.text)
                _accumulate_usage(usage, reply)
                calls.append({"batch": start // batch_size + 1, "items": len(chunk)})
                created, bad = self._proposals(job_id, batch_id, data, chunk, by_code,
                                               evidence_index=evidence_index,
                                               level_names=level_names)
                made += created
                skipped += bad
                # 每批提交一次：网关偶发 503 时已完成的部分不会丢
                self.store.commit()
            self.store.update("ai_job", job_id, {
                "status": "succeeded",
                "finished_at": now_iso(),
                "duration_ms": int((time.time() - started) * 1000),
                "token_usage": json.dumps(usage, ensure_ascii=False),
                "result_summary": "%s %d 条事项，生成 %d 条证据建议，跳过 %d 条不合格输出"
                                  % ("重标" if remap else "标注", len(items), made, skipped),
            })
            self.store.commit()
        except Exception as exc:  # 失败也要留下 job 记录
            self.store.update("ai_job", job_id, {
                "status": "failed",
                "finished_at": now_iso(),
                "duration_ms": int((time.time() - started) * 1000),
                "token_usage": json.dumps(usage, ensure_ascii=False),
                "error_code": getattr(exc, "code", None),
                "error_message": "%s: %s" % (type(exc).__name__, exc)[:500],
            })
            self.store.commit()
            raise
        return {"job_id": job_id, "batch_id": batch_id, "items": len(items), "remap": bool(remap),
                "template": (role_template or {}).get("tag"),
                "proposals": made, "skipped": skipped, "calls": calls}

    def _chat(self, messages, temperature, max_tokens, attempts=4, feature="capability_map"):
        """网关偶发 503/超时时重试；4xx 校验类错误直接抛出。"""
        delay = 5
        for attempt in range(1, attempts + 1):
            try:
                return self.llm.chat(messages, temperature=temperature,
                                     max_tokens=max_tokens, json_object=True,
                                     feature=feature)
            except LLMError as exc:
                text = str(exc)
                transient = ("503" in text or "502" in text or "overloaded" in text
                             or "timed out" in text or "Timeout" in text)
                if not transient or attempt == attempts:
                    raise
                time.sleep(delay)
                delay *= 2
        raise AssertionError("unreachable")

    def _proposals(self, job_id, batch_id, data, chunk, by_code, evidence_index=None,
                   level_names=None):
        by_id = {item["id"]: item for item in chunk}
        rows = data.get("evidence") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ExtractError("模型输出缺少 evidence 数组")
        made, bad = 0, 0
        seen = set()
        for row in rows:
            item = by_id.get(row.get("item_id"))
            capability = by_code.get(row.get("capability"))
            if not item or not capability:
                bad += 1
                continue
            if item["id"] in seen:
                bad += 1
                continue
            strength = strength_of_level(row.get("strength"), level_names)
            if strength is None:
                strength = strength_of_level(row.get("level"), level_names)
            if strength is None:
                bad += 1
                continue
            if row.get("evidence_type") not in EVIDENCE_TYPES:
                bad += 1
                continue
            quote = str(row.get("quote") or "").strip()
            haystack = "%s\n%s" % (item.get("title") or "", item.get("content") or "")
            if not quote or quote not in haystack or len(quote) > MAX_QUOTE:
                bad += 1
                continue
            statement = str(row.get("statement") or "").strip()
            if not statement:
                bad += 1
                continue
            seen.add(item["id"])
            existing = (evidence_index or {}).get(item["id"], {}).get(capability["code"])
            payload = {
                "capability_id": capability["id"],
                "evidence_type": row["evidence_type"],
                "target_type": "work_item",
                "target_id": item["id"],
                "statement": statement[:200],
                "occurred_at": item.get("occurred_at"),
                "strength": strength,
                "strength_basis": quote,
                "aspect_focus": capability["name"],
                "is_fact": 1,
            }
            self.store.insert("change_proposal", {
                "job_id": job_id,
                "batch_id": batch_id,
                "change_type": "update" if existing else "create",
                "target_entity_type": "capability_evidence",
                "target_entity_id": existing,
                "proposed_payload": json.dumps(payload, ensure_ascii=False),
                "diff_summary": "%s能力证据：%s · %s"
                                % ("调整" if existing else "新增", capability["name"],
                                   item.get("title") or ""),
                "reason": "AI 依据事项原文标注（%s）" % capability["code"],
                "status": "pending",
                "priority": 3,
            })
            made += 1
        return made, bad


# CLI/API 使用的别名，避免与模块名或循环导入混淆
seed_capabilities = seed
capability_rows = capabilities
capability_evidence = evidence
