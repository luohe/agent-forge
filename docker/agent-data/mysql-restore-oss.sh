#!/bin/bash
# AgentForge 首启自动恢复:从京东云 OSS 拉最新 MySQL 备份灌入(与 mysql-backup-oss.sh 配对)。
# "最新"=最新非空库备份:跳过体积 <MYSQL_RESTORE_MIN_BYTES 的空库基线,避免共享桶里
# 新实例的空库备份挤掉真数据备份(2026-11-11 实踩);连接先 socket 后回退 root@127.0.0.1。
#
# 调用点:data-init.sh 首启分支(建完用户/库之后)——
#   dump 里的 alembic_version 随数据进入,控制面随后的 upgrade-db 自动把老 schema 升到当前。
# 触发条件由 data-init 的首启 marker(${APP_DATA_DIR}/.mysql-app-ready)保证:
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
DB_PORT="${DB_PORT:-3306}"
DBP="${DB_PASSWORD:?DB_PASSWORD must be set (与控制面同值,entrypoint 已校验)}"
# 数据层镜像自带的 OSS 工具 venv(无 api venv;见 docker/agent-data/Dockerfile)
OSS_PY="${OSS_PYTHON:-/opt/oss-tools/venv/bin/python3}"

# 同 mysql-backup-oss.sh:京东云 OSS 不实现 boto3 弹性校验和 trailer,关掉
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED
export AWS_RESPONSE_CHECKSUM_VALIDATION=WHEN_REQUIRED

DL=$("$OSS_PY" - <<'PY'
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

items, token = [], None
while True:
    kwargs = {"Bucket": bucket, "Prefix": f"{base}/", "MaxKeys": 1000}
    if token:
        kwargs["ContinuationToken"] = token
    resp = s3.list_objects_v2(**kwargs)
    items.extend((o["Key"], o.get("Size", 0)) for o in resp.get("Contents", []))
    if not resp.get("IsTruncated"):
        break
    token = resp["NextContinuationToken"]

items = [(k, s) for k, s in items if k.endswith(".sql.gz")]
if not items:
    sys.exit(0)  # 无备份:stdout 为空,shell 侧判空跳过

# 共享桶下按时间戳取"最新"会踩坑:新实例首启 cron 会备份自己的空库基线(gzip 后
# 仅 ~655B,含 accounts/tenants 各 1 行但无 apps),把旧实例/旧数据的真备份(约 23KB)
# 挤到后面,导致恢复"最新"=恢复空壳。低于 min_bytes 的视为空库基线跳过,再在剩余
# 真数据备份里取时间戳最新。若全部低于阈值(全新部署只有空基线,本就没数据可恢复),
# 退回取最新,最多恢复个空基线,无害。
# 注意:日志走 stderr,stdout 只输出 dest,shell 侧 DL=$(...) 不容被日志污染。
min_bytes = int(os.environ.get("MYSQL_RESTORE_MIN_BYTES", "2048"))
big = [(k, s) for k, s in items if s >= min_bytes]
if big:
    chosen = sorted(big, key=lambda ks: ks[0])[-1][0]
    skipped = len(items) - len(big)
    if skipped:
        print(f"[mysql-restore] 跳过 {skipped} 份疑似空库基线(<{min_bytes}B),"
              f"在 {len(big)} 份真数据备份中取最新 {chosen}", file=sys.stderr)
else:
    chosen = sorted(items, key=lambda ks: ks[0])[-1][0]
    print(f"[mysql-restore] 全部备份均 <{min_bytes}B(空库基线),退回取时间戳最新 {chosen}",
          file=sys.stderr)

dest = f"/tmp/mysql-restore-{os.path.basename(chosen)}"
s3.download_file(bucket, chosen, dest)
print(dest)
PY
)

if [ -z "$DL" ]; then
  echo "[mysql-restore] OSS 无备份(mysql-backup/ 为空),全新初始化"
  exit 0
fi

echo "[mysql-restore] 恢复 $(basename "$DL") → local mysql"
# 先走 socket(bootstrap 以 root 跑,容器内 /var/run/mysqld 对 root 可见,正常可通)。
# 手动在行云终端跑时 socket 目录 0700(mysqld user=mysql)对终端用户不可见,报
# ERROR 2002(13) EACCES —— 此时回退 root@127.0.0.1 TCP(root@localhost 可达)。
# 必须用 root 灌(不能用 dify@%):dump 含 DEFINER=root@localhost 的 routines/triggers/
# events,非 root 无 SUPER 会 definer 失败。
DBH=(--socket="$SOCK" -uroot -p"$DBP")
if ! mysql "${DBH[@]}" -e "SELECT 1" >/dev/null 2>&1; then
  echo "[mysql-restore] socket(root@$SOCK)不通,回退 root@127.0.0.1 TCP"
  DBH=(-h127.0.0.1 -P"$DB_PORT" -uroot -p"$DBP")
  mysql "${DBH[@]}" -e "SELECT 1" >/dev/null 2>&1 \
    || { echo "[mysql-restore] socket/TCP 均无法连接 mysql,放弃" >&2; exit 1; }
fi

gzip -dc "$DL" | mysql "${DBH[@]}"
rm -f "$DL"
echo "[mysql-restore] done"
