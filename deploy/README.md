# 放到服务器上跑（Docker Compose + Caddy 自动 HTTPS）

面向「腾讯云轻量 / 任意 Linux 云主机 + 一个域名」的部署。系统仍然是单用户、单库：
一个容器跑应用，一个容器做 HTTPS 反向代理，数据都在一个卷里。

> 本机开发与原来的双击启动方式完全不受影响：不设 `--host 0.0.0.0`、不设口令时，
> 行为与以前一致（只监听 127.0.0.1、不登录）。

## 1 前置条件

| 项 | 要求 |
| --- | --- |
| 服务器 | 2 核 2G 起；Ubuntu 24.04 实测可用；已装 Docker 与 Compose 插件 |
| 域名 | 一个 A 记录指向服务器公网 IP（Caddy 要用它申请证书） |
| 端口 | 放行 80 与 443；**不要**对公网放行 8765 |
| 数据 | 旧库用 `python -m app.cli portable export 旧库.zip` 导出后导入（见 §6） |

## 2 首次部署

```bash
# 1) 服务器上取代码
git clone https://github.com/wingfl/Personal-Growth.git growth && cd growth

# 2) 配置域名与环境变量
cd deploy
cp .env.example .env
vi .env            # 填 GROWTH_DOMAIN 与 GROWTH_PUBLIC_ORIGIN

# 3) 构建并起服务（第一次会装依赖 + 构建前端，约 3–5 分钟）
docker compose up -d --build

# 4) 设访问口令（必须；不设的话界面拒绝登录）
docker compose exec web python -m app.cli auth password --password '换成你的长口令'

# 5) 建库（卷里第一次是空的）
docker compose exec web python -m app.cli init
docker compose exec web python -m app.cli ai seed     # 提示词模板进库

# 6) 浏览器打开 https://你的域名，用第 4 步的口令登录
```

`docker compose ps` 里两个容器都应是 `healthy` / `running`；证书第一次申请约 10–30 秒。

## 3 让 agent（DSH / Claude Code / Codex）通过 MCP 投稿周报

MCP Server 仍然跑在**你自己的电脑**上，通过 HTTPS 连服务器上的接口，不需要把 agent 装到服务器。

```bash
# 1) 在服务器上发一个 API 令牌（明文只显示一次）
docker compose exec web python -m app.cli auth token create --name dsh

# 2) 本机设置环境变量（Windows PowerShell 用 $env:，macOS/Linux 用 export）
export GROWTH_BASE_URL="https://你的域名"
export GROWTH_TOKEN="gsk_粘贴刚才那串"   # 只存在本机环境变量里，不要提交

# 3) 本机验证 MCP 能连上
python -m app.mcp      # 走 stdio；agent 侧按 docs/技术架构.md 4.4 的片段配置
```

agent 侧能用的写工具只有三类，且都不会直接改档案：

| 工具 | 作用 |
| --- | --- |
| `document_import` | 把周报正文（或本机文件路径）投稿进资料库，返回 `document_id` |
| `documents_list` | 列出已导入资料，拿 `document_id` 与片段数 |
| `document_extract` | 对一份资料跑 AI 提取，产出 pending 建议 |

确认入库仍然在服务器上做（这是「AI 只提建议、人确认」的约定）：

```bash
docker compose exec web python -m app.cli ai proposals
docker compose exec web python -m app.cli ai confirm <建议ID>
```

## 4 日常运维

```bash
cd deploy

docker compose ps                       # 状态
docker compose logs -f --tail=100 web   # 应用日志（stderr，只有 5xx 与启动提示）
docker compose logs -f --tail=100 caddy # 证书与访问日志
docker compose restart web              # 改完代码/环境变量后
docker compose up -d --build            # 拉新代码后重建
docker compose exec web python -m app.cli auth status   # 口令与令牌状态
```

数据在命名卷 `deploy_growth-data` 里（`/data/home`：`data/growth.db`、`data/attachments/`、
`auth.json`、`config.json`）。看路径：

```bash
docker volume inspect deploy_growth-data
```

## 5 备份与恢复

```bash
cd deploy

# 备份：数据库热备 + 附件，落进容器的 /data/backup，再拷出来
docker compose exec web python -m app.cli backup create --out /data/backup
docker compose cp web:/data/backup ./backup-$(date +%Y%m%d)

# 或者整卷打包（最省事，含鉴权文件与配置）
docker run --rm -v deploy_growth-data:/data -v "$PWD":/out alpine \
  tar czf /out/growth-data-$(date +%Y%m%d).tgz -C /data .
```

恢复：停服务 → 覆盖 `/data/home/data/` 与 `auth.json` → 起服务 → `backup verify` 抽查。

## 6 把本机数据搬到服务器

