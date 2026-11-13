#!/bin/bash
# runner-import:把 Runner 镜像供给成 ${AGENT_APP_IMAGE}(默认 agentforge-runner:local)
#
# 供给方式(2026-11-11 起 pull 化,取代「镜像内嵌 rootfs tar + docker import」):
#   - 本地已有 ${AGENT_APP_IMAGE} → 跳过(挂了数据盘 /export/docker 的常态,重启秒过)
#   - 否则 docker pull ${AGENT_RUNNER_PULL_IMAGE} + retag。
#     AGENT_RUNNER_PULL_IMAGE = 行云任务四(agent-runner.Dockerfile)产物 tag;
#     Harbor 在运行集群是内置 mirror(自签占位 CA,匿名可读),TLS 豁免由 dockerd
#     --insecure-registry=hub.is.jd.com 定向放开(dind-supervisord.conf)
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
  : "${AGENT_RUNNER_PULL_IMAGE:?本地无 ${AGENT_APP_IMAGE} 且 AGENT_RUNNER_PULL_IMAGE 未设置——行云:/etc/agentforge/env 配任务四产物 tag;本地 dev:先 docker build -f docker/agent-node/agent-runner.Dockerfile -t ${AGENT_APP_IMAGE} .}"
  echo "[import-runner] pull ${AGENT_RUNNER_PULL_IMAGE} -> ${AGENT_APP_IMAGE}"
  docker pull "${AGENT_RUNNER_PULL_IMAGE}"
  docker tag "${AGENT_RUNNER_PULL_IMAGE}" "${AGENT_APP_IMAGE}"
  docker rmi "${AGENT_RUNNER_PULL_IMAGE}" >/dev/null || true
fi

touch /var/run/runner-ok
echo "[import-runner] done"
