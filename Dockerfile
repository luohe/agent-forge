# ==================================================================
# AgentForge 应用镜像(薄应用层,重资产在定制基础镜像)
#
# 供行云部署「镜像构建」任务使用:Dockerfile路径=Dockerfile(仓库根)
# 基础镜像 = agentforge-images 仓根 Dockerfile 经平台「基础镜像构建」的产物
# (只含公共能力:mysql-server/redis-server/supervisor/工具链;claude-code CLI、
# weaviate、plugin_daemon 等业务资产在本文件的 production 阶段,置代码 COPY 之前吃缓存)。
# 三处 FROM 直接写死产物 tag,与构建表单「自定义基础镜像」选项保持同步(理由见下)。
#
# 平台部署形态: 行云部署按「单实例应用」起这一个容器,内嵌
#   mysqld + redis + weaviate + plugin_daemon 由 supervisord 随同拉起,
#   首启自动初始化数据目录、建库(138 表 flask migration + 13 表 daemon AutoMigrate),
#   零人工步骤。密钥未注入时自动生成并落盘 /app-data/.secrets(见部署方案 §4.2)。
#
# 运行形态:
#   - 不带 MODE 启动   → 控制面全家桶(见 docker/allinone/)
#   - MODE=agent_node  → 单进程 App Node(systemd 用法,见 docker/agent-node/)
#   - MODE=agent_runner→ 单进程 App 容器运行时(由 App Node 拉起)
# 其余 MODE(api/worker/beat/job/migration)直接对应 api/docker/entrypoint.sh。
# ==================================================================

# 基础镜像三处 FROM 直接写死产物 tag,不用 ARG 变量:
# 行云「镜像构建」在重组时注入 git stage 置顶,文件头 ARG 会被顶成 stage 内作用域,
# ${BASE_IMAGE} 在 FROM 中变成未声明变量→构建失败(2026-11-08 首建实锤);
# 平台会把最终 stage 的 FROM 替换为表单所选「自定义基础镜像」,此处写死与表单保持一致即可。
# 任务一重建出新 tag 后,本文件三处 FROM 与行云表单同步更新。
#
# 平台重组规则(同次实锤):无 flag 的「COPY src dst」被重写为
# 「COPY --from=git /workspace/source/src dst」,而带 --chown/--chmod flag 的 COPY 原样
# 保留——build context 里只有 Dockerfile,带 flag 的源码 COPY 必炸。
# ⇒ 本文约定:源码 COPY 一律不带 flag,权限用随后 RUN 补齐。

# ---------- 业务专属外置资产(平台内网需能拉到;标签与 compose 现网定义一致) ----------
# 上游原名 semitechnologies/weaviate:1.27.0、langgenius/dify-plugin-daemon:0.6.3-local;
# 构建机 docker.io 直连超时且 daemon 无 mirror(fromprobe 实锤),
# 由 agentforge-images/manage.sh push 搬进 hub.is.jd.com/ddks-web-infra 后引用内网地址。
FROM hub.is.jd.com/ddks-web-infra/weaviate:1.27.0 AS weaviate
FROM hub.is.jd.com/ddks-web-infra/dify-plugin-daemon:0.6.3-local AS plugindaemon

# ---------- 阶段一:Python 依赖(uv 与构建工具链在基础镜像中) ------------
FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS pydeps

# pypi 默认走官方源(构建机 netprobe 实测 pypi.org 200 + files.pythonhosted.org 可达);
# 外网被拦时用 --build-arg UV_INDEX_URL=https://mirrors.jd.com/pypi/web/simple 切内网镜像
ARG UV_INDEX_URL=""

WORKDIR /app/api
COPY api/pyproject.toml api/uv.lock ./
COPY api/providers ./providers
RUN uv sync --frozen --no-dev --no-editable ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"}


# ---------- 阶段二:Web 构建 ------------
FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS webbuild

ENV PNPM_HOME=/pnpm
# 基础镜像 node 装在 /usr/local/node,只给 node/npm/npx 做了 /usr/local/bin 软链;
# corepack 及 npm -g 装出的 shim(如 claude)都落在 /usr/local/node/bin,须补 PATH(首建实锤)
ENV PATH=$PNPM_HOME:/usr/local/node/bin:$PATH
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

# npm/pnpm 默认走官方源(registry.npmjs.org 实测 200);
# ⚠ 内网镜像 mirrors.jd.com/npm 的 metadata tarball 指针泄露 Nexus 内机名 backend8091(NXDOMAIN),
#   仅作应急:--build-arg NPM_CONFIG_REGISTRY=http://mirrors.jd.com/npm(tarball 仍回源官方,官方通才可用)
ARG NPM_CONFIG_REGISTRY=""

RUN corepack enable
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml /workspace/
COPY web/package.json /workspace/web/
COPY e2e/package.json /workspace/e2e/
COPY sdks/nodejs-client/package.json /workspace/sdks/nodejs-client/
COPY packages /workspace/packages
# patchedDependencies 引用的补丁目录,缺失则 pnpm install ENOENT(首建实锤)
COPY patches /workspace/patches
WORKDIR /workspace
# corepack 下载 pnpm tarball 无内建重试,与 uv sync 并行争带宽时偶发失败(第五轮实锤),
# shell 三重兜底;与 pnpm install 拆开成层,lockfile 变更只重跑后者
RUN corepack install || { sleep 5; corepack install; } || { sleep 15; corepack install; }
RUN VITE_GIT_HOOKS=0 pnpm install --frozen-lockfile ${NPM_CONFIG_REGISTRY:+--registry="${NPM_CONFIG_REGISTRY}"}

