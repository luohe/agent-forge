#!/bin/bash
# 等待 /app-data/.bootstrap-ok(库与 migration 就绪)后再执行真正的命令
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
