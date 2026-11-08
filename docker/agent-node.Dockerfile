# ==================================================================
# AgentForge App Node 镜像(每 App 业务一台独立机器,systemd docker run 常驻)
#
# 镜像角色拆分见 docker/console.Dockerfile 头注。本角色:
#   - 进程:api/docker/entrypoint.sh 的 MODE=agent_node 分支
#     (python -m entrypoints.agent_node,aiohttp;容器化运行,挂 docker.sock)
#   - 职责:管理本机 App 容器(agent-runner 镜像)、代理 Runner SSE、向控制面
#     Redis 心跳;通过 docker SDK+挂载的 /var/run/docker.sock 操作容器
#   - 需要:venv(无 claude-agent-sdk;DB/Redis/docker/aiohttp 等)
#   - 不需要:web、内嵌数据层、supervisord/nginx、claude-code CLI、nltk/tiktoken
#   - 装法:宿主机 systemd(docker/agent-node/agent-node.service),docker run
#     --rm --name agent-node,镜像 env 注入控制面回连参数
#
# 平台重组规则同 console(git stage 置顶、COPY 不带 flag),FROM 写死 base tag。
# ==================================================================

FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS pydeps

# pypi 统一走京东内网源 mirrors.jd.com/pypi/simple(无 /web/,见 docker/console.Dockerfile 头注)
ARG UV_INDEX_URL="https://mirrors.jd.com/pypi/simple"

WORKDIR /app/api
COPY api/pyproject.toml api/uv.lock ./
COPY api/providers ./providers
# flask-restx vendored tarball(console.Dockerfile 同口径,--frozen sync 需要)
COPY api/vendor ./vendor
# node 不跑 Claude 进程,剔除 claude-agent-sdk(免 91MB wheel);外网兜底三重 console 同口径
RUN ok=0; for i in 1 2 3; do \
      uv sync --frozen --no-dev --no-editable --no-install-package claude-agent-sdk \
        ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "uv sync 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]


FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS production

ENV EDITION=SELF_HOSTED \
    DEPLOY_ENV=PRODUCTION \
    TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8 \
    MODE=agent_node \
    PATH=/usr/local/node/bin:$PATH

ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=pydeps --chown=dify:dify ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

# api 源码(entrypoints.agent_node)
COPY api /app/api
RUN chown -R dify:dify /app/api && chmod +x /app/api/docker/entrypoint.sh

# /app/api/storage 为 systemd unit 的只读挂载点(${AGENT_NODE_STORAGE_PATH}:/app/api/storage:ro)
RUN mkdir -p /app/api/storage /app-data && chown -R dify:dify /app/api/storage /app-data

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

ENTRYPOINT ["/bin/bash", "/app/api/docker/entrypoint.sh"]
