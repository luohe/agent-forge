#!/bin/bash
# 控制面一次性引导(supervisord 一次性程序):
#   等 mysqld ready → 首启建用户/建库 → flask migration(138 表) → 落地 ready 标记
# api/worker/beat/plugin_daemon 由 wait-bootstrap.sh 等这个标记后再拉起。
set -e

SOCK=/var/run/mysqld/mysqld.sock
MARKER=/app-data/.bootstrap-ok

echo "[bootstrap] waiting for mysqld"
for _ in $(seq 1 150); do
  mysqladmin --socket="$SOCK" ping >/dev/null 2>&1 && break
  sleep 1
done
mysqladmin --socket="$SOCK" ping >/dev/null 2>&1 || { echo "[bootstrap] mysqld not ready"; exit 1; }

DBP="${DB_PASSWORD:?DB_PASSWORD must be set (entrypoint 会默认值兜底)}"
APP_USER="${DB_USERNAME:-dify}"

# 首启:root 仍是 initialize-insecure 的空密码,做账号与库初始化
if [[ ! -f /app-data/.mysql-app-ready ]]; then
  echo "[bootstrap] first boot: create user/databases"
  mysql --socket="$SOCK" -uroot <<SQL
ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '${DBP}';
CREATE USER IF NOT EXISTS '${APP_USER}'@'%' IDENTIFIED BY '${DBP}';
CREATE DATABASE IF NOT EXISTS \`dify\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
CREATE DATABASE IF NOT EXISTS \`dify_plugin\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
GRANT ALL PRIVILEGES ON \`dify\`.* TO '${APP_USER}'@'%';
GRANT ALL PRIVILEGES ON \`dify_plugin\`.* TO '${APP_USER}'@'%';
FLUSH PRIVILEGES;
SQL
  touch /app-data/.mysql-app-ready
fi

# 幂等兜底(用户中途手动清库等场景)
mysql -h127.0.0.1 -u"${APP_USER}" -p"${DBP}" <<SQL
CREATE DATABASE IF NOT EXISTS \`dify\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
CREATE DATABASE IF NOT EXISTS \`dify_plugin\` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
SQL

echo "[bootstrap] flask upgrade-db"
# 本程序以 root 运行,完成后把可能产生的 storage 文件交还 dify
(cd /app/api && MIGRATION_ENABLED=false flask upgrade-db)
chown -R dify:dify /app/api/storage 2>/dev/null || true

touch "$MARKER"
echo "[bootstrap] done"
