# 服务器镜像：Python 标准库后端 + 已构建的前端静态文件。
# 不在镜像里跑 npm：前端产物在 CI/本机构建好后随构建上下文一起进来（见 deploy/README.md）。

FROM node:22-alpine AS web
# 部署在子路径时传 --build-arg GROWTH_BASE_PATH=/growth/；默认根路径
ARG GROWTH_BASE_PATH=/
ENV GROWTH_BASE_PATH=$GROWTH_BASE_PATH

WORKDIR /src
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS app

# 采集器要 node。只用 apt 的 nodejs（Debian 自带版本够用），不装浏览器：
# 服务器上只跑智联（纯 HTTP），51job / BOSS / 猎聘 需要真实浏览器，留给本机。
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    GROWTH_HOME=/data/home \
    GROWTH_DB=/data/home/data/growth.db \
    GROWTH_COLLECTOR_DIR=/app/collector

WORKDIR /app
COPY app/ ./app/
COPY schema/ ./schema/
COPY prompts/ ./prompts/
COPY roles/ ./roles/
COPY tools/ ./tools/
COPY collector/run.js ./collector/run.js
COPY collector/lib/ ./collector/lib/
COPY collector/adapters/ ./collector/adapters/
COPY --from=web /src/dist ./web/dist
COPY deploy/entrypoint.sh /usr/local/bin/entrypoint.sh

# 数据（数据库 + 附件）与鉴权文件都在 /data，容器重建不丢
RUN chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /data/home/data \
    && chown -R 10001:10001 /data /app
USER 10001

EXPOSE 8765
VOLUME ["/data"]

# 设了口令后 /api/health 要鉴权（401 是预期行为），所以探活看的是「服务在应答」而不是 200。
# 用 /api/auth/status：它不需要登录，能同时证明进程活着、鉴权文件读得出来。
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8765/api/auth/status',timeout=4)" || exit 1

# 空卷首次启动由 entrypoint 建库；口令用 `docker compose exec web python -m app.cli auth password` 设置
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["python", "-m", "app.web", "--host", "0.0.0.0", "--port", "8765", \
     "--db", "/data/home/data/growth.db", "--behind-proxy"]
