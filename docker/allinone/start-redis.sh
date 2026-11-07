#!/bin/bash
set -e
mkdir -p /app-data/redis
exec redis-server \
  --bind 0.0.0.0 \
  --protected-mode yes \
  --port "${REDIS_PORT:-6379}" \
  --requirepass "${REDIS_PASSWORD:?}" \
  --dir /app-data/redis
