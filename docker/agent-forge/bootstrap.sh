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

# Redis 就绪 + 认证(数据层外置后控制面跨机回连;与 MySQL 同口径 fail-fast)。
# redis-cli PING 对错密码回 WRONGPASS(非 PONG),故 grep PONG 判成功而非看退出码。
# ⚠ redis-cli 的 argv 是手工解析:-h/-p/-a 与值必须空格分开(2026-11-14 行云实测,
# 连写报 "Unrecognized option ... '-h6.84.185.203'" 全灭;mysql 客户端连写可过,勿类推)。
echo "[bootstrap] waiting for redis ${REDIS_HOST}:${REDIS_PORT}"
for i in $(seq 1 150); do
  redis-cli -h "${REDIS_HOST}" -p "${REDIS_PORT}" -a "${REDIS_PASSWORD}" --no-auth-warning PING 2>/dev/null | grep -q PONG && break
  [ "$i" = 150 ] && { echo "[bootstrap] redis ${REDIS_HOST}:${REDIS_PORT} 150 次探测未通过(最后一次原始输出如下);" >&2; redis-cli -h "${REDIS_HOST}" -p "${REDIS_PORT}" -a "${REDIS_PASSWORD}" --no-auth-warning PING >&2; exit 1; }
  sleep 1
done

# Weaviate 就绪 + API Key 认证(GET /v1/meta 带鉴权;.well-known/ready 不鉴权、验不了 Key;
# gRPC 与 REST 同实例,HTTP 通了即实例就绪,不再引入 grpcurl 依赖)。
echo "[bootstrap] waiting for weaviate ${WEAVIATE_ENDPOINT}"
for i in $(seq 1 150); do
  curl -sf -H "Authorization: Bearer ${WEAVIATE_API_KEY}" "${WEAVIATE_ENDPOINT}/v1/meta" >/dev/null 2>&1 && break
  [ "$i" = 150 ] && { echo "[bootstrap] weaviate ${WEAVIATE_ENDPOINT} 未就绪或 WEAVIATE_API_KEY 与控制面/数据层不一致" >&2; exit 1; }
  sleep 1
done

echo "[bootstrap] flask upgrade-db"
# 本程序以 root 运行,完成后把可能产生的 storage 文件交还 dify
(cd /app/api && MIGRATION_ENABLED=false flask upgrade-db)
chown -R dify:dify /app/api/storage 2>/dev/null || true

touch "$MARKER"
echo "[bootstrap] done"
