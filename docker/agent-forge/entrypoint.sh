#!/bin/bash
# AgentForge 全家桶镜像统一入口
#   无 MODE       → 控制面全家桶(env 默认值兜底 + 密钥自动落盘 + supervisord 拉起全部进程)
#   MODE 非空     → 转交 api/docker/entrypoint.sh(agent_node / agent_runner / job / 单进程模式)
set -e

# --- 统一配置入口:配置文件 loader(两个角色镜像同款,docker/agent-node/entrypoint.dind.sh 同步维护) ---
# 行云「配置文件」挂 /etc/agentforge/env(纯 KEY=VALUE;compose/本地 dev 无此文件即跳过)。
# 语义:文件只补「环境变量未设置」的键 → 优先级 平台 env KV > 配置文件 > 下文默认/自动
# 生成(.secrets)。loader 出口即环境变量:非 Python 进程(mysqld/redis/weaviate/
# plugin_daemon/web)与 Python(pydantic env 为最高优先级源)平等消费,pydantic 的 .env
# 槽位不参与此机制。文件解析刻意朴素:不支持引号语义/行内注释,密钥按 §1.3 约定纯字母数字。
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

if [[ -n "${MODE:-}" ]]; then
  exec /bin/bash /app/api/docker/entrypoint.sh "$@"
fi

# --- 控制面全家桶:配置收口 ---
# 优先级:平台「环境变量」页 > 配置文件 /etc/agentforge/env(上方 loader) >
# 镜像自动生成并落盘的随机值(/app-data/.secrets,有持久卷时可跨重建保持) > 内置默认值。
# ⚠ 配置文件和 env 页都不配时,换实例重建后自动生成的密钥会变化(登录态/加密数据失效),
#   正式使用前请把 §1.3 生成的强随机值固定进 /etc/agentforge/env。

persist_secret() {
  # persist_secret <ENV_NAME>:为空/未设置时,从 /app-data/.secrets 读或生成(纯字母数字,免 SQL/shell 引号问题)
  local name="$1"
  if [[ -n "${!name:-}" ]]; then return 0; fi
  local f="/app-data/.secrets/$name"
  mkdir -p /app-data/.secrets
  if [[ -f "$f" ]]; then
    export "$name=$(cat "$f")"
    return 0
  fi
  local v
  v=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)
  echo -n "$v" > "$f"
  chmod 600 "$f"
  export "$name=$v"
  echo "[entrypoint] auto-generated $name (persisted at $f;建议在平台配置管理中固定)"
}

persist_secret SECRET_KEY
persist_secret DB_PASSWORD
persist_secret REDIS_PASSWORD
persist_secret PLUGIN_DAEMON_KEY
persist_secret PLUGIN_DIFY_INNER_API_KEY
persist_secret WEAVIATE_API_KEY

