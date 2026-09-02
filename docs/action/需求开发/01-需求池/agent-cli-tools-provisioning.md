# Agent cli_tools 自动安装管线

> 状态: 草稿 | 优先级: 待定（第一刀后续工程） | 日期: 2026-09-01

## 关联文档

- 需求来源: [agent-config-injection](./agent-config-injection.md)（第一刀「独立后续工程」之一）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 13 — tools.cli_tools）
- 相关需求: [agent-workspace-files](./agent-workspace-files.md)（编辑者手动装依赖当前走的文件/Bash 能力）

---

## 一句话

为 agent 的 `tools.cli_tools` 建立**自动安装管线**：编辑者声明 agent 运行所需的 CLI 工具，容器启动时按声明自动安装，替代当前「编辑者手动用 Bash 装」的临时做法。

## 优先级

**待做（后续工程）**——ADR 决策 13 明确「自动安装管线先不做（独立后续）；内部阶段编辑者手动装」。

## 背景（实证）

- ADR 决策 13：`tools.cli_tools` 属 L3，自动安装管线记为后续工程（与决策 12 工具桥接一批）；内部阶段编辑者用「路线二文件 / Bash 能力」手动装。
- 即当前 agent 若需要某个 CLI 工具，靠编辑者在会话里手动 `Bash` 安装，无声明式、无重现性、无失败处理。

## 范围（待 PRD 收敛）

- **做**：声明式 `install_commands` + 执行时机（容器启动 / 首次使用）+ 失败处理 + 风险授权（安装命令即任意代码执行，需授权边界）。
- **待定**：安装产物是否跨会话缓存、镜像层复用 vs 每容器安装。

## 待澄清问题（启动时）

1. 执行时机：容器构建期（镜像层）还是运行期首次拉起？
2. 风险授权：`install_commands` 本质是任意 shell 执行，如何与 [agent-permission-hitl](./agent-permission-hitl.md) 的权限边界对齐？
3. 失败处理：安装失败是阻断会话启动还是降级继续。
4. 与固定容器规格的关系（config-injection 明确不做 sandbox 自定义容器）。
