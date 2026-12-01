# ==================================================================
# AgentForge App Node 镜像(DinD · 行云部署形态)
#
## 镜像角色拆分见 docker/agent-forge/Dockerfile 头注。本角色:
#   - 进程:dockerd(DinD 内层)+ api/docker/entrypoint.sh MODE=agent_node
#     (python -m entrypoints.agent_node)+ sshd(行云终端通道)
#   - 职责:管理本机 App 容器(Runner)、代理 Runner SSE、向控制面 Redis/PG 心跳
#   - 行云无宿主 docker.sock 可挂(2026-11-09 控制台实例实测:/var/run/docker.sock 不存在,
#     但 CapBnd 全量 3fffffffff + pid1 CapEff 全量 + /dev 全暴露 = 实质特权容器)→
#     容器内自带 dockerd(DinD),Runner 容器是 dind 里的容器
#   - Runner 镜像供给:运行期 docker pull(import-runner.sh;来源 = 行云任务四独立
#     构建的 agent-runner 镜像,经 Harbor 集群内置 mirror 匿名拉取,自签 CA 由
#     dockerd --insecure-registry 定向豁免)。镜像内不再内嵌 rootfs tar——消灭了
#     runnerroot 与 agent-runner.Dockerfile 的双写隐患,镜像同步减重数 GB
#   - 持久化(2026-11-09 决策:首次部署先不挂卷,打通后再挂):
#     /export/docker(dind 数据,未挂则 dockerd 自动退化 vfs driver,功能可用但慢/废盘)
#     /export/agent-apps(App 工作区)、/data/dify-storage(privkeys 同步入口,777 兜底 crassus 可写)
#
# 平台重组规则同 console(git stage 置顶、COPY 不带 flag),FROM 写死 base tag。
# ==================================================================

FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS nodevenv

# 零自建底座(2026-11-14):自装 uv + Python 依赖构建工具链(与 console pydeps 同口径)。
# apt 源先切 mirrors.jd.com;python3-pip 仅用于 pip3 装 uv wheel(uv 静态二进制不挑 python)。
RUN find /etc/apt/sources.list.d -type f \( -name '*.list' -o -name '*.sources' \) -print0 2>/dev/null \
      | xargs -0 -r sed -i \
        -e 's|http://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|https://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|http://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|https://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
 && sed -i \
      -e 's|http://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|https://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|http://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|https://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      /etc/apt/sources.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      git g++ libmpfr-dev libmpc-dev libgmp-dev ca-certificates curl python3-pip \
 && rm -rf /var/lib/apt/lists/* \
 && pip3 install --no-cache-dir uv==0.8.9

# pypi 统一走京东内网源 mirrors.jd.com/pypi/simple(无 /web/,见 docker/agent-forge/Dockerfile 头注)
ARG UV_INDEX_URL="https://mirrors.jd.com/pypi/simple"

WORKDIR /app/api
COPY api/pyproject.toml api/uv.lock ./
COPY api/providers ./providers
# flask-restx vendored tarball(--frozen sync 需要,见 console 同口径)
COPY api/vendor ./vendor
# node 不跑 Claude 进程,剔除 claude-agent-sdk(免 91MB wheel)
RUN ok=0; for i in 1 2 3; do \
      uv sync --frozen --no-dev --no-editable --no-install-package claude-agent-sdk \
        ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "uv sync 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]


# ---------- production:node 容器本体(dind + supervisor + sshd) ----------
FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS production

ENV EDITION=SELF_HOSTED \
    DEPLOY_ENV=PRODUCTION \
    TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8 \
    MODE=agent_node \
    PATH=/usr/local/node/bin:$PATH \
    AGENT_APP_IMAGE=agentforge-runner:local

# apt 源换 mirrors.jd.com 同 console 同口径;装 dockerd(docker.io 自带 docker CLI)+ openssh-server
# 零自建底座(2026-11-14):叠加 node 运行库(supervisor/gettext-base/curl/fonts/media-types/libmagic/
# libgmp——node 跑全量 api venv,与控制面同集),不再依赖 ddks-alarm-base。
RUN find /etc/apt/sources.list.d -type f \( -name '*.list' -o -name '*.sources' \) -print0 2>/dev/null \
      | xargs -0 -r sed -i \
        -e 's|http://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|https://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|http://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
        -e 's|https://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
 && sed -i \
      -e 's|http://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|https://archive.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|http://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      -e 's|https://security.ubuntu.com/ubuntu|http://mirrors.jd.com/ubuntu|g' \
      /etc/apt/sources.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      supervisor gettext-base ca-certificates curl git \
      fonts-noto-cjk media-types libmagic1 libgmp-dev \
      docker.io \
      iptables \
      iproute2 \
      openssh-client \
      openssh-server \
 && mkdir -p /run/sshd \
 # Preserve the stock client configuration except for environment forwarding.
 && sed -i -E 's/^[[:space:]]*SendEnv[[:space:]].*/    SendEnv -*/' /etc/ssh/ssh_config \
 && sed -i \
      -e 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' \
      -e 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' \
      -e 's/^#\?PubkeyAuthentication.*/PubkeyAuthentication yes/' \
      /etc/ssh/sshd_config \
 && rm -rf /var/lib/apt/lists/*

ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

# node 进程运行态 root(dind 里管理 socket 需要宿主 dockerd 权限,容器本身是特权的)
# runner 容器内部 uid=1001(见 agent-runner.Dockerfile 的 user 安排)
ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=nodevenv ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

COPY api /app/api
RUN chown -R dify:dify /app/api && chmod +x /app/api/docker/entrypoint.sh

# DinD 编排配置 + 启动脚本
COPY docker/agent-node/dind-supervisord.conf /etc/supervisor/conf.d/dind.conf
# 统一 loader:与 console 镜像同源(entrypoint.dind.sh 与原 docker/agent-node/ 资产共用)
COPY docker/agent-forge/load-env-file.sh /app/bin/load-env-file.sh
COPY docker/agent-forge/logwrap.sh        /app/bin/logwrap.sh
COPY docker/agent-node/entrypoint.dind.sh  /app/bin/entrypoint.dind.sh
COPY docker/agent-node/import-runner.sh    /app/bin/import-runner.sh
COPY docker/agent-node/wait-runner.sh      /app/bin/wait-runner.sh
COPY docker/agent-node/health-server.py    /app/bin/health-server.py
RUN chmod +x /app/bin/*.sh

# 运行期目录骨架
#   /export/agent-apps    每 App 的工作区挂载点(未挂卷时,重建后清空)
#   /data/dify-storage    控制面 privkeys 同步入口(entrypoint 把 OPENDAL_FS_ROOT 指到它;
#                        777 让行云终端 crassus 可写——新建租户后要把控制面
#                        /app/api/storage/privkeys/<tenant>/ 同步到它的 privkeys/<tenant>/)
#   /export/docker        dind 数据目录(未挂卷时 dockerd 自动退 vfs driver,能跑但慢)
RUN mkdir -p /app/api/storage /export/agent-apps /data/dify-storage /export/docker \
 && chmod 777 /data/dify-storage /export/agent-apps \
 && chown -R dify:dify /app/api/storage

EXPOSE 22 80 8100 8110
ENTRYPOINT ["/bin/bash", "/app/bin/entrypoint.dind.sh"]
