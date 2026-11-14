#!/bin/bash
# AgentForge 统一配置入口(loader,source 使用;勿直接执行)
#
# 消费方(四处,改它=四处同时改):
#   docker/agent-forge/entrypoint.sh        :控制面全家桶入口
#   docker/agent-node/entrypoint.dind.sh    :node 入口(镜像内 COPY 同源文件)
#   docker/agent-data/mysql-backup-oss.sh   :备份(数据层)
#   docker/agent-data/mysql-restore-oss.sh  :恢复(数据层)
#
# 语义:读 /etc/agentforge/env(纯 KEY=VALUE),只补「环境变量未设置」的键
#   → 优先级 行云 env KV > 配置文件 > 后续默认/自动生成。解析刻意朴素:
#   不支持引号语义/行内注释,# 开头整行注释与空行忽略,容忍 CRLF 与键名空白。
# 为何独立成文件:行云实例「终端」是独立 ssh shell,不带 entrypoint 进程树的环境;
#   运维脚本不 source 本文件就摸不到 DB/OSS 凭据。
AF_ENV_FILE="${AF_ENV_FILE:-/etc/agentforge/env}"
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
  echo "[load-env-file] 已加载 $AF_ENV_FILE"
fi
