# ==================================================================
# AgentForge 控制面镜像(行云「镜像构建」主任务,Dockerfile路径=docker/agent-forge/Dockerfile)
#
# 镜像体系(2026-11-14 拆分,四角色四镜像):
#   docker/agent-forge/Dockerfile      本文件:控制面 app 层(数据层已外置,不含 mysqld/redis/weaviate)
#   docker/agent-data/Dockerfile        数据层(mysqld+redis+weaviate+每日 OSS 备份,独立部署)
#   docker/agent-node/Dockerfile   App Node(systemd 起的 docker run,管理 App 容器)
#   docker/agent-node/agent-runner.Dockerfile App 容器(每 App 一个,跑 Claude Agent SDK runtime)
#
# 底座 = 平台系统镜像 ubuntu22-python3.12-node22-nginx(含 python3.12/node22/nginx),
# 直接写死 FROM,不再经 agentforge-images 仓「基础镜像构建」(ddks-alarm-base 已废弃)。
# 原来 ddks-alarm-base 叠加的工具链/uv/运行库/squid/mysql 客户端等,按阶段内联自装
# (见各阶段 RUN;mysqld/redis-server/weaviate 已拆至 agent-data,控制面只留客户端探活)。
# 三处 FROM 直接写死系统镜像 tag,与构建表单「基础镜像」选项(选该系统镜像)保持同步。
#
# 与 agent-node/runner 的分工:
#   控制面不 import claude_agent_sdk(import 边界扫描实锤),Preview 的 runtime
#   也在 agent-node 侧拉起——故 venv 用 --no-install-package 剔除 SDK(免 91MB wheel),
#   且不装 claude-code CLI(由 runner 镜像承担)。
#   控制面(数据层外置后): nginx(80)+api+web+worker+beat+plugin_daemon+squid+sshd,
#   建库建号在 agent-data 侧 data-init.sh,本容器只对「外部 MySQL」跑 flask migration。
#
# 平台重组规则(2026-11-08 首建实锤):
#   - 重组注入 git stage 置顶,文件头 ARG 对 FROM 失效 → FROM 一律写死,不用变量
#   - 无 flag 的「COPY src dst」被重写为 --from=git;带 --chown/--chmod 的原样保留
#     而 build context 里只有 Dockerfile → 源码 COPY 一律不带 flag,权限用 RUN 补
# ==================================================================

# ---------- 业务专属外置资产(平台内网需能拉到;标签与 compose 现网定义一致) ----------
# 上游原名 semitechnologies/weaviate:1.27.0、langgenius/dify-plugin-daemon:0.6.3-local;
# 构建机 docker.io 直连超时且 daemon 无 mirror(fromprobe 实锤),
# 由 agentforge-images/manage.sh push 搬进 hub.is.jd.com/ddks-web-infra 后引用内网地址。
FROM hub.is.jd.com/ddks-web-infra/dify-plugin-daemon:0.6.3-local AS plugindaemon

# ---------- 阶段一:Python 依赖(uv 与构建工具链自装,不再依赖 ddks-alarm-base) ------------
FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS pydeps

# 零自建底座(2026-11-14):本阶段自装 uv + Python 依赖构建工具链
# (git g++ libmpfr/libmpc/libgmp——uv 可能编译 gmpy2 / 拉 VCS 依赖;python3-pip 仅用于
#  pip3 装 uv wheel,uv 是静态二进制不挑 python 版本,与原 ddks-alarm-base 同口径)。
# apt 源先切 mirrors.jd.com(系统镜像固化的 archive.ubuntu.com 构建机不通,与 production 同口径)。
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

# pypi 统一走京东内网源 mirrors.jd.com/pypi/simple(pypi 标准 Simple API 路径,
# ⚠ 不要带 /web/ —— /pypi/web/simple/ 是浏览器入口,nginx 302 → http 降级,
#   uv 在下载 wheel 时被 redirect 卡住(此处过去"实测可用"是浏览器 follow 了 302 的表象;
#   实测 /pypi/simple/ 直连 200,3.5MB metadata 2.5s,wheel 下载 583KB/s 稳定)。
# 外网兜底:--build-arg UV_INDEX_URL=https://pypi.org/simple
# 注:git 依赖(flask-restx)与 index 无关,仍上 github
ARG UV_INDEX_URL="https://mirrors.jd.com/pypi/simple"

