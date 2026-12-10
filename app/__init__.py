# -*- coding: utf-8 -*-
"""个人成长档案系统 —— 实现包。

当前进度（对应需求第 7 章实施顺序）：
  1. 核心数据模型                ✅ schema/model.json + schema/schema.sql（51 实体 / 1046 字段 / 58 枚举）
  2. 原始资料存储与来源追溯      ✅ app/importers.py（含 .zip、飞书导出包）
  3. 项目 / 系统 / 模块 / 事项档案 ✅ app/archive.py
  4. AI 提取、匹配、归并、审核    ✅ app/llm.py + app/extract.py（真实模型，AI 只提建议）
 界面                          ✅ app/web.py + web/（本地 Web UI，React + Vite + ECharts；含首次向导）
 目标                          ✅ growth_goal 实体 + `goal` / `profile` 命令（可跟踪，不冒充工作目标）
  5. 能力词典与能力证据模型       ✅ app/capability.py + 「能力画像」页（证据须带原文，确认后才计入）
  6. 个人特征画像                ⬜
  7. 成长曲线与阶段分析          ⬜
  8. 成果案例与材料生成          ⬜
  9. API / MCP / CLI 接入        ✅ CLI + HTTP API + MCP Server（18 工具：10 读 + 8 写）+ 一键连接 agent
 10. 备份迁移与安全验证          ✅ 备份与校验、迁移导出（app/backup.py、app/portable.py）；访问控制（app/auth.py）与服务器部署（deploy/）

横切：app/logging.py（统一日志）、app/backup.py（备份与校验）、app/feishu*.py（飞书只读接入与同步）、
app/config.py（单一配置来源）+ app/secrets.py（密钥进系统钥匙串）；
界面：app/web.py（标准库 HTTP 服务，读 API + 少量同源写接口）+ web/（前端工程，构建到 web/dist）。
工程文档见 docs/；代码索引见 docs/代码索引.md（生成物，机器索引在 .index/index.json）。
"""
__version__ = "1.0.0"

__all__ = [
    "agent_link",
    "ai_insight",
    "analysis_ai",
    "analysis_template",
    "archive",
    "auth",
    "backup",
    "capability",
    "cli",
    "config",
    "extract",
    "feishu",
    "feishu_auth",
    "feishu_import",
    "ids",
    "importers",
    "llm",
    "logging",
    "market",
    "mcp",
    "mcp_client",
    "mcp_tools",
    "model_meta",
    "pathing",
    "portable",
    "projects",
    "role_template",
    "roles",
    "runtime",
    "secrets",
    "store",
    "web",
    "websearch",
]
