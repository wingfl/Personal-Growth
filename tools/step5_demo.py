#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""第 5 步演示：给演示库补齐场景 + 能力证据 + 市场样本，让分析报告能演示五块结论。

- 幂等：按名称 / 编码 / external_id 查找，已存在则跳过，可重复执行。
- 证据指向 step3_demo.sh 已录入的真实 work_item / project（按标题匹配拿 id），
  因此必须在 step3 之后运行；step3_demo.sh 末尾会自动调用本脚本。
- 全部数据标注「示例」，只用于功能演示，不进入真实档案。

用法：python tools/step5_demo.py [db_path]    默认 data/demo.db
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import capability as capability_module  # noqa: E402
from app.analysis import run as analyze  # noqa: E402
from app.store import Store  # noqa: E402

DB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "demo.db")
NOW = "2026-11-27T00:00:00Z"


def ensure(store, entity, where, values):
    row = store.find_one(entity, **where)
    if row:
        return row["id"], False
    rid = store.insert(entity, values)
    return rid, True


def main():
    store = Store(DB)
    made = []

    # 1. 能力词典（幂等）
    new_cat, new_cap = capability_module.seed(store)
    made.append("能力词典 +%d 分类 / +%d 能力" % (new_cat, new_cap))

    # 2. 场景：本人档案 / 目标岗位 / 任职 / 薪资基准 / 年度目标
    ensure(store, "user_profile", {"display_name": "示例用户"}, {
        "display_name": "示例用户",
        "current_title": "产品经理",
        "current_company": "示例科技公司",
        "work_start_date": "2019-01-01",
        "industry": "互联网",
        "location_city": "杭州",
        "years_of_experience": 5,
        "current_salary": 18000,
        "expected_salary": 25000,
        "target_position": "AI 产品经理",
        "summary": "示例数据：负责数据平台产品，主导指标口径与校验规则落地，目标转向 AI 产品经理。",
        "origin": "user",
    })
    ensure(store, "target_role", {"name": "AI 产品经理"}, {
        "name": "AI 产品经理",
        "role_family": "product",
        "city": "杭州",
        "keywords": json.dumps(["产品经理", "AI", "数据"], ensure_ascii=False),
        "is_primary": 1,
        "is_active": 1,
        "origin": "user",
    })
    ensure(store, "work_history", {"company": "示例科技公司", "title": "产品经理"}, {
        "company": "示例科技公司",
        "title": "产品经理",
        "city": "杭州",
        "start_date": "2019-01-01",
        "is_current": 1,
        "summary": "示例数据：数据平台产品线，从口径梳理到校验规则落地。",
        "origin": "user",
    })
    ensure(store, "salary_benchmark", {
        "role_name": "产品经理", "city": "杭州", "source": "示例数据",
    }, {
        "role_name": "产品经理",
        "role_family": "product",
        "city": "杭州",
        "p25": 15000, "p50": 22000, "p75": 29000,
        "currency": "CNY", "period": "month",
        "source": "示例数据", "as_of": "2026-06-01",
        "note": "示例数据，仅用于演示；不代表真实市场。",
    })
    ensure(store, "growth_goal", {"name": "补齐 AI 产品领域知识"}, {
        "name": "补齐 AI 产品领域知识",
        "goal_type": "capability",
        "status": "active",
        "start_date": "2026-01-01",
        "progress_percent": 40,
        "success_criteria": "完成一个 AI 产品专项并沉淀可讲的证据",
        "description": "示例数据：从数据平台产品转向 AI 产品的能力补齐目标。",
        "origin": "user",
    })

    # 3. 市场样本：杭州、互联网/软件、产品经理类，覆盖低/中/高三档，
    #    JD 里带能力关键词，让「差在哪」「凭什么」「下一步」都有内容。
    samples = [
        ("AI产品经理", 15000, 22000, "负责AI产品规划，大模型应用落地；用户调研、竞品分析，输出PRD，推动跨团队协作与上线验收"),
        ("数据产品经理", 18000, 30000, "负责数据平台建设，指标体系与数据分析，埋点方案，SQL 与报表，编写需求文档"),
        ("产品经理", 12000, 18000, "负责后台系统产品，需求分析、原型设计，跟进排期与测试验收"),
        ("高级产品经理", 25000, 38000, "负责SaaS平台产品战略，行业解决方案，用户研究，跨部门协同，方法论沉淀与对外汇报"),
        ("产品经理（B端）", 20000, 28000, "负责B端系统，流程设计与需求文档，质量控制与风险管控，推动交付"),
        ("产品专家", 30000, 45000, "负责增长与商业化，数据驱动、指标拆解，团队管理与对外演讲汇报"),
        ("产品经理", 10000, 15000, "负责小程序产品，竞品分析、用户访谈与功能验收"),
        ("AI产品经理", 22000, 35000, "负责智能问答产品，LLM 应用与 Prompt 设计，效果评估，跨团队协作与质量验收"),
    ]
    for idx, (title, lo, hi, jd) in enumerate(samples, 1):
        ensure(store, "job_posting", {"external_id": "demo-%02d" % idx}, {
            "platform": "51job",
            "external_id": "demo-%02d" % idx,
            "title": title,
            "company": "示例企业%02d" % idx,
            "city": "杭州",
            "salary_min": lo, "salary_max": hi, "salary_months": 12,
            "salary_text": "%d-%d元/月" % (lo, hi),
            "industry": "互联网",
            "tags": json.dumps(["示例", "产品经理"], ensure_ascii=False),
            "jd_text": "示例数据：" + jd,
            "keyword": "产品经理",
            "role_family": "product",
            "fetched_at": NOW,
        })

    # 4. 证据：指向 step3 已录入的 work_item / project；按标题关键词匹配能力。
    caps = {row["code"]: row["id"] for row in store.list("capability", limit=200)}
    items = store.list("work_item", limit=200)
    projects = store.list("project", limit=200)

    def item_of(kw):
        return next((r for r in items if kw in (r.get("title") or "")), None)

    plan = [
        ("PU3", "完成客户数据平台指标口径梳理", "responsibility", 4,
         "示例：主导 12 个核心指标口径梳理，把业务问题拆成可度量的指标定义"),
        ("CO1", "与业务方确认 3 个争议口径", "contribution", 3,
         "示例：组织业务方对齐 3 个争议口径，推动多方达成一致"),
        ("DQ2", "修复数据质量校验规则 2 处误报", "performance", 3,
         "示例：修复 2 处校验规则误报，规则上线后误报清零"),
        ("CG2", "复盘平台建设经验", "contribution", 3,
         "示例：复盘平台建设经验，沉淀可复用的口径梳理方法"),
        ("CO1", "梳理指标口径争议", "responsibility", 2,
         "示例：持续跟进指标口径争议，协调业务与数据团队"),
        ("PU3", "客户数据平台建设", "performance", 4,
         "示例：覆盖 12 个核心指标的定义与口径说明，可直接对外讲"),
        ("PU1", "完成客户数据平台指标口径梳理", "complexity", 3,
         "示例：从业务方真实诉求出发梳理指标，形成用户视角的口径说明"),
        ("PU2", "客户数据平台建设", "responsibility", 4,
         "示例：设计指标口径模块与校验规则方案，主导产品设计到落地"),
        ("DQ1", "客户数据平台建设", "contribution", 4,
         "示例：主导数据平台项目推进，从口径梳理到规则上线全程负责"),
        ("CG1", "客户数据平台建设", "complexity", 3,
         "示例：沉淀数据平台领域知识，把口径争议转化为标准化的指标定义"),
    ]
    ev_count = 0
    for code, kw, ev_type, strength, statement in plan:
        cap_id = caps.get(code)
        if not cap_id:
            continue
        target = item_of(kw)
        target_type = "work_item"
        if target is None:
            target = next((p for p in projects if kw in (p.get("name") or "")), None)
            target_type = "project"
        if target is None:
            continue
        rid, created = ensure(store, "capability_evidence", {
            "capability_id": cap_id, "target_type": target_type,
            "target_id": target["id"], "evidence_type": ev_type,
        }, {
            "capability_id": cap_id,
            "evidence_type": ev_type,
            "target_type": target_type,
            "target_id": target["id"],
            "statement": statement,
            "occurred_at": (target.get("date") or target.get("start_date") or "2024-03-01")[:10],
            "strength": strength,
            "strength_basis": "示例数据",
            "is_fact": 1,
            "review_status": "confirmed",
            "origin": "user",
        })
        ev_count += int(created)
    made.append("能力证据 +%d 条（共 %d 条）" % (ev_count, len(store.list("capability_evidence", limit=5000))))

    store.commit()
    store.close()

    # 5. 自检：五块结论都要有内容
    payload = analyze(Store(DB))
    check = {
        "位置": payload["position"]["verdict"],
        "差距条数": len(payload["gaps"]),
        "优势条数": len(payload["strengths"]),
        "月度条数": len(payload["timeline"]["months"]),
        "建议条数": len(payload["next_steps"]),
        "匹配度": payload["position"]["match"],
        "证据总数": payload["coverage"]["evidence"],
        "市场样本": payload["coverage"]["postings"],
    }
    print("演示库已更新：%s" % DB)
    for line in made:
        print("  " + line)
    print("分析自检：" + json.dumps(check, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
