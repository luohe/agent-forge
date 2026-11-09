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
#   - Runner 镜像供给:构建期把完整 rootfs 打进本镜像(runnerroot 阶段),
#     运行期 docker import 一盘即得;不依赖行云单独的 runner 构建任务,
#     也不需要 node 容器运行时联网拉 Harbor
#   - 持久化(2026-11-09 决策:首次部署先不挂卷,打通后再挂):
#     /var/lib/docker(dind 数据,未挂则 dockerd 自动退化 vfs driver,功能可用但慢/废盘)
#     /data/agent-apps(App 工作区)、/data/dify-storage(privkeys 同步入口,777 兜底 crassus 可写)
#
# 平台重组规则同 console(git stage 置顶、COPY 不带 flag),FROM 写死 base tag。
# ==================================================================

FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS nodevenv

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


# ---------- runner rootfs:与 docker/agent-node/agent-runner.Dockerfile 保持同构 ----------
# 该 stage 的产物表现为 /runner-rootfs.tar.gz(完整 ubuntu + venv + claude-code + api);
# 运行期由 docker/agent-node/import-runner.sh docker import 成 AGENT_APP_IMAGE。
# ⚠ 内容与 agent-runner.Dockerfile 保持一致(将来修改两边各改就能,或共用脚本化 stage)
FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS runnervenv

ARG UV_INDEX_URL="https://mirrors.jd.com/pypi/simple"

WORKDIR /app/api
COPY api/pyproject.toml api/uv.lock ./
COPY api/providers ./providers
COPY api/vendor ./vendor
# runner 只装 [dependency-groups].runner 五个包,见 docker/agent-node/agent-runner.Dockerfile 头注
RUN ok=0; for i in 1 2 3; do \
      uv sync --frozen --no-dev --no-editable --only-group runner \
        ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "uv sync 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]


FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS runnerroot

# claude-code CLI(SDK 子进程 + runtime hooks 直接调 PATH)
ARG NPM_CONFIG_REGISTRY="http://registry.m.jd.com/"
RUN npm install -g @anthropic-ai/claude-code --registry="${NPM_CONFIG_REGISTRY}" \
 || { sleep 5; npm install -g @anthropic-ai/claude-code --registry="${NPM_CONFIG_REGISTRY}"; }

ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=runnervenv --chown=dify:dify ${VIRTUAL_ENV} ${VIRTUAL_ENV}

COPY api /app/api
RUN chown -R dify:dify /app/api && chmod +x /app/api/docker/entrypoint.sh \
 && mkdir -p /app/api/storage /app-data/workspace /app-data/claude \
 && chown -R dify:dify /app/api/storage /app-data

# rootfs 打包:排除 buildkit 运行时挂载的 proc/sys/dev/tmp 内容(目录本体保留,
# docker import 重建目录不存在容器会缺 /tmp);
# 输出先落 /tmp(已被排除,不归档),tar 完再 mv 回根;
# tar rc≤1 显式容忍:BuildKit RUN 沙箱动态挂 /etc/hosts、/etc/resolv.conf,打包期间
# / 的目录 mtime 会被平台自身改动,GNU tar 报 “file changed as we read it” 且退 1
# (触发是竞态:曾 127s 才炸,也曾秒炸;--warning=no-file-changed 实测只压消息不改
# 退出码,无用)。此期间无他进程写 fs,快照内容一致,变的只是目录元数据,rc=1 安全;
# rc≥2 才是真错误(磁盘满/读失败),照常失败
RUN cd /; \
    tar \
      --exclude='./proc/*' --exclude='./sys/*' --exclude='./dev/*' --exclude='./tmp/*' \
      -czf /tmp/runner-rootfs.tar.gz .; rc=$?; \
    [ "$rc" -le 1 ] || { echo "tar 致命错误 rc=$rc"; exit "$rc"; }; \
    mv /tmp/runner-rootfs.tar.gz /runner-rootfs.tar.gz


# ---------- production:node 容器本体(dind + supervisor + sshd) ----------
FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS production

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
      docker.io \
      iptables \
      iproute2 \
      openssh-server \
 && mkdir -p /run/sshd \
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
# runner 容器内部仍 uid=1001(上面 runnerroot 的 user 安排)
ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=nodevenv ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

COPY api /app/api
RUN chown -R dify:dify /app/api && chmod +x /app/api/docker/entrypoint.sh

# runner rootfs,运行期由 import-runner.sh 一键 import 成 AGENT_APP_IMAGE
COPY --from=runnerroot /runner-rootfs.tar.gz /opt/runner-rootfs.tar.gz

# DinD 编排配置 + 启动脚本
COPY docker/agent-node/dind-supervisord.conf /etc/supervisor/conf.d/dind.conf
# 统一 loader:与 console 镜像同源(entrypoint.dind.sh 与原 docker/agent-node/ 资产共用)
COPY docker/agent-forge/load-env-file.sh /app/bin/load-env-file.sh
COPY docker/agent-node/entrypoint.dind.sh  /app/bin/entrypoint.dind.sh
COPY docker/agent-node/import-runner.sh    /app/bin/import-runner.sh
COPY docker/agent-node/wait-runner.sh      /app/bin/wait-runner.sh
COPY docker/agent-node/health-server.py    /app/bin/health-server.py
RUN chmod +x /app/bin/*.sh

# 运行期目录骨架
#   /data/agent-apps      每 App 的工作区挂载点(未挂卷时,重建后清空)
#   /data/dify-storage    控制面 privkeys 同步入口(entrypoint 把 OPENDAL_FS_ROOT 指到它;
#                        777 让行云终端 crassus 可写——新建租户后要把控制面
#                        /app/api/storage/privkeys/<tenant>/ 同步到它的 privkeys/<tenant>/)
#   /var/lib/docker       dind 数据目录(未挂卷时 dockerd 自动退 vfs driver,能跑但慢)
RUN mkdir -p /app/api/storage /data/agent-apps /data/dify-storage /var/lib/docker \
 && chmod 777 /data/dify-storage /data/agent-apps \
 && chown -R dify:dify /app/api/storage

EXPOSE 22 80 8100 8110
ENTRYPOINT ["/bin/bash", "/app/bin/entrypoint.dind.sh"]
