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
# 两阶段就绪探测(与 mysql-backup-oss.sh 同口径):
#   阶段1 mysqladmin ping 只判 mysqld 监听存活(不鉴权);
#   阶段2 用应用账号真实认证(SELECT 1)。不能用 mysqladmin ping 判鉴权——认证失败(1045)
#   时它同样返存活,拦不住「dify 账号尚未被 data-init 建出(首起并发)」或「两侧 DB_PASSWORD
#   不一致」,会拖到 flask upgrade-db 才炸 1045 且无重试(autorestart=false → 控制面永久起不来)。
for i in $(seq 1 150); do
  mysqladmin ping -h"$DB_HOST" -P"$DB_PORT" --silent 2>/dev/null && break
  [ "$i" = 150 ] && { echo "[bootstrap] mysql ${DB_HOST}:${DB_PORT} 超时未就绪" >&2; exit 1; }
  sleep 1
done
for i in $(seq 1 150); do
  mysql -h"$DB_HOST" -P"$DB_PORT" -u"$APP_USER" -p"$DBP" -e "SELECT 1" >/dev/null 2>&1 && break
  [ "$i" = 150 ] && { echo "[bootstrap] 应用账号 ${APP_USER}@${DB_HOST} 认证失败(1045):两侧 DB_PASSWORD 不一致,或 data-init 尚未建号" >&2; exit 1; }
  sleep 1
done

echo "[bootstrap] flask upgrade-db"
# 本程序以 root 运行,完成后把可能产生的 storage 文件交还 dify
(cd /app/api && MIGRATION_ENABLED=false flask upgrade-db)
chown -R dify:dify /app/api/storage 2>/dev/null || true

touch "$MARKER"
echo "[bootstrap] done"
