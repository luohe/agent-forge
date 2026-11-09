#!/bin/bash
# AgentNode DinD 入口(行云部署形态)
# 只做轻量前置:目录、ssh host key、默认镜像 tag;然后进 supervisord 统一拉起。
set -e

export MODE="${MODE:-agent_node}"
export AGENT_APP_IMAGE="${AGENT_APP_IMAGE:-agentforge-runner:local}"

# --- 自愈保留:node 身份 + 自报地址自派生 ---
# 行云重建实例换 IP 是常态;AGENT_NODE_INTERNAL_URL 写死会导致 nodes 表被刷成死地址、
# 控制面调空气。这里容器启动时实时算(register 是 upsert,刷表即恢复),除非行云
# 绑了内网 LB 域名、想写死,才在 env 显式覆盖。AGENT_NODE_ID 同理取 hostname 兜底
# (行云实例名不变则身份不变,保证节点行归属、失效清理都对得上)。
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
