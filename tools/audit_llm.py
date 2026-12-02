# -*- coding: utf-8 -*-
"""用量审计：量出「一次操作真正发给模型的提示词有多大」。

不猜 token，直接拿真实提示词发一次短请求（max_tokens 很小），
读网关返回的 prompt_tokens —— 这就是真实输入成本。
只读库、不写档案、不产生建议。

用法：
    python tools/audit_llm.py                 # 量 extract + capability 两类提示词
    python tools/audit_llm.py --document <id> # 指定资料
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.capability import CapabilityMapper
from app.extract import Extraction
from app.projects import ProjectCurator
from app.llm import LLMClient, resolve_config
from app.store import Store

SHORT = 32  # 只要 prompt_tokens，不要正文


def measure(client, messages, feature):
    reply = client.chat(messages, max_tokens=SHORT, feature=feature)
    usage = reply.usage_summary()
    chars = sum(len(str(m.get("content") or "")) for m in messages)
    system_chars = sum(len(str(m.get("content") or "")) for m in messages
                       if m.get("role") == "system")
    return {
        "feature": feature,
        "prompt_tokens": usage.get("input"),
        "completion_tokens": usage.get("output"),
        "prompt_chars": chars,
        "system_chars": system_chars,
        "chars_per_token": round(chars / usage["input"], 2) if usage.get("input") else None,
        "finish_reason": reply.finish_reason,
    }


def pick_document(store, document_id=None):
    if document_id:
        return document_id
    rows = store.list("source_document", limit=200, order_by="created_at DESC")
    scored = []
    for row in rows:
        fragments = store.list("source_fragment", {"document_id": row["id"]}, limit=2000)
        if fragments:
            scored.append((len(fragments), row["id"], row.get("name")))
    scored.sort()
    if not scored:
        raise SystemExit("库里没有带片段的资料")
    return scored[0][1]


def main():
    parser = argparse.ArgumentParser(description="量模型提示词的真实 token")
    parser.add_argument("--db", default=os.path.join("data", "growth.db"))
    parser.add_argument("--document", help="资料 ID；默认取片段最少的一份")
    parser.add_argument("--items", type=int, default=25, help="capability map 每批事项数")
    args = parser.parse_args()

    store = Store(args.db)
    client = LLMClient(resolve_config())
    report = []

    doc_id = pick_document(store, args.document)
    doc = store.get("source_document", doc_id)
    extract = Extraction(store, client)
    dry = extract.run(doc_id, dry_run=True)
    report.append({
        "kind": "extract",
        "document": {"id": doc_id, "name": doc.get("name")},
        "fragments": len(dry["messages"]) and dry["coverage"]["total"],
        "rendered": measure(client, dry["messages"], "audit-extract"),
    })

    mapper = CapabilityMapper(store, client)
    cap_dry = mapper.run(limit=args.items, batch_size=args.items, dry_run=True)
    report.append({
        "kind": "capability_map",
        "items": cap_dry.get("items"),
        "rendered": measure(client, cap_dry["messages"], "audit-capability"),
    })

    projects = store.list("project", limit=50, order_by="created_at DESC")
    curator = ProjectCurator(store, client)
    for project in projects:
        messages = curator.messages(project)
        if len(messages[1]["content"]) > 2:
            report.append({
                "kind": "project_intro",
                "project": project.get("name"),
                "rendered": measure(client, messages, "audit-project"),
            })
            break

    print(json.dumps(report, ensure_ascii=False, indent=2))
    store.close()


if __name__ == "__main__":
    main()
