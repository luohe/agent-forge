> 状态: 新建 | 严重度: 中 | 日期: 2026-10-14

# 目标环境发布门禁未执行，本地验证被当成可发布

## 关联

- 原需求条目（已从需求池关闭）: [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)
- 主体验收: [claude-agent-sdk-client-migration 测试验收](../08-测试验收/claude-agent-sdk-client-migration.md)
- 代码位置: `api/core/agent_sdk/adapters/docker_app_runtime.py`（容器规格）；E2E 标签 `@agent-v2 and @preview-app-runtime`

## 现象

Claude Agent SDK Client 迁移的本地链路有过验证，但目标环境发布门禁没有跑过。2026-09-03 的记录是：本机没有独立 App 节点、没有 `E2E_START_AGENT_BACKEND`、Docker 存储驱动不是 overlay2，门禁命令没有执行。

未执行的四项：

1. 消息 POST ACK 与独立 GET events，经 Console、Node、Runner 真实传递。
2. 真实容器 `docker inspect` 核对规格（非 root、能力丢弃、无 docker.sock、Runner 只绑本机等）。
3. storage-opt 配额写满时返回 ENOSPC，而不是只看参数被接受。
4. 停掉绑定节点的 node agent 后，前端显示 Preview unavailable，而不是一直转圈。

## 根因（定位）

待核实。这不是缺一块产品功能，而是验收遗留：目标环境（独立 App 节点 + 真实模型端点 + 控制面与节点分离）当时不可用，门禁被留在需求池。2026-10-14 起不再作为需求跟踪。

## 影响面

平台级发布判断。本地通过不能代替目标环境通过。未覆盖节点下线、磁盘配额是否真生效、控制面与节点分离后的消息链路。

## 处置

在目标环境执行 `E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"`，并留存容器规格、ENOSPC 和节点下线的证据。通过前不把该运行时标成可发布。
