#!/bin/bash
# 等待 /app-data/.bootstrap-ok(migration 就绪;数据层建库建号由 agent-data data-init 完成)后再执行真正的命令
n=0
while [[ ! -f /app-data/.bootstrap-ok ]]; do
  n=$((n+1))
  if [[ $n -gt 300 ]]; then
    echo "[wait-bootstrap] timeout waiting for bootstrap"
    exit 1
  fi
  sleep 1
done
exec "$@"
