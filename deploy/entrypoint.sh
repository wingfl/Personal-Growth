#!/bin/sh
# 容器入口：库不存在就先建库（空卷首次启动），再交给 CMD 起服务。
# 只做「建库 + 提示词进库」两件幂等的事；已有库时什么都不改。
set -e

DB="${GROWTH_DB:-/data/home/data/growth.db}"

if [ ! -f "$DB" ]; then
    echo "[entrypoint] 没找到数据库，先建库：$DB"
    python -m app.cli --db "$DB" init
    python -m app.cli --db "$DB" ai seed
fi

if ! python -m app.cli auth status 2>/dev/null | grep -q "已设置"; then
    echo "[entrypoint] 警告：还没有设置访问口令，界面会拒绝登录。"
    echo "[entrypoint] 设一个：docker compose exec web python -m app.cli auth password --password '<长口令>'"
fi

exec "$@"
