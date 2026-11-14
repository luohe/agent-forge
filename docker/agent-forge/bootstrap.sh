#!/bin/bash
# 控制面一次性引导(supervisord 一次性程序):
#   等外部 MySQL(agent-data 数据层)ready → flask migration(138 表) → 落地 ready 标记
# api/worker/beat/plugin_daemon 由 wait-bootstrap.sh 等这个标记后再拉起。
# 建库/建用户/OSS 恢复已外置至数据层 docker/agent-data/data-init.sh(2026-11-14 拆分);
# 本容器只对「外部 MySQL」跑 migration,不再内嵌 socket 建库。
set -e

MARKER=/app-data/.bootstrap-ok

DB_HOST="${DB_HOST:?DB_HOST must be set (entrypoint 已校验)}"
DB_PORT="${DB_PORT:-3306}"
DBP="${DB_PASSWORD:?DB_PASSWORD must be set (entrypoint 已校验)}"
APP_USER="${DB_USERNAME:-dify}"

echo "[bootstrap] waiting for external mysql ${DB_HOST}:${DB_PORT}"
for _ in $(seq 1 150); do
  mysqladmin -h"$DB_HOST" -P"$DB_PORT" -u"$APP_USER" -p"$DBP" ping >/dev/null 2>&1 && break
  sleep 1
done
mysqladmin -h"$DB_HOST" -P"$DB_PORT" -u"$APP_USER" -p"$DBP" ping >/dev/null 2>&1 \
  || { echo "[bootstrap] mysql ${DB_HOST}:${DB_PORT} not ready"; exit 1; }

echo "[bootstrap] flask upgrade-db"
# 本程序以 root 运行,完成后把可能产生的 storage 文件交还 dify
(cd /app/api && MIGRATION_ENABLED=false flask upgrade-db)
chown -R dify:dify /app/api/storage 2>/dev/null || true

touch "$MARKER"
echo "[bootstrap] done"
