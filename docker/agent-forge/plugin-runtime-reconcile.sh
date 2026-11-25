#!/bin/bash
# 控制面起来后，把丢失的插件包放回 daemon 正在扫描的目录，由它自己拉起沙箱。不改 daemon，也不卸载。
set -e
cd /app/api
exec python -m core.plugin.runtime_reconcile
