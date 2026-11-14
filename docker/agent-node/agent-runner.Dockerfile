# ==================================================================
# AgentForge App Runner 镜像(每 App 一个容器,跑 Claude Agent SDK runtime)
#
# 镜像角色拆分见 docker/agent-forge/Dockerfile 头注。本角色:
#   - 进程:api/docker/entrypoint.sh 的 MODE=agent_runner 分支
#     (python -m entrypoints.agent_runner,aiohttp :8080)
#   - 由 App Node(docker/agent-node/Dockerfile)的 Node Agent 按需拉起
#   - 需要:venv 全量(**含 claude-agent-sdk**,直接起 SDK 子进程)+ claude-code CLI
#     (SDK spawn + hooks 直调 PATH)+ uv(node binary 由基础镜像提供,SDK 内嵌 CLI)
#   - 不需要:web、内嵌数据层、supervisord/nginx、nltk/tiktoken(知识库在控制面)
#
# 平台重组规则同 console(git stage 置顶、COPY 不带 flag),FROM 写死 base tag。
# ==================================================================

FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS pydeps

# 零自建底座(2026-11-14):自装 uv + 构建工具链(与 console pydeps 同口径)。
# apt 源先切 mirrors.jd.com;python3-pip 仅用于 pip3 装 uv wheel。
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
# runner 只装 [dependency-groups].runner 五个包(claude-agent-sdk+aiohttp+httpx
# 系列+zstandard;pydantic 走 SDK transitive);import closure 已验证:entrypoints/agent_runner
# 只 import aiohttp + core.agent_sdk.*,绝不触碰 configs/extensions/models/services。
# 不用 uv sync --frozen 全量——那样会把主依赖 47 + vdb 矩阵全灌进来(参见 pyproject
# comment "The Agent Runner image builds with uv sync --only-group runner");外网兜底三重 console 同口径
RUN ok=0; for i in 1 2 3; do \
      uv sync --frozen --no-dev --no-editable --only-group runner \
        ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "uv sync 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]


FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS production

# python -m entrypoints.agent_runner 靠 cwd 定位包(venv --no-editable 未装项目本体);
# 旧 docker import 供给链由 -c WORKDIR 兜底,pull 化后必须镜像自带——缺了即
# ModuleNotFoundError: No module named 'entrypoints'(2026-11-11 行云实踩)
WORKDIR /app/api

# 零自建底座(2026-11-14):runner 只跑 SDK runtime + claude-code CLI,不跑 web/数据层/
# supervisord/nginx,故只补 git(workspace 版本操作)+ curl/ca-certificates。apt 源先切 mirrors.jd.com。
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
 && apt-get install -y --no-install-recommends git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

ENV EDITION=SELF_HOSTED \
    DEPLOY_ENV=PRODUCTION \
    TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8 \
    MODE=agent_runner \
    PATH=/usr/local/node/bin:$PATH

# Claude Code CLI(SDK 子进程使用的内嵌 CLI 之外,agent runtime hooks 直调 PATH 版本)
# npm 源与仓根 .npmrc 同口径(京东内网源;production 阶段 cwd 无 .npmrc,故 CLI flag 显式)
ARG NPM_CONFIG_REGISTRY="http://registry.m.jd.com/"
RUN npm install -g @anthropic-ai/claude-code --registry="${NPM_CONFIG_REGISTRY}" \
 || { sleep 5; npm install -g @anthropic-ai/claude-code --registry="${NPM_CONFIG_REGISTRY}"; }

# 与 compose 形态一致的 uid 约定(agent runtime/claude subprocess 按 1001 写 /app-data)
ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=pydeps --chown=dify:dify ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

# api 源码(entrypoints.agent_runner)
COPY api /app/api
RUN chown -R dify:dify /app/api && chmod +x /app/api/docker/entrypoint.sh

# 运行期工作目录骨架:workspace(Agent 文件)+ claude(配置)+ storage(附件,Node 挂载)
RUN mkdir -p /app/api/storage /app-data/workspace /app-data/claude \
 && chown -R dify:dify /app/api/storage /app-data

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

EXPOSE 8080
ENTRYPOINT ["/bin/bash", "/app/api/docker/entrypoint.sh"]
