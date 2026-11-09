#!/bin/bash
# agent-node 程序的启动闸:等 runner-import 落 marker 后,再把入口交给
# 标准 api entrypoint(MODE=agent_node → python -m entrypoints.agent_node)
set -e

while [ ! -f /var/run/runner-ok ]; do
  sleep 2
done

exec /bin/bash /app/api/docker/entrypoint.sh "$@"
