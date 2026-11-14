#!/usr/bin/env python3
"""数据层健康检查端点(:80/health + /version)——全服务就绪后才监听。

与 console(nginx :80/health)/node(health-server.py :80/health)同路径同端口形式,
但语义相反:node 的 stub 是「容器活即 200」(它的启动链太长,防平台误判重建);
数据层按平台要求「服务都启动后才起健检端点」——
    .data-init-ok 落地(mysqld ready + 建库建号 + OSS 恢复完成)
    + redis :6379 可连
    + weaviate /v1/.well-known/ready 返回 200
三者齐全才 bind :80。平台「健康检查」URL 在此之前的连接被拒 = 未就绪——
「转绿」即等价于数据层真正可用;窗口内探测失败靠平台启动延迟/失败阈值耐受
(数据层首启 --initialize-insecure + OSS 恢复约 1~3 分钟,见 runbook §7.4)。

就绪判据是静态的:bind 之后即使某服务后续死亡,端点仍 200——健检语义是
「启动完成」,不是持续 liveness。持续不可用由平台按各服务自身探活/日志处理。

stdlib only,跑系统 python3,不依赖任何 venv(OSS venv 也无涉)。
"""

import os
import socket
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

# .data-init-ok 由 data-init.sh 在「mysqld ready + 建库建号 + OSS 恢复」后落盘,
# 是 mysql 侧最强的就绪信号;之后 supervisord [program:mysql-backup] 的不等它就不跑。
APP_DATA_DIR = os.environ.get("APP_DATA_DIR", "/export/app-data")
READY_MARKER = os.environ.get("AGENT_DATA_READY_MARKER", os.path.join(APP_DATA_DIR, ".data-init-ok"))
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))
WEAVIATE_PORT = int(os.environ.get("WEAVIATE_PORT", "8080"))
LISTEN_PORT = int(os.environ.get("HEALTH_PORT", "80"))


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _weaviate_ready() -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{WEAVIATE_PORT}/v1/.well-known/ready", timeout=2
        ) as resp:
            return resp.status == 200
    except Exception:
        return False


def wait_all_services() -> None:
    """阻塞轮询,直到 .data-init-ok + redis + weaviate 三者全就绪。

    对「连接被拒 vs 转绿」的窗口语义:状态变化才打一行日志,避免行云日志页刷屏。
    """
    last = ""
    while True:
        mysql_ok = os.path.exists(READY_MARKER)
        redis_ok = _port_open(REDIS_PORT)
        weaviate_ok = _weaviate_ready()
        if mysql_ok and redis_ok and weaviate_ok:
            return
        state = f"mysql({os.path.basename(READY_MARKER)})={mysql_ok} redis={redis_ok} weaviate={weaviate_ok}"
        if state != last:
            print(f"[health] waiting: {state}", flush=True)
            last = state
        time.sleep(5)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(200, b"ok")
            return
        if self.path == "/version":  # 与 console /version 同名(COMMIT_SHA = 镜像构建时的 git sha)
            self._reply(200, (os.environ.get("COMMIT_SHA") or "unknown").encode())
            return
        self._reply(404, b"")

    def _reply(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # 容器主日志不打 access 噪音
        pass


if __name__ == "__main__":
    wait_all_services()
    print(f"[health] all services ready, serving 0.0.0.0:{LISTEN_PORT}/health", flush=True)
    HTTPServer(("0.0.0.0", LISTEN_PORT), _Handler).serve_forever()