WORKDIR /app/api
COPY api/pyproject.toml api/uv.lock ./
COPY api/providers ./providers
# flask-restx 是 vendored tarball(github.com 主域断流频繁,见 pyproject 注释),必须进构建上下文
COPY api/vendor ./vendor
# 控制面剔除 claude-agent-sdk(SDK 只在 agent-node/runner 侧使用,免 91MB wheel 下载)。
# 外网下载叠加时偶发断流(第十一轮 GnuTLS -110 实锤),uv sync 幂等可重试、
# wheel 缓存层内累计,shell 三重兜底
RUN ok=0; for i in 1 2 3; do \
      uv sync --frozen --no-dev --no-editable --no-install-package claude-agent-sdk \
        ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "uv sync 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]


# ---------- 阶段二:Web 构建 ------------
FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS webbuild

# 零自建底座:pnpm 全量 1444 包里含原生模块,保留构建工具链(与原 ddks-alarm-base 同集);
# 仅构建阶段需要,不进运行时镜像。apt 源先切 mirrors.jd.com。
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
      git g++ libmpfr-dev libmpc-dev libgmp-dev ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

ENV PNPM_HOME=/pnpm
# 基础镜像 node 装在 /usr/local/node,只给 node/npm/npx 做了 /usr/local/bin 软链;
# corepack 及 npm -g 装出的 shim 都落在 /usr/local/node/bin,须补 PATH(首建实锤)
ENV PATH=$PNPM_HOME:/usr/local/node/bin:$PATH
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