```bash
# 本机：整库导出（含数据，不含鉴权文件）
python -m app.cli --db data/growth.db portable export growth-迁移.zip

# 传到服务器后导入
scp growth-迁移.zip user@服务器:/tmp/
docker compose cp /tmp/growth-迁移.zip web:/tmp/
docker compose exec web python -m app.cli portable import /tmp/growth-迁移.zip --force
```

## 7 安全清单（上线前逐条确认）

- [ ] `deploy/.env` 里是真实域名，且 `GROWTH_PUBLIC_ORIGIN` 与之一致（否则写接口会 403）
- [ ] 已设访问口令（`auth status` 显示「已设置」），口令至少 16 位、不复用别处
- [ ] 8765 端口没有对公网开放（`docker compose` 里绑的是 `127.0.0.1:8765`）
- [ ] 服务器防火墙只放行 22 / 80 / 443
- [ ] API 令牌一人一个、按用途命名；不用了就 `auth token revoke --id <id>`
- [ ] 备份目录不进版本库、不放到公开对象存储
- [ ] 数据库是明文 SQLite：磁盘加密（云厂商默认盘加密即可）与访问控制是唯一防线
- [ ] 模型密钥只填在 `.env` 或界面里；不要把 `GROWTH_LLM_API_KEY` 写进仓库

## 8 在本机那台腾讯云服务器上的实测（2026-12-09）

实测环境：腾讯云轻量 `110.42.250.139`，Ubuntu 26.04 LTS，4 核 3.7G，磁盘 39G（用 38%）。
上面已跑 AnythingLLM（3001）、MCP 桥（4001）、nginx（80 / 4010）。

**结论：镜像能构建、容器能跑、登录能过，应用本身占 20 MB 内存；但公网 HTTPS 还差一步——
443 没放行。**

| 项 | 实测 | 影响 |
| --- | --- | --- |
| Docker / Compose | 29.10.1 / v5.8.1，已配腾讯云镜像加速 | `python:3.12-slim` 能拉，npm registry 通 |
| 镜像构建 | 约 2 分钟，产物 **192 MB** | 可接受；比 AnythingLLM 的 5.15 GB 小两个数量级 |
| 容器运行 | `Up (healthy)`，**20 MB / 3.6 GB**，CPU 0.01% | 与 AnythingLLM（1.15 GB）共存无压力 |
| 数据库 + 附件 | 空卷首次启动自动建库（53 表）+ 提示词进库 | 见下方「首次启动」 |
| 80 端口 | **已被 nginx 占用**（默认站 + 4010 的 MCP 反代） | Caddy 抢不到 80，见下方「端口冲突」 |
| 443 端口 | **未监听，且安全组未放行**（本机 `openssl s_server` 临时监听后，公网连不上） | **Let's Encrypt 申请不到证书** |
| Tailscale | 已装 1.106.4，MagicDNS 开启；但 `tailscale cert` 返回「account does not support getting TLS certs」 | 不能靠 Tailscale 拿证书 |

### 8.1 首次启动（已修）

空数据卷第一次启动时容器会直接退出（`找不到数据库`）。现在由 `deploy/entrypoint.sh` 兜住：
库不存在就先 `init` + `ai seed`，再起服务；口令没设时在日志里提示。实测空卷启动 → 自动建库 →
`/api/health` 401、`/login` 200、口令登录后 200、重启后仍有效。

### 8.2 三条上线路线（按服务器现状选）

| 路线 | 需要什么 | 结果 |
| --- | --- | --- |
| **A. 打开 443 + 域名（推荐）** | 腾讯云控制台安全组放行 443；一个域名或 `110-42-250-139.sslip.io`（免费解析，LE 可签） | 复用已有 nginx 加一个 server 块 + certbot 证书；`https://域名` 直连，手机/公司电脑都能开 |
| **B. 只走 Tailscale** | 无；访问设备加入同一 tailnet | `http://100.89.119.28:8765`，WireGuard 已加密，不占公网端口；代价是每台设备要装 Tailscale |
| **C. 用现有 nginx 的 80 端口 + 路径前缀** | 无 | `http://110.42.250.139/growth/`，**明文传口令，不建议** |

选 A 时不要用 `deploy/Caddyfile`（Caddy 要独占 80/443，和现有 nginx 冲突），改用
`deploy/nginx-growth.conf` + certbot，`docker-compose.yml` 里删掉 `caddy` 服务即可：

```bash
# 应用只在本机回环上（compose 已经这么配），nginx 负责对外
sudo cp deploy/nginx-growth.conf /etc/nginx/sites-available/growth
sudo sed -i 's/growth.example.com/你的域名/' /etc/nginx/sites-available/growth
sudo ln -sf /etc/nginx/sites-available/growth /etc/nginx/sites-enabled/growth
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d 你的域名          # 装 certbot 后执行；自动改配置并续期
```

### 8.3 绑定目录的权限坑

