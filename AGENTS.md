# AGENTS.md — 项目地图与工作约定

个人成长档案系统（Personal Growth OS）：把周报/月报/项目资料沉淀成可检索、可分析的个人经历库，提炼能力证据，并与就业市场数据对照。单机、单用户、本地优先。

## 快速开始

```bat
启动个人成长档案.cmd        :: 检查 Python、构建前端（首次）、开浏览器
```

```bash
python -m app.web --port 0 --token dev   # 界面（--port 0 随机端口，避免旧进程占位）
python -m app.cli overview               # 终端总览
python -m app.cli analyze --save         # 分析报告（五块结论），--save 落快照
python -m app.mcp                        # 给外部 agent 的 MCP Server（stdio，18 工具：10 读 + 8 写）
python -m app.cli auth status            # 访问控制：口令与 API 令牌（放服务器上时先跑）
python tools\check_all.py               # 质量闸门（9 步）
python tools\role_template.py check "AI 产品经理"   # 岗位模板三道体检
```

`--db` 是全局参数，必须放在子命令之前。

## 目录

| 路径 | 作用 |
|---|---|
| `app/` | 后端：store / extract / llm / capability / market / projects / roles / role_template / analysis / runtime / config / secrets / auth / agent_link / web / cli / mcp |
| `schema/model.core.json` | **数据模型唯一来源** |
| `web/` | React + Vite + ECharts；分析报告（`/`）+ 数据页：总览/档案/能力画像/市场定位 |
| `collector/` | 招聘采集器（Node + puppeteer-core） |
| `docs/` | 架构、模块接口、开发规范、UI 规范、技术架构、实施计划、部署与运维、交接 |
| `deploy/` | 服务器部署：Dockerfile、compose、Caddyfile、环境变量样例、上线说明 |
| `tools/` | `build_model.py`、`check_all.py`、`index_code.py`、`migrate_db.py`、`launch_ui.py`、`audit_llm.py`、`verify_ui.mjs`、`role_template.py` |
| `tests/` | `unittest`，step1…step7 + runtime/mcp/config/role_template/capability_template/agent_link/llm_retry/auth |

## 约定

1. 改模型只改 `schema/model.core.json`，再 `python tools/build_model.py`，再 `python tools/migrate_db.py --all`。
2. 实体名中文（`项目`）、表名英文（`project`）；`store.fields(entity)` 返回中文字段定义。
3. 写库后显式 `store.commit()`；`close()` 不提交。
4. `app/` 禁止第三方依赖（`tests/test_engineering.py` 会查）。
5. Web 不写档案事实：写接口只有四类——场景（身份/目标岗位/履历）、模型服务、agent 投稿（落 `pending` 建议，含 `POST /api/documents/<id>/extract` 触发提取）、连接 agent（改本机 agent 配置）；全部走 `Handler._write` 校验 Origin，默认监听 127.0.0.1。审核建议（确认/驳回）、批量确认与 `--set` 补字段仍走 CLI。放到服务器上时（`deploy/`）启用口令登录（`app/auth.py`）+ API 令牌，MCP 只多 `documents_list` / `document_extract`，确认仍在服务器命令行。
6. 界面只用 `index.css` token 与 `components/ui/*`；文案与密度按 `docs/UI设计规范.md`（一屏一问、主数唯一、不写解释性小字）。
7. 数据可追溯：AI 建议带 `quote`/`target_id`，确认后落库；按岗位环节补全的证据标 `fact_basis`。
8. 提交前 `python tools/check_all.py` + `python tools/index_code.py build --changed`。

## 默认工作模式

**默认（用户没说「讨论」）就按这四条做，不用逐条提醒：**

1. **一次做完**：收到需求直接做到可交付，批量执行（读→改→建→验合成尽量少的调用），不中途提问、不逐步汇报；只有真实阻塞（缺信息、权限冲突、需要用户决策）才停。
2. **不解释**：只给结论、改动清单、验证结果。不写「为什么这么改」「原来是什么」的长段落，不贴长日志、不贴截图。用户说「讨论」「方案」「为什么」时才展开理由与取舍。
3. **输出取窗口**：grep 先列文件、读文件限制行数、测试只贴失败行、长任务日志重定向到 `data/logs/` 后只看 tail。
4. **验证用断言**：`node tools/verify_ui.mjs <base>` 每页输出一行（canvas 数 / console 错误 / 关键文本），不截图看图；后端用 `python -m app.cli` 或 `tests` 断言。

收尾必做：更新 `docs/交接-<日期>.md`（新会话从它接手）+ 索引 + 闸门。

## 文档索引

| 想知道什么 | 看哪里 |
|---|---|
| 上一个会话做到哪、下一步 | `docs/交接-2026-12-10.md`（每份交接顶部有「工作包状态一览」） |
| 分层、数据流、为什么这么设计 | `docs/系统架构.md` |
| 模块函数与行号、CLI/API 清单 | `docs/模块与接口.md` |
| 编码、测试、长任务纪律 | `docs/开发规范.md` |
| 界面文案与自检 | `docs/UI设计规范.md` |
| 最终形态、桌面壳、MCP、配置安全 | `docs/技术架构.md` |
| 施工顺序与验收 | `docs/实施计划.md` |
| 怎么用（安装/导入/审核/看报告/连 agent） | `docs/用户手册.md` |
| 报错、日志、诊断包 | `docs/排障.md` |
| 放到服务器上跑（已上线：`http://110.42.250.139/`） | `docs/交接-2026-12-10.md` §1、`deploy/README.md` |
| AI 用量与 429 归因 | `docs/AI用量审计-2026-12-01.md` |
| 代码索引 | `docs/代码索引.md` |

## 环境坑

- `启动个人成长档案.cmd` 必须 GBK + CRLF，存 UTF-8 会闪退。
- Windows 上带 `SO_REUSEADDR` 的 bind 在端口已被监听时也会成功 → 判断端口占用要用 connect，不能只看 bind。
- SQLite 连接不能跨线程；`app/web.py` 用 `threading.local()`。
- 库里读出的 JSON 字段是字符串，更新前先 `json.loads`。
- 51job 的 WAF 会话易失效：复用 page、限速、失败即停。
