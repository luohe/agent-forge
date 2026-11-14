#!/bin/bash
# AgentForge 数据层入口(mysqld + redis + weaviate + 每日 OSS 备份)
# 与控制面 agent-forge 分工:本容器只跑状态存储与数据运维,不跑任何应用代码;
# 建库/建号/OSS 恢复由 data-init.sh(一次性)承担,迁移在控制面 bootstrap.sh(连外部 MySQL)。
set -e

# --- 统一配置入口:配置文件 loader(与控制面/node 同源) ---
# 行云「配置文件」挂 /etc/agentforge/env(纯 KEY=VALUE;本地 dev 无此文件即跳过)。文件只补
# 「环境变量未设置」的键 → 优先级:行云 env KV > 配置文件 > 下文默认。
. /app/bin/load-env-file.sh

# 数据目录根(平台分配的工作区根路径;默认 /export/app-data,行云配置文件/环境变量可覆盖,
# 各程序所有数据/日志/标记统一铺在该根下,不直接散落工作区)
export APP_DATA_DIR=${APP_DATA_DIR:-/export/app-data}

# 数据层三把密钥:与控制面「连接凭据」同值共享(控制面按同样值连接本容器)。
# 不自动生成:若本容器自行随机,控制面无从得知密码 → 无法连接。故缺一即启动失败,
# 强制两侧配置文件(docker/agent-data/.env.example 与 docker/agent-forge/.env.example)
# 贴入同值(runbook §1.3 生成的那批)。
: "${DB_PASSWORD:?DB_PASSWORD must be set (与控制面同值,行云配置注入)}"
export DB_PASSWORD
: "${REDIS_PASSWORD:?REDIS_PASSWORD must be set (与控制面同值)}"
export REDIS_PASSWORD
: "${WEAVIATE_API_KEY:?WEAVIATE_API_KEY must be set (与控制面同值)}"
export WEAVIATE_API_KEY

# 内嵌数据层:监听 0.0.0.0,供控制面/App Node 从另一实例跨机回连
export DB_TYPE=${DB_TYPE:-mysql}
export DB_PORT=${DB_PORT:-3306}
export DB_USERNAME=${DB_USERNAME:-dify}
export DB_DATABASE=${DB_DATABASE:-dify}
export DB_PLUGIN_DATABASE=${DB_PLUGIN_DATABASE:-dify_plugin}
export REDIS_PORT=${REDIS_PORT:-6379}

# 向量库(weaviate 内嵌;env 命名与 start-weaviate.sh / 控制面 api 侧 WEAVIATE_* 对齐)
export WEAVIATE_PERSISTENCE_DATA_PATH=${WEAVIATE_PERSISTENCE_DATA_PATH:-${APP_DATA_DIR}/weaviate}
export WEAVIATE_QUERY_DEFAULTS_LIMIT=${WEAVIATE_QUERY_DEFAULTS_LIMIT:-25}
export WEAVIATE_AUTHENTICATION_ANONYMOUS_ACCESS_ENABLED=${WEAVIATE_AUTHENTICATION_ANONYMOUS_ACCESS_ENABLED:-false}
export WEAVIATE_DEFAULT_VECTORIZER_MODULE=${WEAVIATE_DEFAULT_VECTORIZER_MODULE:-none}
export WEAVIATE_AUTHENTICATION_APIKEY_ENABLED=${WEAVIATE_AUTHENTICATION_APIKEY_ENABLED:-true}
export WEAVIATE_AUTHENTICATION_APIKEY_USERS=${WEAVIATE_AUTHENTICATION_APIKEY_USERS:-agentforge@local}
export WEAVIATE_AUTHORIZATION_ADMINLIST_ENABLED=${WEAVIATE_AUTHORIZATION_ADMINLIST_ENABLED:-true}
export WEAVIATE_AUTHORIZATION_ADMINLIST_USERS=${WEAVIATE_AUTHORIZATION_ADMINLIST_USERS:-agentforge@local}
export WEAVIATE_DISABLE_TELEMETRY=${WEAVIATE_DISABLE_TELEMETRY:-false}
export WEAVIATE_PORT=${WEAVIATE_PORT:-8080}

# 数据目录属主(mysqld 以 mysql、redis/weaviate 以 dify 跑;bind mount 进来可能是 root)
mkdir -p "${APP_DATA_DIR}"/mysql "${APP_DATA_DIR}"/redis "${APP_DATA_DIR}"/weaviate "${APP_DATA_DIR}"/logs
chown -R mysql:mysql "${APP_DATA_DIR}"/mysql 2>/dev/null || true
chown -R dify:dify "${APP_DATA_DIR}"/redis "${APP_DATA_DIR}"/weaviate 2>/dev/null || true
chmod 777 "${APP_DATA_DIR}"/logs

# 平台终端通道:生成缺失的 sshd host key(幂等)
ssh-keygen -A >/dev/null 2>&1 || true

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/dify.conf