COPY . /workspace
WORKDIR /workspace/web
ENV NODE_OPTIONS="--max-old-space-size=4096"
ENV pnpm_config_verify_deps_before_run=false
RUN pnpm build && pnpm build:vinext


# ---------- 阶段三:运行时(基础镜像 + 代码与编排配置) ------------
FROM hub.is.jd.com/ddks-web-infra/ddks-alarm-base:v20261108.181651-c777eec8-hDugSh AS production

ENV FLASK_APP=app.py \
    EDITION=SELF_HOSTED \
    DEPLOY_ENV=PRODUCTION \
    TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8 \
    PATH=/usr/local/node/bin:$PATH

# ---- 业务专属重资产(置代码 COPY 之前:基础镜像不变时这些层一直吃缓存) ----

# Claude Code CLI(agent runtime 依赖;控制面全家桶与 App 容器共用)
ARG NPM_CONFIG_REGISTRY=""
RUN npm install -g @anthropic-ai/claude-code ${NPM_CONFIG_REGISTRY:+--registry="${NPM_CONFIG_REGISTRY}"}

# weaviate 单二进制(官方镜像 entrypoint 即 /bin/weaviate)
COPY --from=weaviate /bin/weaviate /usr/local/bin/weaviate

# plugin_daemon 全套 /app(main + commandline;镜像 CMD: commandline migrate && exec /app/main)
COPY --from=plugindaemon /app /app/plugin_daemon
# 构建期预置 uv 托管 Python:运行期插件环境初始化不再依赖外网(daemon 读 UV_PATH=/usr/local/bin/uv,uv 由基础镜像提供)
RUN uv python install 3.12

# 与 compose 形态一致的 uid 约定(agent runtime/claude subprocess 按 1001 写 /app-data)
ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

# Python venv
ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=pydeps --chown=dify:dify ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

# nltk 数据 + tiktoken 预下载(构建期完成,免运行期外网)
RUN mkdir -p /usr/local/share/nltk_data \
 && NLTK_DATA=/usr/local/share/nltk_data python -c "import nltk; nltk.download('punkt'); nltk.download('averaged_perceptron_tagger'); nltk.download('stopwords')" \
 && chmod -R 755 /usr/local/share/nltk_data
ENV NLTK_DATA=/usr/local/share/nltk_data

ENV TIKTOKEN_CACHE_DIR=/app/api/.tiktoken_cache
RUN python -c "import tiktoken; tiktoken.encoding_for_model('gpt2')" \
 && chown -R dify:dify ${TIKTOKEN_CACHE_DIR}

# api 源码(不带 --chown flag:平台重写逻辑识别带 flag 的 COPY 会原样保留,build context 里又没有源码)
COPY api /app/api
RUN chown -R dify:dify /app/api

# web 构建产物(next standalone + vinext)
COPY --from=webbuild --chown=dify:dify /workspace/web/public           /app/targets/next/web/public
COPY --from=webbuild --chown=dify:dify /workspace/web/.next/standalone /app/targets/next/
COPY --from=webbuild --chown=dify:dify /workspace/web/.next/static     /app/targets/next/web/.next/static
COPY --from=webbuild --chown=dify:dify /workspace/web/dist/standalone  /app/targets/vinext
COPY web/docker/entrypoint.sh                                          /app/bin/web-entrypoint.sh

# 编排配置与启动脚本
COPY docker/allinone/supervisord.conf    /etc/supervisor/conf.d/dify.conf
COPY docker/allinone/nginx.conf.template /app/nginx.conf.template
COPY docker/allinone/proxy.inc           /app/proxy.inc
COPY docker/allinone/mysql.cnf           /etc/mysql/mysql.conf.d/zz-agentforge.cnf
COPY docker/allinone/entrypoint.sh          /app/bin/entrypoint.sh
COPY docker/allinone/mysql-init.sh          /app/bin/mysql-init.sh
COPY docker/allinone/bootstrap.sh           /app/bin/bootstrap.sh
COPY docker/allinone/wait-bootstrap.sh      /app/bin/wait-bootstrap.sh
COPY docker/allinone/start-redis.sh         /app/bin/start-redis.sh
COPY docker/allinone/start-weaviate.sh      /app/bin/start-weaviate.sh
COPY docker/allinone/start-plugin-daemon.sh /app/bin/start-plugin-daemon.sh
RUN chmod +x /app/bin/*.sh /app/api/docker/entrypoint.sh

# 运行期可写目录骨架(storage + 内嵌数据层数据目录 + agent runtime 工作目录)
RUN mkdir -p /app/api/storage \
             /app-data/mysql /app-data/redis /app-data/weaviate /app-data/plugin_daemon \
 && chown -R dify:dify /app/api/storage /app-data \
 && chown -R mysql:mysql /app-data/mysql

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

# 80=平台对外入口;3306/6379/5002 供另一台机上的 App Node 回连(平台需放行)
EXPOSE 80 3306 6379 5002 5003
ENTRYPOINT ["/bin/bash", "/app/bin/entrypoint.sh"]
