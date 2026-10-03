> 状态: 新建 | 严重度: 中 | 日期: 2026-10-03

# Docker Desktop 上多个智能体容器的模型请求来源地址相同，模型代理无法区分并拒绝调用

## 关联

- 发现于需求: [agent-model-gateway](../01-需求池/agent-model-gateway.md)
- 相关决策: [ADR-3 不引入第二套 token](../10-决策记录/agent-model-gateway-decisions.md)、[ADR-10 按 peer IP 定位唯一容器](../10-决策记录/agent-model-gateway-decisions.md)
- 代码位置:
  - 回环地址退路: `api/core/agent_sdk/node/model_proxy/adapters/docker_identity.py:17-19`、`:60-87`
  - 只采用 TCP peer: `api/core/agent_sdk/node/model_proxy/http_surface.py:62-75`
  - 本地节点启动在 Mac 上: `dev/start-agent-node`

## 现象

本地用 Docker Desktop，节点由 `dev/start-agent-node` 跑在 Mac 上。预览容器和已发布容器同时在 `agent-model-proxy` 上运行时，发送消息没有模型回复。

两个容器在这张网上的地址不同，但节点看到的来源地址都是 `127.0.0.1`。身份解析要求这个地址只能对应一个正在运行的容器，于是拒绝请求，模型调用不会发出。

本地一次只留一个智能体容器运行时，请求可以继续。Linux 上节点与容器在同一网络命名空间内时，来源地址保持各自的容器地址，不走这条退路。

## 根因（已确认）

Docker Desktop 把容器访问 Mac 进程的连接改写为来自 `127.0.0.1`。`DockerContainerIdentityResolver._resolve_blocking` 对回环地址不按容器地址匹配，而是收下 `agent-model-proxy` 上全部正在运行且有地址的容器；数量不是 1 时抛出 `IdentityResolutionError`（`docker_identity.py:86-87`）。

## 影响面

- 本地 Mac：同一台机器上同时运行的多个智能体容器都无法完成模型调用。预览和已发布同时打开就会触发。
- 同一退路在只剩一个容器时，会把任意连到模型端口的本机连接当成那个容器。这是本地调用权问题，Provider 密钥仍留在节点上。
- 不改变 Linux 上按容器自身地址区分的路径。本次不调整上线部署。

## 处置

暂不修复。本地避开：同一时间只运行一个智能体容器。以后再处理，方向是让本地节点看到容器在 `agent-model-proxy` 上的真实地址，不新增转发组件，也不把可伪造的身份令牌放进智能体容器。
