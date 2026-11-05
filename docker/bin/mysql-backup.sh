#!/usr/bin/env bash
# ==================================================================
# 测试环境 MySQL 备份脚本(自建 MySQL,控制面机上执行)
#
# 用法:
#   bash docker/bin/mysql-backup.sh                 # 立即备份一次
#   crontab: 23 3 * * *  cd /path/to/dify && bash docker/bin/mysql-backup.sh
#
# 行为:
#   - 从 docker compose 的 db_mysql 容器里 mysqldump 出 dify 与 dify_plugin 两库
#     (--single-transaction,不停服;MySQL 8.0 InnoDB 一致快照)
#   - 输出 gzip 压缩到 docker/volumes/mysql-backup/,保留最近 14 份
# 注意:
#   - 依赖 docker compose(在仓库 docker/ 目录或加 --project-directory)
#   - DB_USERNAME/DB_PASSWORD 从 docker/.env 读取,不回显
# ==================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCKER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${DOCKER_DIR}/volumes/mysql-backup"
KEEP_COUNT="${MYSQL_BACKUP_KEEP:-14}"

mkdir -p "$BACKUP_DIR"

cd "$DOCKER_DIR"
DB_USER=$(grep -E '^DB_USERNAME=' .env | cut -d= -f2-)
DB_PASS=$(grep -E '^DB_PASSWORD=' .env | cut -d= -f2-)
DB_NAME=$(grep -E '^DB_DATABASE=' .env | cut -d= -f2-)
DB_PLUGIN_NAME=$(grep -E '^DB_PLUGIN_DATABASE=' .env | cut -d= -f2-)

STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="${BACKUP_DIR}/mysql-${STAMP}.sql.gz"

docker compose exec -T db_mysql sh -c \
  "exec mysqldump --single-transaction -u'${DB_USER}' -p'${DB_PASS}' --databases '${DB_NAME}' '${DB_PLUGIN_NAME}'" \
  | gzip -c > "$OUT"

echo "[mysql-backup] wrote $OUT ($(du -h "$OUT" | cut -f1))"

# 轮询:只保留最近 KEEP_COUNT 份
ls -1t "${BACKUP_DIR}"/mysql-*.sql.gz | tail -n +$((KEEP_COUNT + 1)) | xargs -r rm -f
echo "[mysql-backup] rotated, keep latest ${KEEP_COUNT}"
