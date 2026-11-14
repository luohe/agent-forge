# ==================================================================
# AgentForge 数据层镜像(行云部署形态 · 四角色之一)
#
# 与控制面 docker/agent-forge/Dockerfile 分工:本镜像只跑状态存储与数据运维
#   mysqld(3306)+ redis(6379)+ weaviate(8080/50051)+ sshd(终端通道)
#   + 每日 MySQL 全量备份 → 京东云 OSS(mysql-backup-oss.sh)
#   + :80/health 健康端点(health-server.py:全服务就绪后才监听,转绿=数据层就绪)
# 不打包任何 api/web/plugin_daemon/nginx 代码,不装 claude-code CLI / SDK。
# 建库建号与 OSS 恢复由 data-init.sh(一次性)承担;flask migration 在控制面
# bootstrap.sh 侧对「外部 MySQL」(本容器)执行。
#
# 平台重组规则同 console/node:git stage 置顶、COPY 不带 flag、FROM 写死 base tag。
# ==================================================================

# 业务专属外置资产:weaviate 官方镜像 → 内网 Harbor(构建机 docker.io 直连不通)
FROM hub.is.jd.com/ddks-web-infra/weaviate:1.27.0 AS weaviate

FROM hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx AS production

ENV TZ=UTC \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONIOENCODING=utf-8

# apt 源换 mirrors.jd.com(与 console/node 同口径);装 sshd(行云终端通道)+ musl
# (weaviate 官方镜像是 alpine/musl 系,单二进制动态链 musl loader,ubuntu 缺
#  /lib/ld-musl-x86_64.so.1 会报迷惑性 "No such file or directory",见 console 实测)
# 零自建底座(2026-11-14):数据层自装 mysqld/redis-server/supervisor/gettext-base 等,
# 不再依赖 ddks-alarm-base;python3-pip 仅用于 pip3 装 uv(下方 OSS venv 用)。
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
      mysql-server redis-server \
      supervisor gettext-base ca-certificates curl \
      python3-pip \
      openssh-server musl \
 && rm -rf /var/lib/apt/lists/* \
 && pip3 install --no-cache-dir uv==0.8.9 \
 && mkdir -p /run/sshd \
 && sed -i \
      -e 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' \
      -e 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' \
      -e 's/^#\?PubkeyAuthentication.*/PubkeyAuthentication yes/' \
      /etc/ssh/sshd_config \
 && rm -rf /var/lib/apt/lists/*

# weaviate 单二进制(官方镜像 entrypoint 即 /bin/weaviate)
COPY --from=weaviate /bin/weaviate /usr/local/bin/weaviate

# OSS 运维工具 venv(boto3):备份/恢复脚本上传/下载/轮替 OSS 用。
# 控制面 api 侧自带 boto3,但数据层无 api venv → 单独装一份,走京东内网 pypi。
ARG UV_INDEX_URL="https://mirrors.jd.com/pypi/simple"
RUN ok=0; for i in 1 2 3; do \
      uv venv /opt/oss-tools/venv --python 3.12 \
        && uv pip install --python /opt/oss-tools/venv/bin/python boto3 \
             ${UV_INDEX_URL:+--default-index "${UV_INDEX_URL}"} \
        && { ok=1; break; } || { echo "oss-tools venv 第${i}次失败,${i}0s 后重试"; sleep ${i}0; }; \
    done; [ "$ok" = 1 ]

# 编排配置与启动脚本
COPY docker/agent-data/mysql.cnf              /etc/mysql/mysql.conf.d/zz-agentforge.cnf
COPY docker/agent-data/supervisord.conf       /etc/supervisor/conf.d/dify.conf
COPY docker/agent-data/entrypoint.sh          /app/bin/entrypoint.sh
COPY docker/agent-data/mysql-init.sh          /app/bin/mysql-init.sh
COPY docker/agent-data/data-init.sh           /app/bin/data-init.sh
COPY docker/agent-data/start-redis.sh         /app/bin/start-redis.sh
COPY docker/agent-data/start-weaviate.sh      /app/bin/start-weaviate.sh
COPY docker/agent-data/mysql-backup-oss.sh    /app/bin/mysql-backup-oss.sh
COPY docker/agent-data/mysql-restore-oss.sh   /app/bin/mysql-restore-oss.sh
COPY docker/agent-data/health-server.py       /app/bin/health-server.py
# 统一 loader / 日志双写:与控制面/node 同源(docker/agent-forge/)
COPY docker/agent-forge/load-env-file.sh      /app/bin/load-env-file.sh
COPY docker/agent-forge/logwrap.sh            /app/bin/logwrap.sh
RUN chmod +x /app/bin/*.sh /app/bin/health-server.py

# dify 用户(uid 1001):redis/weaviate program 以 dify 身份跑(与控制面同约定,便于排障)
ARG dify_uid=1001
RUN groupadd -r -g ${dify_uid} dify \
 && useradd -r -u ${dify_uid} -g ${dify_uid} -s /bin/bash dify

# 运行期数据目录骨架(根路径走 APP_DATA_DIR,默认平台工作区 /export/app-data;mysqld 归 mysql;
# redis/weaviate 归 dify;日志 777 供多身份写;entrypoint 对自定义根会再次兜底建目录)
RUN mkdir -p /export/app-data/mysql /export/app-data/redis /export/app-data/weaviate /export/app-data/logs \
 && chown -R mysql:mysql /export/app-data/mysql \
 && chown -R dify:dify /export/app-data/redis /export/app-data/weaviate \
 && chmod 777 /export/app-data/logs

ARG COMMIT_SHA
ENV COMMIT_SHA=${COMMIT_SHA}

# 22=平台管理面 ssh 通道;3306/6379/8080/50051 供控制面与 App Node 跨机回连(平台需放行);
# 80=健康检查端点(health-server.py,全服务就绪后才监听;平台「健康检查」URL 检查配 /health)
EXPOSE 22 80 3306 6379 8080 50051
ENTRYPOINT ["/bin/bash", "/app/bin/entrypoint.sh"]