# 内嵌数据层:容器内 127.0.0.1 闭环(App Node 跨机回连走实例内网 IP 的 3306/6379/5002,
# mysqld/redis 已按 0.0.0.0 监听;平台注入显式值时以平台为准)
export DB_TYPE=${DB_TYPE:-mysql}
export DB_HOST=${DB_HOST:-127.0.0.1}
export DB_PORT=${DB_PORT:-3306}
export DB_USERNAME=${DB_USERNAME:-dify}
export DB_DATABASE=${DB_DATABASE:-dify}
export DB_PLUGIN_DATABASE=${DB_PLUGIN_DATABASE:-dify_plugin}
export REDIS_HOST=${REDIS_HOST:-127.0.0.1}
export REDIS_PORT=${REDIS_PORT:-6379}
export REDIS_DB=${REDIS_DB:-0}
export CELERY_BROKER_URL=${CELERY_BROKER_URL:-redis://:${REDIS_PASSWORD}@127.0.0.1:${REDIS_PORT}/1}

# 向量库(api 侧命名)
export VECTOR_STORE=${VECTOR_STORE:-weaviate}
export WEAVIATE_ENDPOINT=${WEAVIATE_ENDPOINT:-http://127.0.0.1:8080}
export WEAVIATE_GRPC_ENDPOINT=${WEAVIATE_GRPC_ENDPOINT:-grpc://127.0.0.1:50051}

# 插件守护:同一容器内互访;转换两侧各自的变量命名
export PLUGIN_DAEMON_URL=${PLUGIN_DAEMON_URL:-http://127.0.0.1:5002}
export PLUGIN_DAEMON_UPSTREAM=${PLUGIN_DAEMON_UPSTREAM:-$PLUGIN_DAEMON_URL}
export SERVER_PORT=${SERVER_PORT:-5002}
export SERVER_KEY=${SERVER_KEY:-$PLUGIN_DAEMON_KEY}
export INNER_API_KEY_FOR_PLUGIN=${INNER_API_KEY_FOR_PLUGIN:-$PLUGIN_DIFY_INNER_API_KEY}
export DIFY_INNER_API_KEY=${DIFY_INNER_API_KEY:-$PLUGIN_DIFY_INNER_API_KEY}
export DIFY_INNER_API_URL=${DIFY_INNER_API_URL:-http://127.0.0.1:5001}
export PLUGIN_STORAGE_TYPE=${PLUGIN_STORAGE_TYPE:-local}
export PLUGIN_STORAGE_LOCAL_ROOT=${PLUGIN_STORAGE_LOCAL_ROOT:-/app-data/plugin_daemon/storage}
export PLUGIN_WORKING_PATH=${PLUGIN_WORKING_PATH:-/app-data/plugin_daemon/cwd}
export PLUGIN_INSTALLED_PATH=${PLUGIN_INSTALLED_PATH:-plugin}
export PLUGIN_PACKAGE_CACHE_PATH=${PLUGIN_PACKAGE_CACHE_PATH:-plugin_packages}
export PLUGIN_MEDIA_CACHE_PATH=${PLUGIN_MEDIA_CACHE_PATH:-assets}
export PLUGIN_REMOTE_INSTALLING_HOST=${PLUGIN_REMOTE_INSTALLING_HOST:-0.0.0.0}
export PLUGIN_REMOTE_INSTALLING_PORT=${PLUGIN_REMOTE_INSTALLING_PORT:-5003}
export FORCE_VERIFYING_SIGNATURE=${FORCE_VERIFYING_SIGNATURE:-true}
export MAX_PLUGIN_PACKAGE_SIZE=${MAX_PLUGIN_PACKAGE_SIZE:-52428800}
export PYTHON_ENV_INIT_TIMEOUT=${PYTHON_ENV_INIT_TIMEOUT:-120}
export PLUGIN_MAX_EXECUTION_TIMEOUT=${PLUGIN_MAX_EXECUTION_TIMEOUT:-600}
export DB_SSL_MODE=${DB_SSL_MODE:-disable}

# 存储与迁移:migration 由 bootstrap 程序统一执行,业务进程不再触发
export STORAGE_TYPE=${STORAGE_TYPE:-opendal}
export OPENDAL_SCHEME=${OPENDAL_SCHEME:-fs}
export OPENDAL_FS_ROOT=${OPENDAL_FS_ROOT:-storage}
export MIGRATION_ENABLED=false

# bind mount 产生的目录属主可能是 root,统一交回 dify(uid 1001)
mkdir -p /app/api/storage /app-data
chown -R dify:dify /app/api/storage /app-data 2>/dev/null || true

# 渲染单容器 nginx 配置
export NGINX_PORT=${NGINX_PORT:-80}
export NGINX_CLIENT_MAX_BODY_SIZE=${NGINX_CLIENT_MAX_BODY_SIZE:-100M}
envsubst '${NGINX_PORT} ${NGINX_CLIENT_MAX_BODY_SIZE} ${PLUGIN_DAEMON_UPSTREAM}' \
  < /app/nginx.conf.template > /app/nginx.conf

# 平台终端通道:生成缺失的 sshd host key(幂等,已存在则跳过),供 supervisord 的 sshd 使用
ssh-keygen -A >/dev/null 2>&1 || true

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/dify.conf
