#!/usr/bin/env python3
"""行云健康检查专用 liveness stub(:80/health)。

为什么不能挂在 agent_node 进程里:agent_node 的启动链是
「dockerd 就绪 → runner rootfs import(数 G tar,分钟级)→ 连 DB/Redis → 起控制面」,
链没走完 :80 无人监听,行云健康检查必挂,平台可能判实例异常触发重建,
重建又重走 import,恶性循环。本 stub 由 supervisord 在 sshd 之后立即拉起,
语义=容器活着即 200;业务就绪看 :8100/health(node 控制面自带)与日志。

stdlib only,跑系统 python3,不依赖 venv(venv 同步失败也不影响 liveness)。
"""

from http.server import BaseHTTPRequestHandler, HTTPServer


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
    HTTPServer(("0.0.0.0", 80), _Handler).serve_forever()
