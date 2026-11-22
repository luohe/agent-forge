#!/bin/bash
# 内嵌 plugin_daemon:先 AutoMigrate(建 13 表到 dify_plugin),再起守护进程
# daemon 镜像原始 CMD: /app/commandline migrate && exec /app/main(等效复刻,supervisord 代管 tini 职责)
set -e
export HOME="${HOME:-/root}"
export GIN_MODE="${GIN_MODE:-release}"
export PLATFORM="${PLATFORM:-local}"
export UV_PATH="${UV_PATH:-/usr/local/bin/uv}"
# 锁死 uv:插件虚拟环境只用系统 python3.12(基础镜像自带),禁止托管 Python 下载
# —— 托管包唯一来源是 GitHub Releases,构建/运行环境均不可达;
# 缺这俩变量时 uv 会在运行期悄悄回头拉 github,表现为插件首次安装卡死。
export UV_PYTHON_PREFERENCE=system
export UV_PYTHON_DOWNLOADS=never
# 插件依赖默认打 pypi.org,线上出网超时,安装一直停在 starting。
# 与构建期一致走京东内网源。uv 0.8 认 UV_DEFAULT_INDEX;UV_INDEX_URL / PIP_* 留给
# 旧 uv 和 daemon 自己拼 -i 的路径。不要用 /pypi/web/simple/(302 降 http,uv 会卡住)。
export UV_DEFAULT_INDEX="${UV_DEFAULT_INDEX:-${UV_INDEX_URL:-https://mirrors.jd.com/pypi/simple}}"
export UV_INDEX_URL="${UV_INDEX_URL:-$UV_DEFAULT_INDEX}"
export PIP_INDEX_URL="${PIP_INDEX_URL:-$UV_DEFAULT_INDEX}"
export PIP_MIRROR_URL="${PIP_MIRROR_URL:-$UV_DEFAULT_INDEX}"
export TIKTOKEN_CACHE_DIR="${TIKTOKEN_CACHE_DIR:-/app/plugin_daemon/.tiktoken}"

mkdir -p "${PLUGIN_WORKING_PATH:-/app-data/plugin_daemon/cwd}" \
         "${PLUGIN_STORAGE_LOCAL_ROOT:-/app-data/plugin_daemon/storage}"

cd /app/plugin_daemon
./commandline migrate
exec /app/plugin_daemon/main
