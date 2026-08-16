---
title: Claude Agent SDK Client 迁移
status: draft
created: 2026-08-16
updated: 2026-08-16
---

# Product Brief: Claude Agent SDK Client 迁移

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- 需求来源: [Claude Agent SDK Client Migration Roadmap](../../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)
- 历史一期参考: [Agent SDK MVP](../../07-任务拆解与排期/agent-sdk-mvp.md)
- PRD: 待创建
- TRD: 待创建

## 简要结论

AgentForge 将彻底移除 Claude CLI 运行时依赖，改由官方 Claude Agent SDK 直接驱动现有 Agent 执行链路。首个 MVP 采用文本优先策略：优先证明真实租户可以通过现有 Web 消息入口，在不安装、不启动、不回退到 Claude CLI 的独立 Worker 中完成 SDK 文本流式响应、状态持久化和基本租户隔离。

本需求不是重新建设面向第三方的通用 Agent 平台。Runtime 只供当前 Dify/AgentForge Web 后端调用；现有消息入口和用户体验应尽量保持稳定。多轮会话、工具调用、断线恢复及生产级扩缩容在文本主链路验证后分阶段纳入。

## 已确认边界

- 不迁移、不续接历史 Claude CLI 会话，历史数据也不作为产品能力保留。
- SDK 上线后从新的 SDK 会话开始，运行时忽略所有旧 CLI session ID。
- MVP 不为物理删除历史数据增加专项工作；可按实现便利保留底层记录并隔离，也可隐藏、归档或清理，前提是不影响新 SDK 功能。若执行不可逆删除，后续 PRD/TRD 必须明确数据范围、时点和回滚要求。

## 能力迁移顺序

1. 文本主链路 MVP：单轮流式文本、最终回答与执行状态持久化、租户凭证和基本隔离。
2. 新 SDK 多轮会话：仅支持迁移后新建的 SDK session。
3. 运行可靠性：停止、超时和失败状态持久化。
4. Agent 能力：工具调用和工具结果兼容。
5. 后台能力：长任务执行与断线恢复。
6. 生产化：审计、可观测性、并发治理和独立扩缩容。
7. 遗留清理：移除 CLI Adapter、镜像依赖、配置与不再需要的数据路径。

## 待讨论

- “兼容现有消息流程”需要在 PRD 中拆分为用户体验、Web 后端契约和新 SDK 会话数据三个层次。
