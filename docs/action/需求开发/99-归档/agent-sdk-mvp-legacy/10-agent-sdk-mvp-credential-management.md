# Agent SDK MVP — ANTHROPIC_API_KEY 凭证管理方案

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 压测记录: [agent-sdk-mvp-pressure-test](./03-TRD-agent-sdk-mvp-pressure-test.md)（G-18）
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)

## 背景

Agent Worker 启动 Claude CLI 时需要 Anthropic API key。需要决定凭证的获取方式：全局环境变量、独立 per-tenant DB 配置、还是复用现有 Dify model provider 凭证体系。

## 候选方案

### 方案 A：全局环境变量 ANTHROPIC_API_KEY

所有 tenant 共用同一 key。POC 简单但无租户隔离，后续需二次改造。

### 方案 B：Per-tenant DB 配置

新建 tenant settings 表存储。支持多租户不同账号，但 MVP 不需要额外表。

### 方案 C：复用 Dify model provider 凭证体系（选定）

复用现有 `ProviderCredential` 表和 `ProviderManager` 接口。

## 决策

**选择方案 C**，理由如下：

### 现有体系分析

Dify 已有一个完整的凭证管理深模块：

| 层 | 现状 |
|---|---|
| DB Model | `ProviderCredential` 表，`tenant_id` 隔离，RSA 加密存储 |
| Schema | `anthropic_api_key` + `anthropic_api_url`（已定义） |
| 缓存 | `ProviderCredentialsCache`（Redis） |
| 前端 | 统一配置 UI（secretInput 动态表单） |
| API | `POST /workspaces/current/model-providers/anthropic/credentials` |
| Provider | `langgenius/anthropic/anthropic`（外部插件） |

### 选择理由

- **Leverage：** 用户已配过 Anthropic API key（前端 UI 全通），Worker 只需薄适配器读取
- **Locality：** 凭证变更只在一处（现有 provider 配置页），不会出现"环境变量改了但 DB 没改"的不一致
- **Tenant 隔离天然具备：** 每个 tenant 用自己的 key，未来多租户零额外成本
- **安全：** RSA 加密存储 + Redis 缓存 + 权限控制已有，比裸环境变量安全

### MVP 实现路径

```python
def get_anthropic_credentials(tenant_id: str) -> dict:
    """从现有 provider 凭证体系读取 Anthropic API key"""
    provider_manager = ProviderManager()
    configs = provider_manager.get_configurations(tenant_id)
    anthropic_config = configs.get("langgenius/anthropic/anthropic")
    return anthropic_config.credentials  # {"anthropic_api_key": "sk-...", ...}
```

### Fallback 策略

先查 tenant 凭证，没有则 fallback 到 `ANTHROPIC_API_KEY` 环境变量（hosting 模式，平台统一付费）。两种模式都能跑。

### 凭证流转路径

```
用户在前端配置 Anthropic API key
  → POST /workspaces/current/model-providers/anthropic/credentials
    → RSA 加密 → ProviderCredential 表 (encrypted_config)
      → Worker 调用 ProviderManager.get_configurations(tenant_id)
        → 解密 → Redis 缓存 → 传入 Claude CLI 环境变量
```

## 后果

**正面：**
- 零新增表结构，零新增前端页面
- 天然多租户隔离，后续无需二次改造
- 凭证安全性有保障（加密 + 权限）

**负面：**
- Worker 进程需要 import ProviderManager（需共享 api/ 代码），增加一点耦合
- 如果用户未配置 Anthropic provider，需要 fallback 逻辑

**风险：**
- ProviderManager 内部依赖 DB 连接和 Redis，Worker 启动时需确保这些依赖已就绪（已在 G-14 依赖检查策略中覆盖）
