# ==================================================================
# AgentForge 定制基础镜像(应用镜像的 FROM)
#
# 对应平台「基础镜像构建」任务:
#   源码地址 = git@coding.jd.com:dong-dify/auto-dify.git
#   Dockerfile路径 = docker/base.Dockerfile
#   基础镜像 = ubuntu22-python3.12-node22-nginx(Intel)
# 构建产物在应用构建任务(根 Dockerfile)的「基础镜像」表单中选「自定义基础镜像」引用。
#
# 分层原则:只放**公共基础能力**——
#   数据层服务端(mysql-server 8.0 / redis-server)
#   进程编排(supervisor)与配置渲染(gettext-base)
#   Python 依赖构建工具链(git / g++ / gmpy2 编译与运行库 / uv)
#   通用运行库(字体 / media-types / libmagic)
# 业务专属资产(claude-code CLI、weaviate、plugin_daemon、uv 托管 Python、
# 运行用户与目录骨架)在应用镜像(根 Dockerfile),不污染基础镜像的其它使用方。
#
# 变更触发重新构建基础镜像的场景:
#   - mysql / redis 版本升级
#   - 系统依赖(apt)或 Python 构建工具链变化
# ==================================================================
FROM ubuntu22-python3.12-node22-nginx:latest

RUN DEBIAN_FRONTEND=noninteractive apt-get update && apt-get install -y --no-install-recommends \
      # api 依赖构建工具链(uv 可能编译 gmpy2 / 拉 VCS 依赖)
      git g++ libmpfr-dev libmpc-dev \
      ca-certificates curl supervisor gettext-base \
      # gmpy2 运行期、pypdfium2 字体、python-magic MIME 识别
      libgmp-dev fonts-noto-cjk media-types libmagic1 \
      # 公共数据层服务端(Ubuntu 22.04 仓库即 mysql 8.0 / redis 6.x,与现网 compose 同代际)
      mysql-server redis-server \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir uv==0.8.9
