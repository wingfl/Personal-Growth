"""清理旧数据。

审计日志是只追加表（触发器禁 UPDATE/DELETE），它引用了 change_proposal，
所以建议本身**不能物理删除**——那会破坏可追溯性。真正能安全清掉的是：

1. `job_posting` 及其下游（招聘样本，马上要重采覆盖）
2. `source_document` / `source_fragment` 中「不是来自 MCP 知识库」的旧导入
   （用户已明确：底层数据源改成 MCP 知识库）

用法：python tools/oneoff/_cleanup_stale.py [--db data/growth.db] [--apply]
"""

import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def counts(conn):
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return {
        "建议(全部)": q("SELECT COUNT(*) FROM change_proposal"),
        "招聘样本": q("SELECT COUNT(*) FROM job_posting"),
        "资料": q("SELECT COUNT(*) FROM source_document"),
        "片段": q("SELECT COUNT(*) FROM source_fragment"),
        "事项": q("SELECT COUNT(*) FROM work_item"),
        "审计": q("SELECT COUNT(*) FROM audit_log"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/growth.db")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--purge-docs", action="store_true",
                    help="连旧资料一起删（默认只删招聘样本）")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA foreign_keys=ON")

    print("=== 清理前 ===")
    for k, v in counts(conn).items():
        print("  %s: %d" % (k, v))

    if not args.apply:
        print("\n（预演，未改动；加 --apply 执行）")
        conn.close()
        return

    try:
        # 招聘样本：整表重采，先清空下游再删主表
        for tbl in ("job_requirement", "salary_benchmark", "market_snapshot"):
            n = conn.execute("DELETE FROM %s" % tbl).rowcount
            if n:
                print("  删 %s: %d 行" % (tbl, n))
        n = conn.execute("DELETE FROM job_posting").rowcount
        print("  删 job_posting: %d 行" % n)

        if args.purge_docs:
            # 旧资料：只删非 mcp_kb 来源的，MCP 知识库导入的保留
            old = [r[0] for r in conn.execute(
                "SELECT id FROM source_document WHERE source_channel != 'mcp_kb' "
                "OR source_channel IS NULL")]
            print("  旧资料（非 mcp_kb）: %d 份" % len(old))
            for doc in old:
                frags = [r[0] for r in conn.execute(
                    "SELECT id FROM source_fragment WHERE document_id=?", (doc,))]
                for frag in frags:
                    conn.execute("DELETE FROM provenance_link WHERE fragment_id=?", (frag,))
                    conn.execute("DELETE FROM proposal_evidence WHERE fragment_id=?", (frag,))
                conn.execute("DELETE FROM source_fragment WHERE document_id=?", (doc,))
                conn.execute("DELETE FROM source_document WHERE id=?", (doc,))

        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print("✗ 失败，已回滚：%s" % exc)
        raise

    print("\n=== 清理后 ===")
    for k, v in counts(conn).items():
        print("  %s: %d" % (k, v))
    conn.close()


if __name__ == "__main__":
    main()