# 仓根 engines.node=^22.22.1(engineStrict),而系统镜像 ubuntu22-python3.12-node22-nginx
# 自带 node 版本偏旧(旧 ddks-alarm-base 两 tag 同源,仅差 squid)——engineStrict 会直接拒跑
# pnpm install。
# 釜底抽薪:构建期从京东内网镜像装 node 22.23.1(与仓内 n 管理版本同档)覆盖
# /usr/local/node;/usr/local/bin 的 node/npm/npx 软链指向不变,不受影响。
#
# 血泪史(2026-11-11/12,构建 20370857/20380887):上游 package.json 的
# devEngines.runtime(node,onFail=download)会被 pnpm 11 注入 lockfile 成
# node@runtime 真实依赖,tarball 绝对 URL(nodejs.org)固化进 lockfile;
# --frozen-lockfile 逐字复用这些 URL,nodeDownloadMirrors 只在重新解析版本时
# 生效、救不了 frozen install,无外网构建机六连 ETIMEDOUT。已删除仓根 devEngines
# 块(版本强制由 engines+engineStrict 等价承担),lockfile 手术清除 node@runtime。
# 若上游重新引入 devEngines,光配镜像不够,必须让 lockfile 在配好
# nodeDownloadMirrors 的环境重新生成,把镜像 URL 烤进 lockfile 才行。
ARG NODE_VERSION=22.23.1
RUN ok=0; for i in 1 2 3; do \
      curl -fsSL "https://npm.m.jd.com/mirrors/node/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.gz" -o /tmp/node.tar.gz \
        && { ok=1; break; } || { echo "node 下载第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ] \
 && tar -xzf /tmp/node.tar.gz -C /usr/local \
 && rm -rf /usr/local/node \
 && mv "/usr/local/node-v${NODE_VERSION}-linux-x64" /usr/local/node \
 && rm -f /tmp/node.tar.gz \
 && node --version

# pnpm 走京东内网源 registry.m.jd.com(2026-11-08 实测 meta/detail/tgz 全 200,自指
# tarball 不泄露内机名);base 镜像 corepack=0.16.0 老版本(第八轮尾部 hint "1 v0.16.0"),
# 不认识 COREPACK_NPM_REGISTRY(0.20+ 才支持)→ 彻底绕开 corepack,直接 npm -g 装
# pnpm@11.17.0(与 package.json packageManager 同版)。node 已在上面换成 22.23.1,
# corepack 随之更新,disable 仅作防 shim 残留的卫生措施:
#   - corepack disable 清掉 shim(如果它 enable 过,shim 会按 packageManager 拦截并重
#     定向到 corepack 缓存,0.16 无视 ENV 仍会强拉官方源,所以不能只用 npm -g 叠上去)
#   - base 镜像 npm prefix=/usr/local/node,pnpm 二进制落 /usr/local/node/bin(已在 PATH)
#   - --registry 与仓根 .npmrc 同口径,出处单一
RUN corepack disable || true
RUN ok=0; for i in 1 2 3; do \
      npm install -g pnpm@11.17.0 --registry=http://registry.m.jd.com/ \
        && { ok=1; break; } || { echo "npm -g pnpm@11.17.0 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]

COPY .npmrc package.json pnpm-lock.yaml pnpm-workspace.yaml /workspace/
COPY web/package.json /workspace/web/
COPY e2e/package.json /workspace/e2e/
COPY sdks/nodejs-client/package.json /workspace/sdks/nodejs-client/
COPY packages /workspace/packages
# patchedDependencies 引用的补丁目录,缺失则 pnpm install ENOENT(首建实锤)
COPY patches /workspace/patches
WORKDIR /workspace
# pnpm 全量拉 1444 包,内网源比外网稳但仍兜底三次;pnpm store 增量可幂等重试。
# --frozen-lockfile:仓内 lockfile 已提交评审,构建期绝不重解析(供应链 policy
# 与无外网约束双重要求;重解析还会触发 JD 源缺平台 optional 包的非相关问题)。
# --trust-lockfile:仓内 pnpm-workspace.yaml 配了 minimumReleaseAge/trustPolicy/
# resolutionMode=time-based 等一系列供应链 policy;cold install 时 pnpm 会对 lockfile
# 每 entry 重新校验并读取 registry metadata 的逐版本 time 字段,而京东内网源把该字段
# 裁掉(第九轮实锤 "Missing time for version ... of @napi-rs/keyring-..." TRUST_DOWNGRADE)。
# 本仓 lockfile 已按 policy 生成并提交评审,属官方 --trust-lockfile 文档定义的
# "trusted base / CI 场景",直接信任之、跳过 verify,不再要它读 metadata.time。
RUN ok=0; for i in 1 2 3; do \
      VITE_GIT_HOOKS=0 pnpm install --frozen-lockfile --trust-lockfile \
        && { ok=1; break; } || { echo "pnpm install 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]

COPY . /workspace
WORKDIR /workspace/web
ENV NODE_OPTIONS="--max-old-space-size=4096"
ENV pnpm_config_verify_deps_before_run=false
RUN pnpm build && pnpm build:vinext


# ---------- 阶段三:运行时(系统镜像 + 代码与编排配置;不再依赖 ddks-alarm-base) ------------
FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS production

ENV FLASK_APP=app.py \
    EDITION=SELF_HOSTED \
    DEPLOY_ENV=PRODUCTION \
    TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8 \
    PATH=/usr/local/node/bin:$PATH

# 平台(JDOS 行云)的「终端/目录/日志」经容器内 sshd 执行 Linux 命令,
# 自定义镜像未装 sshd 时终端连不上(ConnectException: 拒绝连接 / Not authenticated)。
# 安装并由 supervisord 拉起;host key 由 entrypoint 首启生成(幂等,见 docker/agent-forge/entrypoint.sh)
# apt 源:系统镜像固化的 archive.ubuntu.com 构建机不通(第十二轮实锤),
# 切京东内网镜像 mirrors.jd.com/ubuntu(pypi 同域,构建机已验证可达),list/deb822 双格式都换
# 零自建底座(2026-11-14):除 sshd 外,把原 ddks-alarm-base 的控制面运行库在此内联装齐——
#   supervisor/gettext-base(编排+envsubst)、curl、fonts-noto-cjk/media-types/libmagic1/libgmp-dev
#   (api 运行时)、squid(SSRF 出站代理)、mysql-client-core-8.0/redis-tools(连接已外置数据层,
#   仅需客户端做 bootstrap 探活,不再装 mysqld/redis-server 服务端)。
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
      supervisor gettext-base ca-certificates curl \
      fonts-noto-cjk media-types libmagic1 libgmp-dev \
      squid \
      mysql-client-core-8.0 redis-tools \
      openssh-server \
 && mkdir -p /run/sshd \
 && sed -i \
      -e 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' \
      -e 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' \
      -e 's/^#\?PubkeyAuthentication.*/PubkeyAuthentication yes/' \
      /etc/ssh/sshd_config \
 && rm -rf /var/lib/apt/lists/*

# ---- 业务专属重资产(置代码 COPY 之前:基础镜像不变时这些层一直吃缓存) ----
# 注:控制面不装 claude-code CLI——Preview/Publish 的 Claude 进程都在 agent-node
# 侧容器内(docker/agent-node/agent-runner.Dockerfile),控制面 zero import claude_agent_sdk。
# weaviate 二进制已拆至 docker/agent-data/(数据层镜像)。

# plugin_daemon 全套 /app(main + commandline;镜像 CMD: commandline migrate && exec /app/main)
COPY --from=plugindaemon /app /app/plugin_daemon
# 官方 daemon 镜像把 uv 装在 /usr/local/bin/uv,启动脚本的 UV_PATH 也指向这里。
# 上面只拷了 /app,运行时镜像里没有这个文件,安装插件时 fork/exec 会报 no such file。
# pydeps 阶段 pip 装的 uv 是放进 scripts 目录的静态二进制,直接拷过来即可。
COPY --from=pydeps /usr/local/bin/uv /usr/local/bin/uv
# 插件虚拟环境用基础镜像自带的系统 Python 3.12(ubuntu22-python3.12 平台镜像内置),
# 不再 uv python install 托管 Python:托管包唯一来源是 astral-sh/python-build-standalone
# 的 GitHub Releases(构建机整域不可达、第十/十二轮实锤),曾是构建期最后一个外网依赖。
# uv 走系统解释器 + 禁任何下载的开关,见 docker/agent-forge/start-plugin-daemon.sh 的 UV_PYTHON_*。

# 与 compose 形态一致的 uid 约定(agent runtime/claude subprocess 按 1001 写 /app-data)
ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

# Python venv
ENV VIRTUAL_ENV=/app/api/.venv
COPY --from=pydeps --chown=dify:dify ${VIRTUAL_ENV} ${VIRTUAL_ENV}
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

# nltk 数据 + tiktoken BPE:vendored 压缩包直接解进镜像,构建零外网
# (原来 raw.githubusercontent.com / Azure blob 下载慢且偶发断流,三重兜底
# 照样刷屏;现与 flask-restx 同策略,来源/再生见 docker/agent-forge/vendor/README.md)
ENV NLTK_DATA=/usr/local/share/nltk_data \
    TIKTOKEN_CACHE_DIR=/app/api/.tiktoken_cache
COPY docker/agent-forge/vendor/nltk-data.tar.gz      /tmp/nltk-data.tar.gz
COPY docker/agent-forge/vendor/tiktoken-cache.tar.gz /tmp/tiktoken-cache.tar.gz
RUN mkdir -p ${NLTK_DATA} ${TIKTOKEN_CACHE_DIR} \
 && tar -xzf /tmp/nltk-data.tar.gz      -C ${NLTK_DATA} \
 && tar -xzf /tmp/tiktoken-cache.tar.gz -C ${TIKTOKEN_CACHE_DIR} \
 && rm -f /tmp/nltk-data.tar.gz /tmp/tiktoken-cache.tar.gz \
 && chmod -R 755 ${NLTK_DATA} \
 && chown -R dify:dify ${TIKTOKEN_CACHE_DIR}

# api 源码
COPY api /app/api
RUN chown -R dify:dify /app/api

# web 构建产物(next standalone + vinext)
COPY --from=webbuild --chown=dify:dify /workspace/web/public           /app/targets/next/web/public
COPY --from=webbuild --chown=dify:dify /workspace/web/.next/standalone /app/targets/next/
COPY --from=webbuild --chown=dify:dify /workspace/web/.next/static     /app/targets/next/web/.next/static
COPY --from=webbuild --chown=dify:dify /workspace/web/dist/standalone  /app/targets/vinext
COPY web/docker/entrypoint.sh                                          /app/bin/web-entrypoint.sh

# 编排配置与启动脚本
COPY docker/agent-forge/supervisord.conf       /etc/supervisor/conf.d/dify.conf
COPY docker/agent-forge/nginx.conf.template    /app/nginx.conf.template
COPY docker/agent-forge/proxy.inc              /app/proxy.inc
COPY docker/agent-forge/entrypoint.sh          /app/bin/entrypoint.sh
COPY docker/agent-forge/bootstrap.sh           /app/bin/bootstrap.sh
COPY docker/agent-forge/wait-bootstrap.sh      /app/bin/wait-bootstrap.sh
COPY docker/agent-forge/start-plugin-daemon.sh /app/bin/start-plugin-daemon.sh
COPY docker/agent-forge/plugin-runtime-reconcile.sh /app/bin/plugin-runtime-reconcile.sh
COPY docker/agent-forge/load-env-file.sh      /app/bin/load-env-file.sh
COPY docker/agent-forge/start-squid.sh         /app/bin/start-squid.sh
COPY docker/agent-forge/logwrap.sh             /app/bin/logwrap.sh
# squid 配置模板(与独立 ssrf_proxy 容器共用同一份,见 docker/ssrf_proxy/)
COPY docker/ssrf_proxy/squid.conf.template        /etc/squid/squid.conf.template
COPY docker/ssrf_proxy/squid-common.conf.template /etc/squid/dify_common.conf.template
RUN chmod +x /app/bin/*.sh /app/api/docker/entrypoint.sh

# 运行期可写目录骨架(storage + plugin_daemon 数据目录;数据层目录已拆至 docker/agent-data/)
RUN mkdir -p /app/api/storage \
             /app-data/plugin_daemon \
 && chown -R dify:dify /app/api/storage /app-data

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

# 80=平台对外入口;5002/5003 供另一台机上的 App Node 回连(3306/6379/8080 已拆至 agent-data)
# 22=平台管理面 ssh 通道(终端/目录/日志),平台内部直连,无需对外放行
EXPOSE 22 80 5002 5003
ENTRYPOINT ["/bin/bash", "/app/bin/entrypoint.sh"]