数据卷用**命名卷**（`growth-try-data:/data`）正常；若改成绑定目录（`-v /tmp/x:/data`），
宿主目录属主必须是 `10001`，否则容器内建库会 `PermissionError: /data/home`。

## 9 已完成的线上部署（2026-12-10）

**主入口：`http://110.42.250.139/`（根路径就是应用，不用端口、不用域名）。**

不需要域名：Let's Encrypt 明确不给纯 IP 签证书（实测报错 "will not issue certificates
for a bare IP address"），但 HTTP 访问完全可用，输口令登录即可。

| 项 | 状态 |
| --- | --- |
| 入口 | `http://110.42.250.139/`（nginx 80 → 容器 127.0.0.1:8765） |
| 旧入口 | `http://110.42.250.139:4010/growth/` 自动 302 跳到主入口 |
| 容器 | `growth-web`，`Up (healthy)`，只绑 `127.0.0.1:8765` |
| 数据 | 541 事项 / 38 项目 / 37 资料 / 2559 片段 / 758 能力证据 / 71 招聘样本 |
| 访问口令 | 见下方「口令」一节 |
| API 令牌 | `server-mcp`（明文只在创建时显示一次，服务器上 `auth token list` 看 id） |
| 模型 | siliconflow + DeepSeek-V4.1-Flash，`llm_test` 通过 |
| 验证 | 未登录 302 → `/login`；登录后接口 200；浏览器 6 页 `errors=0` |
| MCP | 本机经公网跑通 `diagnose` / `documents_list` / `document_import` / `document_extract` |

### 9.1 口令

部署时设过一版口令，**仓库里不记明文**。改口令：

```bash
sudo docker exec growth-web python -m app.cli auth password --password '新的长口令'
```

改完所有已登录的浏览器会话立即失效。查看状态：`auth status`。

### 9.2 为什么不用域名

- 浏览器访问纯 IP 完全正常，不需要域名；
- HTTPS 证书必须绑定域名（CA 规则），纯 IP 签不了；
- 如果以后要 HTTPS：买/借一个域名解析到 `110.42.250.139`，再放行安全组 443，
  然后 `sudo sh /opt/growth/deploy/enable-https.sh 你的域名`。

### 9.3 nginx 结构

| 文件 | 作用 |
| --- | --- |
| `/etc/nginx/sites-available/growth` | 80 默认站 → `127.0.0.1:8765`（主入口） |
| `/etc/nginx/sites-available/mcp` | 4010 → 4001（原 MCP 知识库，保持原样）+ `/growth` 跳转 |
| `/etc/nginx/sites-available/default` | 去掉了 `default_server`，让 growth 接管 80 默认站 |

关键点：`proxy_set_header Host $http_host`（不能是 `$host`，会丢端口导致同源校验 403）。

### 9.4 重新部署

```bash
cd /opt/growth
sudo docker compose -f deploy/docker-compose.server.yml up -d --build
sudo cp deploy/nginx-growth-80-root.conf /etc/nginx/sites-available/growth
sudo nginx -t && sudo systemctl reload nginx
```

### 9.5 本机 agent 连服务器

DSH 的 `~/.dsh/profiles/desktop/cordis.patch.yml` 里 `growth-mcp-bridge` 已配好：

```yaml
env:
  PYTHONPATH: 'D:\deepseek-workspace\个人成长'
  GROWTH_BASE_URL: 'http://110.42.250.139'
  GROWTH_TOKEN: '<服务器上 auth token create 发的令牌>'
```

切回本机模式：把这两行换成 `GROWTH_RUNTIME: 'C:\Users\admin\AppData\Roaming\Growth\runtime.json'`。

## 10 排障## 10 排障## 10 排障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 打开域名 502 | 应用容器没起来 | `docker compose logs web`；多半是数据库路径或权限 |
| 证书申请失败 | 域名没解析到本机，或 80/443 没放行 | `docker compose logs caddy`；确认 A 记录与安全组 |
| 登录一直 401 | 口令没设或记错 | `docker compose exec web python -m app.cli auth password --password '新口令'` |
| 登录提示「还没有设置访问口令」 | 卷里 `auth.json` 不存在 | 执行上一条 |
| 写接口 403「只接受本站发起的写入」 | `GROWTH_PUBLIC_ORIGIN` 与访问地址不一致 | 改 `.env` 后 `docker compose up -d` |
| MCP 连不上 `E_BACKEND` | 没设 `GROWTH_BASE_URL` / `GROWTH_TOKEN` | 按 §3 设置；`GROWTH_TOKEN` 用 `gsk_` 开头那串 |
| MCP 返回 `E_AUTH` | 令牌被吊销或复制不全 | `auth token list` 看一眼，必要时重新 `create` |
| 提取报 `rate_limited` | 模型网关限流 | 等几分钟重试；`ai jobs` 能看到失败码 |
