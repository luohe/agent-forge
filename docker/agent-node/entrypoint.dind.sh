#!/bin/bash
# AgentNode DinD 入口(行云部署形态)
# 只做轻量前置:目录、ssh host key、默认镜像 tag;然后进 supervisord 统一拉起。
set -e

# --- 统一配置入口:配置文件 loader ---
# 行云「配置文件」挂 /etc/agentforge/env(纯 KEY=VALUE;本地 dev 无此文件即跳过)。文件只补
# 「环境变量未设置」的键 → 优先级:行云 env KV > 配置文件 > 下文默认/兜底派生。loader 出口
# 即环境变量,后续进程(含 Python,pydantic env 为最高优先级源)平等消费,*不依赖进程 cwd*。
# AGENT_NODE_PHYSICAL_ID、STORAGE_TYPE 等键因下方无条件兜底导出,历史上放 .env 会被盖死;走本 loader
# 则文件值先进 env、兜底自动让位,细长尾巴变量(DB/REDIS/PLUGIN/OSS 15 条)全部可入文件。
# AGENT_NODE_WORKSPACE_BACKUP_*(工作区灾难备份 4 条)与 JDCLOUD_OSS_* 同走此 file 通道进 node
# 进程环境,Python 侧自带默认值,此处不做兜底导出(避免把文件值盖死)。
# 实现本体:/app/bin/load-env-file.sh(与 console 入口、备份/恢复运维脚本共用一份)
. /app/bin/load-env-file.sh

export MODE="${MODE:-agent_node}"
export AGENT_APP_IMAGE="${AGENT_APP_IMAGE:-agentforge-runner:local}"

# --- 自愈保留:node 自报地址自派生;身份必须 env 固定 ---
# 行云重建实例换 IP 是常态;AGENT_NODE_INTERNAL_URL 写死会导致 nodes 表被刷成死地址、
# 控制面调空气。容器启动时实时算(register 是 upsert,刷表即恢复),除非行云绑了
# 内网 LB 域名、想写死,才在 env 显式覆盖。
# AGENT_NODE_PHYSICAL_ID 只是物理身份(资源标识):agent-node-logical-binding 后业务身份
# 是管理员绑定的逻辑节点 id,经 config-pull 下发;物理节点不再影响业务归属。hostname 兜底
# 因此是安全的——重建换名只是资源池里换了一条物理 identity,不会再产生旧时代的僵尸
# ONLINE 业务行(物理节点不建站,不钉 agent_app_instances.node_id)。行云部署仍建议 env
# 固定,便于资源池维度的稳定识别与清理。
# 行云「环境变量」已配的同名变量一律优先(${VAR:-...} 兜底语义)
export AGENT_NODE_PHYSICAL_ID="${AGENT_NODE_PHYSICAL_ID:-$(hostname)}"
if [ -z "${AGENT_NODE_INTERNAL_URL:-}" ]; then
  host_ip=$(hostname -i 2>/dev/null | awk '{print $1}')
  [ -n "$host_ip" ] && export AGENT_NODE_INTERNAL_URL="http://${host_ip}:8100"
fi

export AGENT_NODE_DOCKER_DATA_ROOT="${AGENT_NODE_DOCKER_DATA_ROOT:-/export/docker}"

mkdir -p /run/sshd \
         "${AGENT_NODE_DOCKER_DATA_ROOT}" \
         "${AGENT_NODE_APPS_ROOT:-/export/agent-apps}" \
         /data/dify-storage \
         /var/log/agentforge
chmod 777 /var/log/agentforge

# provider 凭据解密(ext_storage → opendal fs):缺省根指向 /data/dify-storage
# (777,行云终端 crassus 可写;privkeys 经「目录」通道同步进这个根下的 privkeys/<tenant>/)
export STORAGE_TYPE="${STORAGE_TYPE:-opendal}"
export OPENDAL_SCHEME="${OPENDAL_SCHEME:-fs}"
export OPENDAL_FS_ROOT="${OPENDAL_FS_ROOT:-/data/dify-storage}"

# 平台终端通道:生成缺失的 sshd host key(幂等)
ssh-keygen -A >/dev/null 2>&1 || true

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/dind.conf
