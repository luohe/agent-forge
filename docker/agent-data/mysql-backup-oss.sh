#!/bin/bash
# AgentForge 数据层(agent-data)MySQL 全量备份 → 京东云 OSS
# - 范围:dify(138 表)+ dify_plugin(13 表)元数据(账号/租户/App/nodes/加密凭据)
#   向量(weaviate,可 re-embed 重建)与文件态(本就在 OSS)不在备份内
# - 产出:${JDCLOUD_OSS_BUCKET_NAME} 下 mysql-backup/<UTC时间戳>.sql.gz,
#   保留最近 ${MYSQL_BACKUP_KEEP_COUNT:-7} 份,超出的自动轮替删除
# - 凭据/连接全部吃环境变量(entrypoint loader 注入的 /etc/agentforge/env 同批值)
# - 被 supervisord [program:mysql-backup] 每日循环拉起;也可实例终端手动跑一次验证
set -euo pipefail

# 备份状态落盘 ${APP_DATA_DIR}/.last-backup-status(OK/FAIL + UTC 时间戳):供运维一键核查
# 每日备份是否在跑(否则失败只沉在日志里);主动告警通道另议(见 runbook §8)。
# EXIT trap 读 $?,覆盖 set -e 中途失败与显式 exit 1;成功(rc=0)写 OK。
APP_DATA_DIR="${APP_DATA_DIR:-/export/app-data}"
STATUS_FILE="${APP_DATA_DIR}/.last-backup-status"
on_backup_exit() {
  local rc=$?
  if [ "$rc" = 0 ]; then
    echo "OK $(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$STATUS_FILE"
  else
    echo "FAIL $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc" > "$STATUS_FILE"
  fi
}
trap on_backup_exit EXIT

# 行云实例「终端」是独立 ssh shell,不带 entrypoint 进程树的环境 —— 必须先 source
# loader 才能拿到 DB_PASSWORD/JDCLOUD_OSS_* 等(幂等:已在壳里的变量不会被文件盖掉)
. /app/bin/load-env-file.sh

DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_USER="${DB_USERNAME:-dify}"
DB_PASS="${DB_PASSWORD:-}"
DB_NAMES="dify dify_plugin"
# 数据层镜像自带的 OSS 工具 venv(无 api venv;见 docker/agent-data/Dockerfile)
OSS_PY="${OSS_PYTHON:-/opt/oss-tools/venv/bin/python3}"

if [ "${STORAGE_TYPE:-}" != "jdcloud-oss" ] || [ -z "${JDCLOUD_OSS_ACCESS_KEY:-}" ]; then
  echo "[mysql-backup] OSS 未配置(STORAGE_TYPE/JDCLOUD_OSS_*),跳过"
  exit 0
fi
[ -n "$DB_PASS" ] || { echo "[mysql-backup] DB_PASSWORD 为空,拒绝" >&2; exit 1; }

# 等 mysql 就绪(首起可能与 mysqld 初始化/migration 并行)
# 注意:不能用 mysqladmin ping 探测——它在认证失败时同样可能返回存活,
# 拦不住凭据错误导致后面 mysqldump 才炸 1045;就绪与认证分开验
for i in $(seq 1 120); do
  # 不用 --no-defaults:它必须严格放 argv[1](连 ping 等 command 之前),放任何其他位置都被
  # 当未知选项拒绝——2026-11-10 已实测踩坑;而镜像内 mysql 配置文件只有 [mysqld] 组,
  # 客户端本来就不读,这个 flag 是多余的防御,直接移除最稳。
  mysqladmin ping -h"$DB_HOST" -P"$DB_PORT" --silent 2>/dev/null && break
  [ "$i" = 120 ] && { echo "[mysql-backup] mysql 超时未就绪,放弃本次" >&2; exit 1; }
  sleep 2
done

