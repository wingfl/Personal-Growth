# -*- coding: utf-8 -*-
"""岗位模板命令行：生成（generate）、体检（check）、比对（diff）（WP4）。

    python tools/role_template.py check roles/ai-application-pm.json
    python tools/role_template.py generate "AI 产品经理" --save
    python tools/role_template.py diff roles/a.json roles/b.json
    python tools/role_template.py list

体检是三道：schema、JD 覆盖、历史覆盖。任何一道不过，退出码非 0——
这样接进闸门或 CI 时不会「看起来通过」。

`generate` 默认只打印不落盘；加 `--save` 才写 `roles/<code>.json`（先备份旧文件）。
有模型配置时用模型起草，没有就按语料出确定性草稿（`draft: true`）。
"""
import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import role_template as rt
from app.store import ROOT, Store

DEFAULT_DB = os.path.join(ROOT, "data", "growth.db")


def _store(args):
    db_path = args.db or DEFAULT_DB
    if not os.path.exists(db_path):
        raise SystemExit("找不到数据库：%s" % db_path)
    return Store(db_path)


def _llm(args):
    """--no-llm 明确用草稿；默认尝试用模型，拿不到配置就退回草稿。"""
    if args.no_llm:
        return None
    try:
        from app.llm import LLMClient
        return LLMClient()
    except Exception as exc:  # 没有配置不该阻断生成
        print("（没有可用的模型配置，改用语料草稿：%s）" % exc)
        return None


def cmd_check(args):
    store = _store(args)
    try:
        report = rt.check(store, args.template, args.dir)
    finally:
        store.close()
    print(rt.render(report))
    if args.json:
        import json
        print()
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_generate(args):
    store = _store(args)
    try:
        codes = [code.strip() for code in (args.codes or "").split(",") if code.strip()] or None
        save_to = args.dir if args.save else False
        if args.save and not save_to:
            save_to = None
        result = None
        try:
            result = rt.generate(store, args.tag, llm=_llm(args), capability_codes=codes,
                                 save_to=save_to, max_tokens=args.max_tokens)
        except rt.TemplateError as exc:
            print("生成失败：%s" % exc)
            return 1
        template = result["template"]
        path = result.get("path")
        if path:
            backup = path + ".bak"
            if args.backup and os.path.exists(path):
                shutil.copy2(path, backup)
                print("已备份旧模板：%s" % os.path.basename(backup))
        print("模板 code：%s（起草者：%s）" % (template.get("code"), result.get("drafted_by")))
        print("能力项：%d｜活动：%d｜权重和：%.3f" % (
            len(template.get("competencies") or []),
            len(template.get("activities") or []),
            sum((template.get("scoring") or {}).get("weights", {}).values())))
        problems = result.get("problems") or rt.validate(template)
        if problems:
            print("仍存在问题：%s" % "；".join(problems[:5]))
        if path:
            print("已写入：%s" % os.path.relpath(path, ROOT))
        else:
            print("（未落盘；加 --save 写入 roles/）")
        return 0 if not problems else 1
    finally:
        store.close()


def cmd_diff(args):
    try:
        result = rt.diff(args.left, args.right,
                         os.path.basename(str(args.left)), os.path.basename(str(args.right)))
    except rt.TemplateError as exc:
        print("比对失败：%s" % exc)
        return 1
    print(rt.render_diff(result))
    return 0


def cmd_list(args):
    rows = rt.templates(args.dir)
    if not rows:
        print("还没有模板。生成一份：python tools/role_template.py generate \"AI 产品经理\" --save")
        return 0
    print("%-28s %-10s %-8s %6s %6s" % ("文件", "code", "版本", "能力", "活动"))
    for row in rows:
        print("%-28s %-10s %-8s %6d %6d" % (row["file"], row["code"], row["version"],
                                            row["competencies"], row["activities"]))
    return 0


def cmd_taxonomy(args):
    data = rt.taxonomy(args.name)
    if not data:
        print("没有这个语料：roles/_taxonomy/%s.json" % args.name)
        return 1
    import json
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="role_template", description="岗位模板：生成 / 体检 / 比对")
    parser.add_argument("--db", default=None, help="数据库路径（默认 data/growth.db）")
    parser.add_argument("--dir", default=None, help="模板目录（默认 roles/）")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="三道体检：schema / JD 覆盖 / 历史覆盖")
    check.add_argument("template", help="模板文件名或路径，如 ai-application-pm")
    check.add_argument("--json", action="store_true", help="额外输出机器可读结果")
    check.set_defaults(func=cmd_check)

    generate = sub.add_parser("generate", help="按岗位标签生成模板")
    generate.add_argument("tag", help="岗位标签，如「AI 产品经理」")
    generate.add_argument("--codes", default=None, help="逗号分隔的能力 code（默认全部）")
    generate.add_argument("--save", action="store_true", help="写入 roles/<code>.json")
    generate.add_argument("--backup", action="store_true", help="覆盖前备份为 .bak")
    generate.add_argument("--no-llm", action="store_true", help="只用语料草稿，不调模型")
    generate.add_argument("--max-tokens", type=int, default=8192)
    generate.set_defaults(func=cmd_generate)

    diff = sub.add_parser("diff", help="比对两份模板")
    diff.add_argument("left")
    diff.add_argument("right")
    diff.set_defaults(func=cmd_diff)

    listing = sub.add_parser("list", help="列出已有模板")
    listing.set_defaults(func=cmd_list)

    taxonomy = sub.add_parser("taxonomy", help="打印一份离线语料")
    taxonomy.add_argument("name", help="onet / sfia / mehta / aipm")
    taxonomy.set_defaults(func=cmd_taxonomy)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
