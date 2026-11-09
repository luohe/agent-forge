#!/bin/bash
# AgentNode DinD 入口(行云部署形态)
# 只做轻量前置:目录、ssh host key、默认镜像 tag;然后进 supervisord 统一拉起。
set -e

export MODE="${MODE:-agent_node}"
export AGENT_APP_IMAGE="${AGENT_APP_IMAGE:-agentforge-runner:local}"

# --- 配置收敛:行云侧只需填 CONSOLE_HOST(控制面实例内网 IP)+ 4 个密钥 ---
# 下面全部 ${VAR:-...} 兜底,行云上已配的同名变量一律优先
export CONSOLE_HOST="${CONSOLE_HOST:-}"
if [ -n "$CONSOLE_HOST" ]; then
  export DB_HOST="${DB_HOST:-$CONSOLE_HOST}"
  export REDIS_HOST="${REDIS_HOST:-$CONSOLE_HOST}"
  export PLUGIN_DAEMON_URL="${PLUGIN_DAEMON_URL:-http://$CONSOLE_HOST:5002}"
fi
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
