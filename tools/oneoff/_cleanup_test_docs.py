"""清理服务器上验证时留下的测试资料（只删标题含「验证」或「链路」的资料）。

一次性脚本：先打印将删什么，带 --apply 才真删。
"""

import sqlite3
import sys

DB = "/data/home/data/growth.db"
APPLY = "--apply" in sys.argv

conn = sqlite3.connect(DB)
conn.execute("PRAGMA foreign_keys=ON")

docs = [r[0] for r in conn.execute(
    "SELECT id FROM source_document WHERE title LIKE '%验证%' OR title LIKE '%链路%'")]
print("待删资料:", len(docs))

frags, props, jobs = [], [], []
for doc in docs:
    frags += [r[0] for r in conn.execute(
        "SELECT id FROM source_fragment WHERE document_id=?", (doc,))]
if frags:
    marks = ",".join("?" * len(frags))
    props = [r[0] for r in conn.execute(
        "SELECT DISTINCT proposal_id FROM proposal_evidence WHERE fragment_id IN (%s)" % marks,
        frags)]
    jobs = [r[0] for r in conn.execute(
        "SELECT id FROM ai_job WHERE input_scope LIKE ?",
        ('%' + '"document_id": "' + docs[0] + '"' + '%',))] if docs else []

print("片段 %d｜建议 %d｜作业 %d" % (len(frags), len(props), len(jobs)))

if not APPLY:
    print("（预演，未改动；加 --apply 执行）")
    conn.rollback()
    sys.exit(0)

try:
    for pid in props:
        conn.execute("DELETE FROM proposal_evidence WHERE proposal_id=?", (pid,))
        conn.execute("DELETE FROM change_proposal WHERE id=?", (pid,))
    for fid in frags:
        conn.execute("DELETE FROM proposal_evidence WHERE fragment_id=?", (fid,))
        conn.execute("DELETE FROM provenance_link WHERE fragment_id=?", (fid,))
        conn.execute("DELETE FROM source_fragment WHERE id=?", (fid,))
    for doc in docs:
        conn.execute("DELETE FROM source_document WHERE id=?", (doc,))
    conn.commit()
    print("✓ 已删除")
except Exception as exc:  # noqa: BLE001
    conn.rollback()
    print("✗ 失败，已回滚：%s" % exc)
    raise

print("剩余资料:", conn.execute("SELECT COUNT(*) FROM source_document").fetchone()[0])
print("剩余建议:", conn.execute("SELECT COUNT(*) FROM change_proposal").fetchone()[0])
conn.close()
