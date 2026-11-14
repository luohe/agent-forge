#!/bin/bash
set -e
APP_DATA_DIR="${APP_DATA_DIR:-/export/app-data}"
mkdir -p "${APP_DATA_DIR}/redis"
exec redis-server \
  --bind 0.0.0.0 \
  --protected-mode yes \
  --port "${REDIS_PORT:-6379}" \
  --requirepass "${REDIS_PASSWORD:?}" \
  --dir "${APP_DATA_DIR}/redis"
