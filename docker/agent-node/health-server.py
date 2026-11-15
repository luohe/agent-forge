#!/usr/bin/env python3
"""Node 健康检查端点(:80/health)——所有服务启动成功后才监听。

语义反转(与数据层 docker/agent-data/health-server.py 同款,取代原「容器活即 200」
的 liveness stub):两项就绪判据同时成立才 bind :80——
    /var/run/runner-ok 落地(dockerd 就绪 + runner 镜像已供给,由 import-runner.sh 落盘)
    + agent-node 控制面 :8100/health 返回 200(节点进程已起、完成向控制面注册)
「转绿」= 节点真正可承接 App;之前的连接被拒 = 未就绪。

为什么原来是 liveness stub:agent_node 启动链长(runner 镜像冷启动 import 分钟级),
stub 防平台在冷启动窗口误判重建(重建又重走 import,恶性循环)。现改为与数据层/
控制面一致的「就绪才监听」,要求行云「健康检查」为该实例配足**启动延迟 + 失败阈值**
(≥ 首启 import 窗口,通常仅首次部署 /export/docker 为空时才触发),否则 :80 长时间
无人监听会被平台误判重建。就绪判据是静态的:bind 之后即使某服务后续死亡,端点仍
200——健检语义=「启动完成」,不是持续 liveness;持续不可用由平台按各服务自身探活处理。

sshd 是平台终端通道(priority 6 最早起),不参与本判据——它不是 App 就绪的一部分。

stdlib only,跑系统 python3,不依赖任何 venv。
"""

import os
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

LISTEN_PORT = int(os.environ.get("HEALTH_PORT", "80"))
RUNNER_OK_MARKER = os.environ.get("RUNNER_OK_MARKER", "/var/run/runner-ok")
AGENT_NODE_BIND_PORT = int(os.environ.get("AGENT_NODE_BIND_PORT", "8100"))
AGENT_NODE_HEALTH_URL = os.environ.get(
    "AGENT_NODE_HEALTH_URL", f"http://127.0.0.1:{AGENT_NODE_BIND_PORT}/health"
)


def _runner_ready() -> bool:
    # import-runner.sh 在 dockerd 可触达且 runner 镜像供给完成后 touch 此 marker,
    # 是「dockerd 就绪 + 镜像就位」二合一的强信号。
    return os.path.exists(RUNNER_OK_MARKER)


def _node_ready() -> bool:
    try:
        with urllib.request.urlopen(AGENT_NODE_HEALTH_URL, timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def wait_all_services() -> None:
    """阻塞轮询,直到 runner-ok marker + agent-node :8100/health 两者全就绪。

    状态变化才打一行日志,避免行云日志页刷屏。
    """
    last = ""
    while True:
        runner_ok = _runner_ready()
        node_ok = _node_ready()
        if runner_ok and node_ok:
            return
        state = f"runner-ok={runner_ok} node={node_ok}"
        if state != last:
            print(f"[health] waiting: {state}", flush=True)
            last = state
        time.sleep(5)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:  # 容器主日志不打 access 噪音
        pass


if __name__ == "__main__":
    wait_all_services()
    print(f"[health] all services ready, serving 0.0.0.0:{LISTEN_PORT}/health", flush=True)
    HTTPServer(("0.0.0.0", LISTEN_PORT), _Handler).serve_forever()
