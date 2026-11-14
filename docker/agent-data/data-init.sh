#!/bin/bash
# 数据层一次性初始化(supervisord 一次性程序):
#   等 mysqld ready → 首启建用户/建库 → OSS 恢复(全新实例)→ 落地 ready 标记
# 与控制面 bootstrap.sh 分工:本程序只建库建号(数据层职责),flask migration 在控制面
# 侧对「外部 MySQL」执行(连接地址 = 本容器的 DB_HOST/DB_PORT)。
set -e

SOCK=/var/run/mysqld/mysqld.sock
APP_DATA_DIR="${APP_DATA_DIR:-/export/app-data}"
MARKER="${APP_DATA_DIR}/.data-init-ok"

echo "[data-init] waiting for mysqld"
for _ in $(seq 1 150); do
  mysqladmin --socket="$SOCK" ping >/dev/null 2>&1 && break
  sleep 1
done
mysqladmin --socket="$SOCK" ping >/dev/null 2>&1 || { echo "[data-init] mysqld not ready"; exit 1; }

DBP="${DB_PASSWORD:?DB_PASSWORD must be set (与控制面同值,entrypoint 已校验)}"
APP_USER="${DB_USERNAME:-dify}"

# 首启:root 仍是 initialize-insecure 的空密码,做账号与库初始化
if [[ ! -f "${APP_DATA_DIR}/.mysql-app-ready" ]]; then
  echo "[data-init] first boot: create user/databases"
  mysql --socket="$SOCK" -uroot <<SQL
ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '${DBP}';
CREATE USER IF NOT EXISTS '${APP_USER}'@'%' IDENTIFIED BY '${DBP}';
CREATE DATABASE IF NOT EXISTS \`dify\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
CREATE DATABASE IF NOT EXISTS \`dify_plugin\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
GRANT ALL PRIVILEGES ON \`dify\`.* TO '${APP_USER}'@'%';
GRANT ALL PRIVILEGES ON \`dify_plugin\`.* TO '${APP_USER}'@'%';
FLUSH PRIVILEGES;
SQL
  # 全新实例/空卷重建:若 OSS 里已有上一部署的备份,先灌回
  # (dump 携 alembic_version,控制面随后的 upgrade-db 负责把老 schema 升到当前);
  # 失败即 data-init 非零退出、marker 不落 → 下次启动重试,不会半数据假装成功
  /app/bin/mysql-restore-oss.sh
  touch "${APP_DATA_DIR}/.mysql-app-ready"
fi

# 幂等兜底(用户中途手动清库/清号等场景):用 root@socket(与首启同源、最强本地权限),
# 不依赖应用账号——若走 dify@TCP,应用账号漂移(如 root 已轮换而 dify 未同步)时本步 1045,
# .data-init-ok 永不落,连累 mysql-backup 的门禁与其自愈路径(见 mysql-backup-oss.sh 认证探测)。
mysql --socket="$SOCK" -uroot -p"${DBP}" <<SQL
CREATE DATABASE IF NOT EXISTS \`dify\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
CREATE DATABASE IF NOT EXISTS \`dify_plugin\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
SQL

touch "$MARKER"
echo "[data-init] done"
