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

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    GROWTH_HOME=/data/home \
    GROWTH_DB=/data/home/data/growth.db

WORKDIR /app
COPY app/ ./app/
COPY schema/ ./schema/
COPY prompts/ ./prompts/
COPY roles/ ./roles/
COPY tools/ ./tools/
COPY --from=web /src/dist ./web/dist
COPY deploy/entrypoint.sh /usr/local/bin/entrypoint.sh

# 数据（数据库 + 附件）与鉴权文件都在 /data，容器重建不丢
RUN chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /data/home/data \
    && chown -R 10001:10001 /data /app
USER 10001

EXPOSE 8765
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=4)" || exit 1

# 空卷首次启动由 entrypoint 建库；口令用 `docker compose exec web python -m app.cli auth password` 设置
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["python", "-m", "app.web", "--host", "0.0.0.0", "--port", "8765", \
     "--db", "/data/home/data/growth.db", "--behind-proxy"]