# 真实认证探测(SELECT 1);失败时走 root@socket 自愈:
# data-init 只在首启建号,之后 env 的 DB_PASSWORD 轮换不会回写 mysqld,
# root@localhost(socket)与应用账号同源同密——root 能进就能把应用账号校正回当前 env 值
if ! mysql -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" -p"$DB_PASS" -e "SELECT 1" >/dev/null 2>&1; then
  SOCK=/var/run/mysqld/mysqld.sock
  if mysql --socket="$SOCK" -uroot -p"$DB_PASS" -e "SELECT 1" >/dev/null 2>&1; then
    echo "[mysql-backup] 检测到应用账号密码与 env 漂移,经 root@socket 校正为当前 env 值"
    mysql --socket="$SOCK" -uroot -p"$DB_PASS" \
      -e "ALTER USER '${DB_USER}'@'%' IDENTIFIED BY '${DB_PASS}'; FLUSH PRIVILEGES;"
  else
    echo "[mysql-backup] 应用账号认证失败(1045),且 root 凭据同样不符:env 的 DB_PASSWORD 与首启初始化值已漂移;" >&2
    echo "  需先找回首启密码(配置文件 /etc/agentforge/env 的 DB_PASSWORD)执行 ALTER USER 修复后再跑" >&2
    exit 1
  fi
fi

TS=$(date -u +%Y%m%dT%H%M%SZ)
OUT="/tmp/mysql-backup-${TS}.sql.gz"
echo "[mysql-backup] dump (${DB_NAMES}) → ${OUT}"
# --no-tablespaces:应用账号无 PROCESS 权限,mysqldump 默认试 dump tablespaces 会报
# access denied 噪声(非致命但刷屏);我们按库导出,tablespaces 元数据本就用不到
mysqldump -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" -p"$DB_PASS" \
  --single-transaction --quick --routines --triggers --events --no-tablespaces \
  --databases ${DB_NAMES} | gzip -1 > "$OUT"

# 京东云 OSS 未实现 aws-chunked trailer 校验和(boto3>=1.36 起默认启用弹性校验和,
# upload_file 会带 x-amz-trailer 头,被服务端 NotImplemented 拒绝;2026-11-09 行云实测)
# → 回退为"仅服务端要求时才计算/校验",与 S3 兼容存储对接的通行口径
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED
export AWS_RESPONSE_CHECKSUM_VALIDATION=WHEN_REQUIRED

# boto3 在数据层 OSS 工具 venv(见 docker/agent-data/Dockerfile);上传 + 轮替
"$OSS_PY" - "$OUT" <<'PY'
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

# 独享桶 agent-forge:对象落桶顶层(无 JDCLOUD_OSS_PATH),按 mysql-backup/、privkeys/ 等目录自组织
prefix = os.environ.get("JDCLOUD_OSS_PATH", "").strip("/")
base = f"{prefix}/mysql-backup" if prefix else "mysql-backup"

ts = os.path.basename(path).removeprefix("mysql-backup-").removesuffix(".sql.gz")
key = f"{base}/{ts}.sql.gz"
s3.upload_file(path, bucket, key)
print(f"[mysql-backup] 已上传 s3://{bucket}/{key} ({os.path.getsize(path)} bytes)")

keep = int(os.environ.get("MYSQL_BACKUP_KEEP_COUNT", "7"))
keys, token = [], None
while True:
    kwargs = {"Bucket": bucket, "Prefix": f"{base}/", "MaxKeys": 1000}
    if token:
        kwargs["ContinuationToken"] = token
    resp = s3.list_objects_v2(**kwargs)
    keys.extend(o["Key"] for o in resp.get("Contents", []))
    if not resp.get("IsTruncated"):
        break
    token = resp["NextContinuationToken"]
keys = sorted(k for k in keys if k.endswith(".sql.gz"))
stale = keys[:-keep] if len(keys) > keep else []
# 桶侧已授 s3:DeleteObject(runbook §7.14 收口),轮替删除直接生效,失败即暴露不再静默降级
for old in stale:
    s3.delete_object(Bucket=bucket, Key=old)
    print(f"[mysql-backup] 轮替删除 {old}")
PY

rm -f "$OUT"
echo "[mysql-backup] done"
