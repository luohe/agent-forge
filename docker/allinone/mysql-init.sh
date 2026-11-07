#!/bin/bash
# mysqld 启动前置:数据目录为空时初始化(supervisord 一次性程序)
set -e

mkdir -p /var/run/mysqld /app-data/mysql
chown -R mysql:mysql /var/run/mysqld /app-data/mysql

if [[ ! -d /app-data/mysql/mysql ]]; then
  echo "[mysql-init] initializing datadir at /app-data/mysql"
  mysqld --initialize-insecure --user=mysql --datadir=/app-data/mysql
else
  echo "[mysql-init] datadir exists, skip"
fi
