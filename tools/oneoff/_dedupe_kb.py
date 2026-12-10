"""清掉 mcp_kb 里同一标题的重复资料：只保留最新那份。

audit_log 是只追加表（触发器禁改禁删），它用 entity_id 引用了资料，
所以重复资料不能物理删除——只能软删（写 deleted_at），查询时排除。
"""

import os
import sqlite3
import sys

DB = sys.argv[1] if len(sys.argv) > 1 else "data/growth.db"
APPLY = "--apply" in sys.argv

conn = sqlite3.connect(DB)
conn.execute("PRAGMA foreign_keys=ON")

dups = []
for title, n in conn.execute(
        "SELECT title, COUNT(*) FROM source_document WHERE source_channel='mcp_kb' "
        "AND deleted_at IS NULL GROUP BY title HAVING COUNT(*) > 1"):
    rows = conn.execute(
        "SELECT id FROM source_document WHERE title=? AND source_channel='mcp_kb' "
        "AND deleted_at IS NULL ORDER BY created_at DESC", (title,)).fetchall()
    for (doc_id,) in rows[1:]:
        dups.append((doc_id, title))

print("重复 %d 份，将软删 %d 份（每个标题保留最新）" % (len(set(d[1] for d in dups)), len(dups)))
if not APPLY:
    print("（预演；加 --apply 执行）")
    conn.close()
    sys.exit(0)

try:
    for doc_id, title in dups:
        conn.execute(
            "UPDATE source_document SET deleted_at=datetime('now') WHERE id=?", (doc_id,))
        conn.execute(
            "UPDATE source_fragment SET deleted_at=datetime('now') WHERE document_id=?", (doc_id,))
    conn.commit()
except Exception as exc:  # noqa: BLE001
    conn.rollback()
    print("✗ 失败已回滚：%s" % exc)
    raise

print("✓ 已软删 %d 份重复" % len(dups))
print("有效 mcp_kb:", conn.execute(
    "SELECT COUNT(*) FROM source_document WHERE source_channel='mcp_kb' "
    "AND deleted_at IS NULL").fetchone()[0])
print("唯一标题:", conn.execute(
    "SELECT COUNT(DISTINCT title) FROM source_document WHERE source_channel='mcp_kb' "
    "AND deleted_at IS NULL").fetchone()[0])
conn.close()
