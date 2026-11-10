#!/bin/bash
# logwrap:进程输出双写 —— stdout(行云「日志」页照常可见)+ 追加到日志文件。
# 用法:logwrap.sh <日志文件路径> <命令...>
#   supervisord 调用:command=/app/bin/logwrap.sh /app-data/logs/api.log /bin/bash /app/bin/wait-bootstrap.sh ...
#
# 设计要点:
#   - pipefail:管道退出码取失败方,保证 mysql-init/bootstrap/runner-import 这类
#     oneshot 程序失败时 supervisord 看到的仍是真实退出码(不被 tee 的 0 掩盖)
#   - 文件无轮转(容器内无 logrotate;console 落 /app-data 持久卷,node 落容器盘),
#     长期运行靠容器/实例重建清底,别当审计日志用
#   - 配套:supervisord 各 program 需 stopasgroup/killasgroup=true,信号才达真实进程
set -o pipefail
LOG_FILE="$1"
shift
mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
"$@" 2>&1 | tee -a "$LOG_FILE"
