#!/bin/bash
# AgentForge 控制面 MySQL 全量备份 → 京东云 OSS
# - 范围:dify(138 表)+ dify_plugin(13 表)元数据(账号/租户/App/nodes/加密凭据)
#   向量(weaviate,可 re-embed 重建)与文件态(本就在 OSS)不在备份内
# - 产出:${JDCLOUD_OSS_BUCKET_NAME} 下 mysql-backup/<UTC时间戳>.sql.gz,
#   保留最近 ${MYSQL_BACKUP_KEEP_COUNT:-7} 份,超出的自动轮替删除
# - 凭据/连接全部吃环境变量(entrypoint loader 注入的 /etc/agentforge/env 同批值)
# - 被 supervisord [program:mysql-backup] 每日循环拉起;也可实例终端手动跑一次验证
set -euo pipefail

# 行云实例「终端」是独立 ssh shell,不带 entrypoint 进程树的环境 —— 必须先 source
# loader 才能拿到 DB_PASSWORD/JDCLOUD_OSS_* 等(幂等:已在壳里的变量不会被文件盖掉)
. /app/bin/load-env-file.sh

DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_USER="${DB_USERNAME:-dify}"
DB_PASS="${DB_PASSWORD:-}"
DB_NAMES="dify dify_plugin"

if [ "${STORAGE_TYPE:-}" != "jdcloud-oss" ] || [ -z "${JDCLOUD_OSS_ACCESS_KEY:-}" ]; then
  echo "[mysql-backup] OSS 未配置(STORAGE_TYPE/JDCLOUD_OSS_*),跳过"
  exit 0
fi
[ -n "$DB_PASS" ] || { echo "[mysql-backup] DB_PASSWORD 为空,拒绝" >&2; exit 1; }

# 等 mysql 就绪(首起可能与 mysqld 初始化/migration 并行)
for i in $(seq 1 120); do
  mysqladmin ping -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" -p"$DB_PASS" --silent && break
  [ "$i" = 120 ] && { echo "[mysql-backup] mysql 超时未就绪,放弃本次" >&2; exit 1; }
  sleep 2
done

TS=$(date -u +%Y%m%dT%H%M%SZ)
OUT="/tmp/mysql-backup-${TS}.sql.gz"
echo "[mysql-backup] dump (${DB_NAMES}) → ${OUT}"
mysqldump -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" -p"$DB_PASS" \
  --single-transaction --quick --routines --triggers --events \
  --databases ${DB_NAMES} | gzip -1 > "$OUT"

# boto3 已在 api venv(jdcloud-oss 驱动同源);上传 + 轮替
/app/api/.venv/bin/python3 - "$OUT" <<'PY'
import os, sys
import boto3

path = sys.argv[1]
bucket = os.environ["JDCLOUD_OSS_BUCKET_NAME"]
endpoint = os.environ.get("JDCLOUD_OSS_ENDPOINT") \
    or f"https://s3.{os.environ.get('JDCLOUD_OSS_REGION', 'cn-north-1')}.jdcloud-oss.com"
s3 = boto3.client(
    "s3", endpoint_url=endpoint,
    aws_access_key_id=os.environ["JDCLOUD_OSS_ACCESS_KEY"],
    aws_secret_access_key=os.environ["JDCLOUD_OSS_SECRET_KEY"],
)

ts = os.path.basename(path).removeprefix("mysql-backup-").removesuffix(".sql.gz")
key = f"mysql-backup/{ts}.sql.gz"
s3.upload_file(path, bucket, key)
print(f"[mysql-backup] 已上传 s3://{bucket}/{key} ({os.path.getsize(path)} bytes)")

keep = int(os.environ.get("MYSQL_BACKUP_KEEP_COUNT", "7"))
keys, token = [], None
while True:
    kwargs = {"Bucket": bucket, "Prefix": "mysql-backup/", "MaxKeys": 1000}
    if token:
        kwargs["ContinuationToken"] = token
    resp = s3.list_objects_v2(**kwargs)
    keys.extend(o["Key"] for o in resp.get("Contents", []))
    if not resp.get("IsTruncated"):
        break
    token = resp["NextContinuationToken"]
keys = sorted(k for k in keys if k.endswith(".sql.gz"))
stale = keys[:-keep] if len(keys) > keep else []
for old in stale:
    s3.delete_object(Bucket=bucket, Key=old)
    print(f"[mysql-backup] 轮替删除 {old}")
PY

rm -f "$OUT"
echo "[mysql-backup] done"
