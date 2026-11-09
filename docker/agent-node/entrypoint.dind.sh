#!/bin/bash
# AgentNode DinD 入口(行云部署形态)
# 只做轻量前置:目录、ssh host key、默认镜像 tag;然后进 supervisord 统一拉起。
set -e

# --- 统一配置入口:配置文件 loader(两个角色镜像同款,docker/agent-forge/entrypoint.sh 同步维护) ---
# 行云「配置文件」挂 /etc/agentforge/env(纯 KEY=VALUE;本地 dev 无此文件即跳过)。文件只补
# 「环境变量未设置」的键 → 优先级:行云 env KV > 配置文件 > 下文默认/兜底派生。loader 出口
# 即环境变量,后续进程(含 Python,pydantic env 为最高优先级源)平等消费,*不依赖进程 cwd*。
# AGENT_NODE_ID、STORAGE_TYPE 等键因下方无条件兜底导出,历史上放 .env 会被盖死;走本 loader
# 则文件值先进 env、兜底自动让位,细长尾巴变量(DB/REDIS/PLUGIN/OSS 15 条)全部可入文件。
AF_ENV_FILE=/etc/agentforge/env
if [ -f "$AF_ENV_FILE" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}                        # 容忍 Windows 粘贴的 CRLF
    case "$line" in ''|\#*) continue ;; esac  # 空行 / 整行注释
    k=${line%%=*}; v=${line#*=}
    [ "$k" = "$v" ] && continue               # 无 '=' 的行
    k=$(printf '%s' "$k" | tr -d '[:space:]') # 键去空白;值原样保留(可能含 @ : / 等)
    [ -n "$k" ] || continue
    [ -z "${!k:-}" ] && export "$k=$v"
  done < "$AF_ENV_FILE"
  echo "[entrypoint] 已加载配置文件 $AF_ENV_FILE"
fi

export MODE="${MODE:-agent_node}"
export AGENT_APP_IMAGE="${AGENT_APP_IMAGE:-agentforge-runner:local}"

# --- 自愈保留:node 自报地址自派生;身份必须 env 固定 ---
# 行云重建实例换 IP 是常态;AGENT_NODE_INTERNAL_URL 写死会导致 nodes 表被刷成死地址、
# 控制面调空气。容器启动时实时算(register 是 upsert,刷表即恢复),除非行云绑了
# 内网 LB 域名、想写死,才在 env 显式覆盖。
# AGENT_NODE_ID 是 nodes 表主键、且被 agent_app_instances.node_id 钉死;下行 hostname
# 兜底仅供本地便利(行云实例名带序号,重建换名即换身份:旧行僵尸 ONLINE、旧身份名下
# App 实例不会被失效清理)。行云部署必须在 env 固定 AGENT_NODE_ID,不吃兜底。
# 行云「环境变量」已配的同名变量一律优先(${VAR:-...} 兜底语义)
export AGENT_NODE_ID="${AGENT_NODE_ID:-$(hostname)}"
if [ -z "${AGENT_NODE_INTERNAL_URL:-}" ]; then
  host_ip=$(hostname -i 2>/dev/null | awk '{print $1}')
  [ -n "$host_ip" ] && export AGENT_NODE_INTERNAL_URL="http://${host_ip}:8100"
fi

mkdir -p /run/sshd \
         /var/lib/docker \
         "${AGENT_NODE_APPS_ROOT:-/data/agent-apps}" \
         /data/dify-storage

# provider 凭据解密(ext_storage → opendal fs):缺省根指向 /data/dify-storage
# (777,行云终端 crassus 可写;privkeys 经「目录」通道同步进这个根下的 privkeys/<tenant>/)
export STORAGE_TYPE="${STORAGE_TYPE:-opendal}"
export OPENDAL_SCHEME="${OPENDAL_SCHEME:-fs}"
export OPENDAL_FS_ROOT="${OPENDAL_FS_ROOT:-/data/dify-storage}"

# 平台终端通道:生成缺失的 sshd host key(幂等)
ssh-keygen -A >/dev/null 2>&1 || true

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/dind.conf
