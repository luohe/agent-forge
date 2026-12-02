#!/bin/bash
# AgentForge 全家桶镜像统一入口
#   无 MODE       → 控制面全家桶(env 默认值兜底 + 密钥自动落盘 + supervisord 拉起全部进程)
#   MODE 非空     → 转交 api/docker/entrypoint.sh(agent_node / agent_runner / job / 单进程模式)
set -e

# --- 统一配置入口:配置文件 loader ---
# 行云「配置文件」挂 /etc/agentforge/env(纯 KEY=VALUE;compose/本地 dev 无此文件即跳过)。
# 语义:文件只补「环境变量未设置」的键 → 优先级 平台 env KV > 配置文件 > 下文默认/自动
# 生成(.secrets)。loader 出口即环境变量:非 Python 进程(mysqld/redis/weaviate/
# plugin_daemon/web)与 Python(pydantic env 为最高优先级源)平等消费,pydantic 的 .env
# 槽位不参与此机制。
# 实现本体:/app/bin/load-env-file.sh(与 node 入口、备份/恢复运维脚本共用一份)
. /app/bin/load-env-file.sh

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
persist_secret PLUGIN_DAEMON_KEY
persist_secret PLUGIN_DIFY_INNER_API_KEY

# 数据层已外置至独立部署单元 docker/agent-data(2026-11-14 拆分,见 runbook §7.8):
# 控制面不再内嵌 mysqld/redis/weaviate,也不再自动生成这三组连接凭据。连接地址/端口/
# 账号/密码全部由行云「配置文件 /etc/agentforge/env」或「环境变量页」注入,缺一即
# 启动失败(尽早暴露错配,不再静默回退 127.0.0.1)。平台注入显式值时以平台为准。
export DB_TYPE=${DB_TYPE:-mysql}
: "${DB_HOST:?DB_HOST must be set (数据层外置,行云配置注入,见 .env.example)}"
export DB_HOST
: "${DB_PORT:?DB_PORT must be set (数据层外置)}"
export DB_PORT
export DB_USERNAME=${DB_USERNAME:-dify}
export DB_DATABASE=${DB_DATABASE:-dify}
export DB_PLUGIN_DATABASE=${DB_PLUGIN_DATABASE:-dify_plugin}
: "${DB_PASSWORD:?DB_PASSWORD must be set (数据层外置)}"
export DB_PASSWORD
: "${REDIS_HOST:?REDIS_HOST must be set (数据层外置)}"
export REDIS_HOST
: "${REDIS_PORT:?REDIS_PORT must be set (数据层外置)}"
export REDIS_PORT
export REDIS_DB=${REDIS_DB:-0}
: "${REDIS_PASSWORD:?REDIS_PASSWORD must be set (数据层外置)}"
export REDIS_PASSWORD
export CELERY_BROKER_URL=${CELERY_BROKER_URL:-redis://:${REDIS_PASSWORD}@${REDIS_HOST}:${REDIS_PORT}/1}

# 向量库(api 侧命名):当前部署仅支持 weaviate(数据层 agent-data 内嵌)。选其它在本阶段既无
# 对应存储实现、也无 bootstrap 健康检查 → 显式 fail-fast,不保留「可切换」的误导性默认。
export VECTOR_STORE=${VECTOR_STORE:-weaviate}
if [ "$VECTOR_STORE" != "weaviate" ]; then
  echo "[entrypoint] VECTOR_STORE=$VECTOR_STORE 当前部署不支持(仅 weaviate);如切换需同步实现对应存储的部署与 bootstrap 健康检查" >&2
  exit 1
fi
: "${WEAVIATE_ENDPOINT:?WEAVIATE_ENDPOINT must be set (数据层外置)}"
export WEAVIATE_ENDPOINT
: "${WEAVIATE_GRPC_ENDPOINT:?WEAVIATE_GRPC_ENDPOINT must be set (数据层外置)}"
export WEAVIATE_GRPC_ENDPOINT
: "${WEAVIATE_API_KEY:?WEAVIATE_API_KEY must be set (数据层外置)}"
export WEAVIATE_API_KEY

# 插件守护:同一容器内互访;转换两侧各自的变量命名
export PLUGIN_DAEMON_URL=${PLUGIN_DAEMON_URL:-http://127.0.0.1:5002}
export PLUGIN_DAEMON_UPSTREAM=${PLUGIN_DAEMON_UPSTREAM:-$PLUGIN_DAEMON_URL}
export SERVER_PORT=${SERVER_PORT:-5002}
export SERVER_KEY=${SERVER_KEY:-$PLUGIN_DAEMON_KEY}
export INNER_API_KEY_FOR_PLUGIN=${INNER_API_KEY_FOR_PLUGIN:-$PLUGIN_DIFY_INNER_API_KEY}
export DIFY_INNER_API_KEY=${DIFY_INNER_API_KEY:-$PLUGIN_DIFY_INNER_API_KEY}
export DIFY_INNER_API_URL=${DIFY_INNER_API_URL:-http://127.0.0.1:5001}
export PLUGIN_STORAGE_TYPE=${PLUGIN_STORAGE_TYPE:-local}
export PLUGIN_STORAGE_LOCAL_ROOT=${PLUGIN_STORAGE_LOCAL_ROOT:-/export/plugin_daemon/storage}
export PLUGIN_WORKING_PATH=${PLUGIN_WORKING_PATH:-/export/plugin_daemon/cwd}
export PLUGIN_INSTALLED_PATH=${PLUGIN_INSTALLED_PATH:-plugin}
export PLUGIN_PACKAGE_CACHE_PATH=${PLUGIN_PACKAGE_CACHE_PATH:-plugin_packages}
export PLUGIN_MEDIA_CACHE_PATH=${PLUGIN_MEDIA_CACHE_PATH:-assets}
export PLUGIN_REMOTE_INSTALLING_HOST=${PLUGIN_REMOTE_INSTALLING_HOST:-0.0.0.0}
export PLUGIN_REMOTE_INSTALLING_PORT=${PLUGIN_REMOTE_INSTALLING_PORT:-5003}
# 内部插件暂未签名。未显式配置时不强制验签；平台环境变量或配置文件设了值时以平台为准。
export FORCE_VERIFYING_SIGNATURE=${FORCE_VERIFYING_SIGNATURE:-false}
export MAX_PLUGIN_PACKAGE_SIZE=${MAX_PLUGIN_PACKAGE_SIZE:-52428800}
export PYTHON_ENV_INIT_TIMEOUT=${PYTHON_ENV_INIT_TIMEOUT:-120}
export PLUGIN_MAX_EXECUTION_TIMEOUT=${PLUGIN_MAX_EXECUTION_TIMEOUT:-600}
export DB_SSL_MODE=${DB_SSL_MODE:-disable}

# SSRF 出站代理:内嵌 squid 监听 127.0.0.1:3128,api/worker/beat 出站统一经此代理
# (应用层门禁 is_ssrf_proxy_configured() 要求两个协议 URL 都配齐;平台注入显式值时以平台为准)
export SSRF_PROXY_HTTP_URL=${SSRF_PROXY_HTTP_URL:-http://127.0.0.1:3128}
export SSRF_PROXY_HTTPS_URL=${SSRF_PROXY_HTTPS_URL:-http://127.0.0.1:3128}

# 账号与工作区:SSO 首次登录默认自动开通;平台 env KV 或配置文件可显式覆盖
export ALLOW_REGISTER=${ALLOW_REGISTER:-true}
export ALLOW_CREATE_WORKSPACE=${ALLOW_CREATE_WORKSPACE:-true}

# 存储与迁移:migration 由 bootstrap 程序统一执行,业务进程不再触发
export STORAGE_TYPE=${STORAGE_TYPE:-opendal}
export OPENDAL_SCHEME=${OPENDAL_SCHEME:-fs}
export OPENDAL_FS_ROOT=${OPENDAL_FS_ROOT:-storage}
export MIGRATION_ENABLED=false

# bind mount 产生的目录属主可能是 root,统一交回 dify(uid 1001)
mkdir -p /app/api/storage /app-data
chown -R dify:dify /app/api/storage /app-data 2>/dev/null || true

# 日志双写目录(supervisord 各程序经 logwrap.sh 追加到平台观测目录 /export;
# 777 让 dify/root 等不同 user 身份的 program 都能写。/export 不是持久卷。)
mkdir -p /export/logs && chmod 777 /export/logs

# 渲染单容器 nginx 配置
export NGINX_PORT=${NGINX_PORT:-80}
export NGINX_CLIENT_MAX_BODY_SIZE=${NGINX_CLIENT_MAX_BODY_SIZE:-100M}
envsubst '${NGINX_PORT} ${NGINX_CLIENT_MAX_BODY_SIZE} ${PLUGIN_DAEMON_UPSTREAM}' \
  < /app/nginx.conf.template > /app/nginx.conf

# 平台终端通道:生成缺失的 sshd host key(幂等,已存在则跳过),供 supervisord 的 sshd 使用
ssh-keygen -A >/dev/null 2>&1 || true

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/dify.conf
