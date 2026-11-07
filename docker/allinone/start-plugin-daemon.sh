#!/bin/bash
# 内嵌 plugin_daemon:先 AutoMigrate(建 13 表到 dify_plugin),再起守护进程
# daemon 镜像原始 CMD: /app/commandline migrate && exec /app/main(等效复刻,supervisord 代管 tini 职责)
set -e
export HOME="${HOME:-/root}"
export GIN_MODE="${GIN_MODE:-release}"
export PLATFORM="${PLATFORM:-local}"
export UV_PATH="${UV_PATH:-/usr/local/bin/uv}"
export TIKTOKEN_CACHE_DIR="${TIKTOKEN_CACHE_DIR:-/app/plugin_daemon/.tiktoken}"

mkdir -p "${PLUGIN_WORKING_PATH:-/app-data/plugin_daemon/cwd}" \
         "${PLUGIN_STORAGE_LOCAL_ROOT:-/app-data/plugin_daemon/storage}"

cd /app/plugin_daemon
./commandline migrate
exec /app/plugin_daemon/main
