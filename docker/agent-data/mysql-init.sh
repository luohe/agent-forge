#!/bin/bash
# mysqld 启动前置:数据目录为空时初始化(supervisord 一次性程序)
set -e

APP_DATA_DIR="${APP_DATA_DIR:-/export/app-data}"

mkdir -p /var/run/mysqld "${APP_DATA_DIR}/mysql"
chown -R mysql:mysql /var/run/mysqld "${APP_DATA_DIR}/mysql"

if [[ ! -d "${APP_DATA_DIR}/mysql/mysql" ]]; then
  echo "[mysql-init] initializing datadir at ${APP_DATA_DIR}/mysql"
  mysqld --initialize-insecure --user=mysql --datadir="${APP_DATA_DIR}/mysql"
else
  echo "[mysql-init] datadir exists, skip"
fi
