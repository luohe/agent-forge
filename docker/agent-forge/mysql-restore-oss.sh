#!/bin/bash
# AgentForge 首启自动恢复:从京东云 OSS 拉最新 MySQL 备份灌入(与 mysql-backup-oss.sh 配对)
#
# 调用点:bootstrap.sh 首启分支(建完用户/库、flask migration 之前)——
#   dump 里的 alembic_version 随数据进入,随后的 upgrade-db 自动把老 schema 升到当前。
# 触发条件由 bootstrap 的首启 marker(/app-data/.mysql-app-ready)保证:
#   仅全新实例或空卷重建时执行;挂了持久卷的重启/重建不会进来(不回滚数据)。
# 幂等:dump 每条表都带 DROP TABLE IF EXISTS,失败重灌安全;失败时本脚本非零退出
#   且 marker 未落 → 下次启动重试,直到成功为止。
#
# ⚠ 配套约束:dump 中供应商凭据等加密字段是用**产出备份那次部署的 SECRET_KEY** 加密的;
#   恢复时配置文件里的密钥必须沿用当时那批,否则数据在、但凭据全部解密失败。
# ⚠ 手动跑 = 全库覆盖,勿对运行中的实例乱来。
set -euo pipefail

# 手动运行的实例终端是独立 shell,不带 entrypoint 环境 —— 必须先取 loader(幂等)
. /app/bin/load-env-file.sh

if [ "${STORAGE_TYPE:-}" != "jdcloud-oss" ] || [ -z "${JDCLOUD_OSS_ACCESS_KEY:-}" ]; then
  echo "[mysql-restore] OSS 未配置,跳过恢复(全新初始化)"
  exit 0
fi

SOCK="${MYSQL_SOCK:-/var/run/mysqld/mysqld.sock}"
DBP="${DB_PASSWORD:?DB_PASSWORD must be set (entrypoint 会默认值兜底)}"

# 同 mysql-backup-oss.sh:京东云 OSS 不实现 boto3 弹性校验和 trailer,关掉
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED
export AWS_RESPONSE_CHECKSUM_VALIDATION=WHEN_REQUIRED

DL=$(/app/api/.venv/bin/python3 - <<'PY'
import os, sys
import boto3

bucket = os.environ["JDCLOUD_OSS_BUCKET_NAME"]
endpoint = os.environ.get("JDCLOUD_OSS_ENDPOINT") \
    or f"https://s3.{os.environ.get('JDCLOUD_OSS_REGION', 'cn-north-1')}.jdcloud-oss.com"
s3 = boto3.client(
    "s3", endpoint_url=endpoint,
    aws_access_key_id=os.environ["JDCLOUD_OSS_ACCESS_KEY"],
    aws_secret_access_key=os.environ["JDCLOUD_OSS_SECRET_KEY"],
)

# 与 mysql-backup-oss.sh 同口径:独享桶 agent-forge,对象落桶顶层(无 JDCLOUD_OSS_PATH)
prefix = os.environ.get("JDCLOUD_OSS_PATH", "").strip("/")
base = f"{prefix}/mysql-backup" if prefix else "mysql-backup"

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
if not keys:
    sys.exit(0)  # 无备份:stdout 为空,shell 侧判空跳过
latest = keys[-1]
dest = f"/tmp/mysql-restore-{os.path.basename(latest)}"
s3.download_file(bucket, latest, dest)
print(dest)
PY
)

if [ -z "$DL" ]; then
  echo "[mysql-restore] OSS 无备份(mysql-backup/ 为空),全新初始化"
  exit 0
fi

echo "[mysql-restore] 恢复 $(basename "$DL") → local mysql"
gzip -dc "$DL" | mysql --socket="$SOCK" -uroot -p"$DBP"
rm -f "$DL"
echo "[mysql-restore] done"
