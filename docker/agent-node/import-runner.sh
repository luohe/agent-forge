#!/bin/bash
# runner-import:把构建期打进镜像的 runner rootfs import 成 AGENT_APP_IMAGE
# 已存在就跳过(挂载 /var/lib/docker 的场景不会因重启重复 import);
# 完成后落 /var/run/runner-ok,agent-node 程序要这个 marker 才起
set -e

for i in $(seq 1 60); do
  docker info >/dev/null 2>&1 && break
  echo "[import-runner] dockerd 尚未就绪(${i}/60),2s 后重试"
  sleep 2
done
docker info >/dev/null

: "${AGENT_APP_IMAGE:?AGENT_APP_IMAGE 未设置}"

if docker image inspect "${AGENT_APP_IMAGE}" >/dev/null 2>&1; then
  echo "[import-runner] ${AGENT_APP_IMAGE} 已存在,跳过"
else
  echo "[import-runner] 从 /opt/runner-rootfs.tar.gz import -> ${AGENT_APP_IMAGE}"
  docker import \
    -c 'USER dify' \
    -c 'WORKDIR /app/api' \
    -c 'EXPOSE 8080' \
    -c 'ENV MODE=agent_runner EDITION=SELF_HOSTED DEPLOY_ENV=PRODUCTION TZ=UTC LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONIOENCODING=utf-8 VIRTUAL_ENV=/app/api/.venv PATH=/app/api/.venv/bin:/usr/local/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' \
    -c 'ENTRYPOINT ["/bin/bash", "/app/api/docker/entrypoint.sh"]' \
    /opt/runner-rootfs.tar.gz "${AGENT_APP_IMAGE}"
fi

touch /var/run/runner-ok
echo "[import-runner] done"
