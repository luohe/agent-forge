> 状态: 新建 | 严重度: 高 | 日期: 2026-09-19

# Agent Session 历史消息全量加载且无法与实时事件可靠衔接

## 关联

- 相关缺陷: [API 协议合规缺口](./api-protocol-compliance-gaps.md)
- 相关接口契约: [Agent Session 契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- SDK 文档: [Claude Agent SDK Python API](../../API文档/python.md#get_session_messages)
- 前端位置: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- 后端位置: `api/core/agent_sdk/application/session_runtime/facade.py`
- SDK Adapter: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`

## 现象

Preview 与 Published 共用的 Session 页面存在两个需要一起修复的问题：

1. **历史消息全量加载。** 当前 `get_session_messages()` 未传 `limit` 和 `offset`，每次打开 Session 都读取、传输、解析并渲染全部历史。长会话可能导致 API/Node 内存增长、响应体过大、浏览器主线程卡顿、DOM 过多甚至页面崩溃。
2. **历史快照与 SSE 实时事件无法可靠衔接。** 历史读取和 SSE 建连是两个独立请求，没有原子快照、cursor/replay、快照水位或 sequence 对账。历史快照之后、订阅注册之前产生的事件会丢失；SSE 先收到事件而旧历史响应后到时，旧快照还可能覆盖实时消息。

典型触发方式：在 Agent 正在持续生成回答时刷新页面或切换回该 Session。结果可能表现为回答缺少开头、当前回答完全缺失、运行状态卡住，或实时消息短暂出现后被历史快照覆盖。

## 根因（已确认）

- Facade 获取 Session 时直接读取完整历史，没有分页参数：`api/core/agent_sdk/application/session_runtime/facade.py:110-134`。
- SDK Adapter 调用 `get_session_messages(session_id, directory=...)`，未传 `limit`、`offset`：`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:755-756`。
- Claude Agent SDK 已原生支持 `get_session_messages(..., limit, offset)`，因此实现分页不需要新增数据库表：`docs/action/API文档/python.md:279-300`。
- 前端初始化分别发起历史请求和 SSE 订阅，历史完成后直接替换 history：`web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts:491-569`、`:588-632`。
- Runner 只向当前已注册订阅者广播事件，不保存可供新订阅者 replay 的事件：`api/core/agent_sdk/application/runner/session_actor.py:214-250`、`:677-681`。
- SSE 请求不携带 `Last-Event-ID`、cursor 或最后 sequence；现有 sequence 只用于过滤重复/旧事件，没有检测缺口和触发对账。

## 影响面

- **范围：** Preview 与 Published Session 共用历史加载和事件订阅逻辑，二者均受影响。
- **性能：** 历史越长，Node/API 的读取与序列化成本、网络响应体、浏览器解析和 React 渲染成本越高。
- **正确性：** 后台生成期间刷新、初始化或断线重连可能永久丢失事件，或者由迟到快照覆盖实时状态。
- **数据：** SDK transcript 本身未丢失；问题发生在读取、传输和前端合并层，刷新后可能再次看到完整记录。
- **存储：** 修复可以复用 SDK 的 `limit + offset`，不要求新增库表。

## 处置

将分页和实时衔接作为同一个修复实施，避免只分页却扩大快照/SSE 竞态：

1. 历史接口增加有界分页，底层透传 Claude Agent SDK 的 `limit + offset`；首次仅加载最新一页，向上滚动加载更早消息。
2. 对外优先暴露 opaque cursor，内部可映射 SDK offset；实施前用契约测试确认 SDK 消息排序方向及生成过程中 offset 的稳定性。
3. 历史响应返回可用于实时衔接的快照水位；SSE 支持 `after_sequence`/`Last-Event-ID` 与有界 replay，或采用“先完成订阅并缓存事件，再加载快照并按 sequence 合并”的协议。
4. 前端不得让迟到历史快照覆盖已接收的实时消息；发现 sequence 缺口时必须触发历史 reconciliation。
5. 断线重连携带最后确认的 sequence；若服务端无法 replay，重连后重新获取历史并确定性合并。
6. 消息列表使用虚拟滚动或等效窗口化，避免已加载的大量消息全部常驻 DOM。

## 完成标准

- [ ] 历史接口默认有明确 page size，不再全量返回消息。
- [ ] 分页直接复用 Claude Agent SDK 的 `limit + offset`，未新增 Session 消息库表。
- [ ] 支持稳定加载更早消息，不重复、不漏页，消息顺序正确。
- [ ] 历史快照与 SSE 之间有明确水位、replay 或确定性缓冲合并协议。
- [ ] 后台生成期间刷新不会丢失或覆盖消息。
- [ ] SSE 断线重连后能 replay 或通过历史对账收敛。
- [ ] 前端检测 sequence 缺口并进入 reconciliation。
- [ ] 长历史只渲染可视窗口，不因 DOM 数量持续增长导致页面卡死。
- [ ] Preview 与 Published 均有历史分页、初始化竞态和断线恢复自动化测试。
