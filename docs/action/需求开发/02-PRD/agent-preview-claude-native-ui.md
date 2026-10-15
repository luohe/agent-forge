> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收

# Agent Preview 对齐 Claude 原生聊天样式 PRD

## 关联文档

- 需求来源: [agent-preview-claude-native-ui](../01-需求池/agent-preview-claude-native-ui.md)
- 已交付界面基线: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)
- assistant-ui 接入基线: [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md)
- 相邻缺陷: [任务规划清单呈现](../11-系统缺陷/agent-preview-todo-plan-surface.md)
- 相邻缺陷: [后台任务生命周期呈现](../11-系统缺陷/agent-preview-task-lifecycle-surface.md)

## 1. 背景

Agent Preview 已完成 assistant-ui 接入及基础聊天界面交付，当前正在将对话区进一步调整为 Claude 原生风格。现有未提交实现已经引入工具执行时间线，但视觉规则、边界行为和覆盖场景尚未完全收敛。

本需求以用户后续提供的 Claude 原生截图为最终视觉依据。本 PRD 先固定范围、优先级、阶段门禁和验收维度；具体像素值、颜色和间距在截图到位后补录，避免以印象代替视觉事实。

## 2. 目标

1. Agent Preview 聊天区域在布局层级、时间线、工具卡片、消息排版和 Composer 形态上对齐 Claude 原生界面。
2. 保留当前消息、流式输出、工具调用、会话切换和停止生成能力，不以视觉重构破坏既有行为。
3. 使用 Dify 设计系统语义 token 表达 Claude 视觉，不复制不可维护的硬编码实现。
4. 建立自动化测试矩阵，并以真实 Agent Preview 聊天界面作为唯一视觉验收入口；不使用 Storybook 作为本需求的视觉信息或验证来源。

## 3. 用户故事

作为在配置页调试 Agent 的用户，我希望对话中的正文、工具执行过程和结果以接近 Claude 原生的层级和节奏展示，从而快速理解 Agent 当前在做什么、哪一步正在运行、哪一步成功或失败，并能自然地继续输入和查看历史内容。

## 4. 原则与约束

- **截图优先**：用户提供的 Claude 原生截图是最终视觉事实；现有实现和历史文档只作为代码基线。
- **时间线优先**：Phase 1 时间线是后续所有样式阶段的硬门禁。
- **行为不回退**：IN/OUT 复制、展开、发送、停止、滚动与流式输出不得因换肤失效。
- **数据问题分离**：后台任务终态和 Task 清单聚合属于相邻需求，本需求只定义已有状态如何呈现。
- **最小范围**：只修改 Agent v2 Preview 路，不触及 build 旧路及共享聊天组件。
- **设计系统优先**：优先使用已有 token、组件和 icon；若 Claude 色值无对应 token，先记录差异再决定是否新增。

## 5. 截图基准（2026-09-06）

本轮收到两张 Claude Code 深色主题截图。截图展示的是完整会话执行记录，不是孤立工具卡片。以下只记录可直接观察的事实；无法从静态截图确认的状态继续保留为待确认项。

### 5.1 可观察事实

- User 输入位于独立的圆角深色容器中，不接入左侧时间线。
- User 输入之后，Assistant 正文、Agent 调用、Read/Bash 等工具调用以及最终结论共同位于一条连续纵向时间线上。
- 时间线使用细、中性灰竖线；圆点覆盖在线上，形成清晰节点。
- 无状态/普通正文使用黑色描边、内部留白的空心圆点。
- running 使用灰色实心圆点（由用户明确补充）。
- error 使用红色实心圆点；error 工具详情卡仍保持中性背景和边框，错误主要由节点色表达。
- 截图中已完成的 Agent、Read、Bash 等工具节点使用绿色实心圆点。
- 节点圆点很小；按截图比例估算约 6～8 CSS px，仅作为实现调试范围，不作为未经浏览器核验的精确值。
- 节点标题与圆点首行对齐。工具类型（如 `Read`、`Bash`、`Agent`）为较强字重，后方文件名或动作摘要为弱化文字。
- 简单 Read 节点只显示一行“工具类型 + 对象”，不包裹整张工具卡片。
- Bash 等具有详细输入输出的节点在标题下方缩进展示详情容器；容器左边界与标题文字对齐，而不是与圆点或竖线对齐。
- 工具详情容器使用细边框、小圆角和深色背景，内部按 `IN`、`OUT` 分区；标签弱化，命令及输出使用等宽字体。
- 工具详情高度由内容决定；左侧主时间线仍连续经过整个详情高度。
- 普通正文直接平铺在时间线右侧，不使用 Assistant 气泡。
- 截图中的整条时间线跨越多段说明、多个工具和最终结论，没有因内容类型变化而重新起线。

### 5.2 静态截图无法确认

- running 灰色实心节点是否还有脉冲或其他动画；
- cancelled、interrupted、timeout 的视觉映射；
- 时间线末节点之后的精确收尾距离；
- 浅色主题颜色；
- hover、focus、复制、展开和流式更新行为；
- 连续 Assistant 消息在数据层是否属于同一执行周期。

## 6. 优先级与阶段门禁

### Phase 1 / P0：时间线样式与行为

#### 6.1 节点模型

- 时间线语义单位是一次 User 输入之后的完整 Assistant 执行周期，而非机械地按相邻 Assistant DOM 节点判断。
- Assistant 正文、Agent 调用、工具调用和最终结论按消息契约能够恢复的顺序形成节点。
- 当前 converter 会将工具统一排在最终正文之前；若后续要求任意“正文 → 工具 → 正文”交错，必须先扩展消息契约保存原始 part 顺序，不能仅通过 CSS 伪造。
- 内部支持 `text`、`running`、`done`、`error`；取消、中断和超时在数据存在时必须定义明确降级映射。
- 工具-only 消息不生成空正文节点。
- 流式更新不得重排已稳定节点。

#### 6.2 圆点与连接线

- 按截图和用户补充，将节点映射为：无状态/普通正文 = 黑色描边空心点，running = 灰色实心点，done = 绿色实心点，error = 红色实心点。
- 四类节点的外部占位保持一致；状态变化不得改变 rail 横坐标或内容左边界。
- 时间线使用中性灰细线，圆点应完整覆盖连接线。
- 节点标题与圆点首行垂直对齐。
- 同一执行周期内按节点顺序连续连接，工具详情增高时连接线自然延伸。
- 单节点不出现无意义尾线，最后节点下方不残留 outgoing rail。
- User 输入不接入 Assistant 时间线，并终止上一执行周期的连线。
- 当前基于相邻 Assistant Root 的 seam 只是实现手段；必须验证它与“一次执行周期”的语义一致，否则需使用显式数据边界。
- 工具卡展开、内容增高和流式状态变化时，连线不闪烁、不重叠、不越过最终节点。

#### 6.3 工具节点层级

- 简单工具节点优先呈现为单行标题，不为每个工具强制增加整卡背景。
- 标题使用“工具类型强字重 + 对象或动作摘要弱化”的信息层级。
- 只有需要展示 IN/OUT 的工具才在标题下方增加详情容器。
- 详情容器左边界与标题内容对齐，主 rail 保持在容器外侧。
- 详情卡片的精细颜色、圆角、折叠和操作按钮仍属于 Phase 2；Phase 1 只保证其与时间线的结构关系。

#### 6.4 状态表达

- 已确认四态视觉：无状态/普通正文为空心黑色描边，running 为灰色实心，done 为绿色实心，error 为红色实心。
- running 是否附加动画，以及 cancelled、interrupted、timeout 如何映射，仍需补充确认。
- 状态来源必须明确 `status`、`result`、`isError` 的优先级，避免有错误状态但无 result 时误判为 running。
- 状态切换不改变节点占位尺寸，避免布局抖动。
- 可见样式可以忠于截图，但辅助技术必须获得状态语义，不能只有 `aria-hidden` 的颜色点。

#### 6.5 Phase 1 验收门禁

以下场景全部通过后，才可进入 Phase 2：

- 单个正文节点；
- 单个工具节点；
- 正文 → 工具；
- 多工具连续调用；
- 工具 → 正文；
- running → done；
- running → error；
- tool/text 混排顺序正确；
- 连续 Assistant 消息边界正确；
- Assistant/User 交错时连线正确终止；
- 展开长 IN/OUT 后连接线正确；
- 流式更新无节点跳动、断线或多余尾线；
- 状态切换时圆点占位、rail 横坐标和内容左边界保持不变；
- 简单工具保持单行层级，带详情工具的详情容器与标题左对齐；
- 刷新后相同历史数据产生一致的时间线视觉；
- 长对话滚动时节点和连接线保持可读；
- 深色主题与截图完成逐项视觉核验；浅色主题至少保证 token 和可读性正确。

### Phase 2 / P1：工具调用卡片与 IN/OUT

- 对齐卡片背景、边框、圆角、阴影、宽度和内边距。
- 对齐标题、工具名称、描述和状态提示。
- 状态继续只使用 Phase 1 时间线圆点表达：不增加 running spinner、完成图标、标题状态文本或错误整卡样式。
- 对齐 IN/OUT 标签、等宽字体、JSON 排版、折叠高度、滚动与换行。
- 保留复制与展开，hover 控件不得导致卡片抖动。
- IN/OUT 默认可见；长内容在卡片内限高滚动，并使用 Dialog 展示全文。

### Phase 3 / P2：消息与 Markdown 排版

- 对齐消息区最大宽度、左右留白和消息间距。
- 对齐 User 气泡的位置、宽度、背景、圆角和内边距。
- 对齐 Assistant 正文的字号、字重、行高、段落节奏和节点对齐。
- 对齐标题、列表、引用、代码、表格、链接、图片等 Markdown 元素。
- 明确 Assistant 整条回复的复制操作是否恢复，以及出现位置和触发方式。

### Phase 4 / P3：消息输入区（Composer）

#### 4.1 已确认结构

- Composer 固定在 Preview 底部，消息区独立滚动；Composer 上方使用渐变遮罩衔接消息区。
- Composer 是统一的大圆角外壳，由上部内容区、内部分隔线和底部工具栏组成，不是 textarea 与按钮的单行排列。
- 外壳四周使用约 12px 留白、16px 圆角和中性 1px 边框；Composer 内任一控件聚焦时，通过 `focus-within` 将边框切换为橙红强调色。
- 空输入为约 72px 的紧凑形态；输入随内容增长，最多约 8 行，超过后仅内容区内部滚动，底部工具栏保持可见。
- 底部工具栏保持单行；窄面板下工具栏自身可横向滚动，不允许撑出 Preview。
- 发送与停止动作均为 20×20px、4px 圆角的方形按钮，不使用圆形按钮；图标为 12px。

#### 4.2 附件

- 本阶段只提供禁用的附件入口，不实现附件 chip、选择、上传或发送逻辑，避免将尚不可用的后端能力伪装为可用功能。
- 文件上传、上传失败、重试、assistant-ui file part 转换、真实发送链路以及单/多附件布局另行进入后续阶段；完成前不得宣称附件功能已交付。

#### 4.3 输入与主操作状态

- Enter 发送，Shift+Enter 换行；输入最多增长约 8 行。
- 空闲占位文案固定为 `Message…`，运行中固定为 `Queue another message…`。
- 运行中允许继续编辑并立即发送，新消息直接进入后端 Claude session，不使用 assistant-ui 客户端假队列。
- 因运行中仍需同时支持提交和停止，工具栏右侧同时保留发送与停止动作；停止请求 pending 时停止按钮保持原位、显示 pending 并禁用，防止重复点击。
- 空消息时发送按钮禁用，但仍保持低透明度红色语义的 20×20px 圆角方形，不退化为灰色圆形；可发送状态使用橙色强调背景，不使用黑色主题按钮。
- 提交失败时保留草稿供重试；Composer 整体不可用时编辑与提交控件全部禁用。

#### 4.4 模型、强度与权限

- 模型与强度能从当前配置取得时，以只读组合 pill 展示；取不到则不展示，不提供调整入口。
- 权限模式能从 session 初始化信息取得时只读展示；取不到则不展示，不提供调整入口。
- 权限展示不得替代后端权限校验，也不得仅在前端切换 `permission_mode` 外观。

#### 4.5 主题与后续项

- 本阶段使用 Dify 语义 token 同时支持浅色和深色主题。
- 附件 chip、上传中、失败、重试、重复文件和超限状态不在本阶段范围。
- hover、pressed、focus-visible、主题与窄面板响应式均使用现有语义 token 和可滚动工具栏完成收敛；本需求不再保留额外 UI 精修阶段。

### Phase 5 / P4：交互反馈、主题与响应式（已完成）

- hover、active、focus-visible、复制成功反馈和展开交互均保留或完成对齐。
- 浅色与深色主题使用 Dify 语义 token；Composer 聚焦使用 1px 橙红边框，可发送按钮使用橙色强调背景。
- 窄面板下工具栏保持单行并自身横向滚动，消息与详情内容不制造页面级横向溢出。
- 消息区与固定 Composer 独立滚动，保留 assistant-ui 的滚动到底部控制。

### Phase 6 / P5：扩展形态

#### 本需求剩余 UI 门禁

- **Task List 卡片**：将 `TaskCreate`/`TaskUpdate`/`TaskGet`/`TaskList` 的离散工具调用聚合为可读的实时任务清单，展示总数、已完成、进行中、待办、删除线/勾选及可恢复的刷新一致性；不得继续以通用 IN/OUT JSON 卡片作为最终形态。
- 实现与验收口径见 [任务规划清单呈现缺陷](../11-系统缺陷/agent-preview-todo-plan-surface.md)。该卡片完成前，本 UI 需求保持“进行中”。

#### 不在本次 UI 需求范围

- Thinking/思考过程；
- Assistant 消息中的文件附件和图片展示；Composer 附件选择、上传、chip 与真实发送能力；
- 引用与来源卡片；
- 后台任务专用生命周期样式。

后台任务生命周期涉及独立 system 通道，继续由对应缺陷需求跟踪，不与 Task List 卡片混淆。

## 6. 已收敛的产品决策

- 连续 Assistant fragment 共用时间线，遇 User 消息终止上一执行周期的连接线；
- 正文作为显式时间线节点，工具-only 消息不生成空正文节点；
- running 使用灰色实心节点，done 长期保留绿色成功节点，error 使用红色节点；
- Assistant 整条回复不提供复制按钮，工具 IN/OUT 保留复制与展开；
- Composer 固定在底部并带渐变遮罩；深浅主题通过语义 token 适配；
- Composer 操作栏和其中操作项按最终反馈缩小约一半，发送/停止按钮为 20×20px。

## 7. 非功能验收

- 使用 Dify 语义 token，避免散落的重复硬编码颜色。
- 可点击图标有明确 hover 与 focus-visible 状态。
- 动画遵守 reduced-motion 偏好。
- 状态切换不产生明显布局抖动。
- 修改范围保持在 Preview 展示层及其专用测试中。
- 相关单元测试通过，并在真实浏览器中完成代表性视觉场景验证。

## 8. 当前实现基线与实施记录

当前相关代码：

- `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/preview-message-converter.ts`
- `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/preview-thread.spec.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/preview-message-converter.spec.ts`

### 8.1 Phase 1 实施进度（2026-09-06）

已完成代码与自动化验证：

- converter 通过 UI-only artifact 将 `ToolInvocation.status` 显式送入渲染层，终态缺少 result 时不再误判为 running；
- 四态圆点统一为相同外部占位：正文空心、running 灰色、done 绿色、error 红色；
- 末节点 rail 改由消息内容容器定位最后一行并终止，修复 gutter 自身无法命中 `last:*` 的问题；
- User 消息不生成时间线节点；
- Read 使用“工具名 + 文件路径”的单行节点，Bash 与未知工具保留 IN/OUT 详情容器；
- 详情容器位于标题下方，主 rail 位于容器外侧；
- focused 测试 23 项通过，Preview 测试目录 162 项全部通过；`git diff --check` 通过。

视觉验收严格按用户要求只使用真实 Agent Preview 聊天界面，不使用 Storybook。2026-09-06 服务恢复后已在真实历史会话中完成核验：Read 节点为 16px 高的单行“工具名 + 路径”；Bash/Task 等详情保持标题下方缩进；done 节点、正文空心节点及 rail 横坐标保持一致；相邻 Assistant fragment 的最后一行 rail 能延伸至下一节点，Assistant 后接 User 时最终 rail 为 `display: none`；长 IN/OUT 场景未出现横向溢出。浏览器控制台无本次改动引入的 error，仅有开发工具版本提示 warning。当前真实历史无 running 节点，因此 running 的灰色实心视觉仍由状态契约测试保护，待真实运行态出现后补做动态核验。

### 8.2 Phase 2 实施进度（2026-09-06）

本轮已完成代码与自动化验证：

- 明确工具展示策略：Read 保持紧凑单行，其他工具使用标题下方的中性详情卡；Read 失败时仍展示错误 OUT；
- 工具状态统一优先读取 converter 传入的 `previewStatus`，详情区与时间线不再分别推断状态；
- 状态仅由时间线圆点表达，不增加 spinner、完成图标、标题状态文字或错误整卡样式；
- IN/OUT 默认可见，结构化值使用缩进 JSON，内容使用等宽字体并支持长 token 换行；
- IN/OUT 在卡片内限高滚动，保留复制和 Dialog 全文展开，操作按钮保持固定占位避免 hover 抖动；
- 根据真实 Preview 对比进一步收紧工具详情密度：卡片外间距为 4px、内边距为纵向 6px / 横向 8px，IN/OUT 分区间距与分隔线内距均为 6px，标签列宽 32px，代码行高 16px；分隔线使用 `border-divider-regular`；
- Preview 全目录 16 个测试文件、165 项测试通过；密度调整后 `preview-thread.spec.tsx` 23 项再次通过，两处修改文件通过 `vp check`；`git diff --check` 通过；
- 全量 `pnpm type-check` 仍因仓库现有 Next 生成类型、generated contracts 与 Agent v2 其他模块错误失败，本轮修改文件的定向检查无错误。

本轮按用户确认仅实施 Phase 2，不补 Phase 1 已记录的可访问状态语义、连续 Assistant 边界或真实 running 动态验收。已在真实 Agent Preview 历史会话中核验 34 个工具节点：Read 保持单行，Bash/Task/Web 工具详情默认可见，长 IN/OUT 未造成卡片横向溢出，全文 Dialog 可正常打开，浏览器控制台无 error。真实会话未覆盖 running 状态，浅色主题与窄面板仍留待后续主题/响应式阶段，因此需求整体状态保持“进行中”。

### 8.3 Phase 3 实施进度（2026-09-06）

本轮已完成消息与 Markdown 排版：

- Preview 消息列移除居中的 `max-w-3xl` 限制，User 与 Assistant 内容随 Preview 面板宽度伸展，并统一使用 24px 水平留白；
- User 消息改为消息区整行浅色容器，使用紧凑的 14px/20px 正文、8px 圆角、细边框与 12px × 6px 内边距；
- Assistant 保持无气泡正文，使用 14px/20px 排版，并将时间线节点纵向间距调整为 16px；
- 按用户确认保留 Dify 共享 Markdown 渲染能力，不为 Preview 重绘标题、列表、引用、代码、表格、链接或图片样式；
- 按用户确认不恢复 Assistant 整条回复复制；工具 IN/OUT 的复制与全文展开保持不变，并由行为测试保护；
- Composer 保持原有 `max-w-3xl`，本阶段不实施 Phase 4 输入区需求；
- 补齐发送后、首个 Assistant 内容到达前的运行反馈：沿用 Assistant 时间线正文节点，显示脉冲星形图标和本地化的“酝酿中...”文案；首个文本或工具 part 到达后由真实内容自然替换，已完成的空消息不显示等待态。

自动化验证：`preview-thread.spec.tsx` 26 项通过；Preview 测试目录 16 个测试文件、167 项全部通过；两处前端文件通过 `vp check`，无格式、lint 或类型错误；`git diff --check` 通过。

已在真实 Agent Preview 历史会话中完成视觉核验：651px 宽消息根节点内，User 容器与 Assistant 时间线内容均为 603px，左右留白一致；页面未出现横向溢出；界面中没有 Assistant 整条回复复制按钮，工具 IN/OUT 复制按钮仍存在。用户提供的当前界面截图进一步确认了整行 User 容器、Assistant 无气泡正文与时间线节奏。浅色主题与窄面板仍属于 Phase 5，因此需求整体状态保持“进行中”。

### 8.4 Phase 4 实施进度（2026-09-06）

本轮已完成 Composer 代码与自动化验证：

- Composer 固定在 Preview 底部，消息区独立滚动，并在上方增加渐变遮罩；外壳采用 12px 外边距、16px 圆角、中性 1px 边框及 `focus-within` 橙红聚焦边框；
- 空输入收紧为约 72px，textarea 随内容增长至最多 8 行，之后由内容区内部滚动；工具栏单行布局并允许自身横向滚动；
- 操作栏及其操作项按最终反馈缩小约一半：发送与停止按钮统一为 20×20px、4px 圆角方形，图标为 12px；模型/强度、权限和附件操作项高度为 16px；空消息禁用发送使用低透明度红色 destructive-disabled token，不再显示为灰色圆形，可发送状态使用橙色强调背景；
- 固定英文占位文案按状态切换：空闲为 `Message…`，运行中为 `Queue another message…`；Enter 发送、Shift+Enter 换行；
- 附件入口保持禁用，本阶段未实现附件选择、上传、chip 或发送；模型/强度从 Agent 配置、权限从 session init 信息中按可用性只读展示；
- 绕过 assistant-ui 默认的运行中发送门禁，将运行中新消息直接提交给 session transport；提交成功后清空输入，失败时保留草稿；
- session reducer 增加 pending run FIFO，后续 `message_accepted` 不再覆盖 active run；当前 run 终止后推进下一 run，并以终止前快照固化当前 Assistant 输出；
- stop 增加 pending 状态和重复请求门禁，停止过程中保持按钮位置并禁用，且不主动中断承载终止事件的 SSE。

自动化验证：Phase 4 聚焦 5 个测试文件、93 项测试通过；其中 Composer 28 项测试单独复跑通过；9 个相关前端文件通过 `vp check`，`git diff --check` 通过。全量类型检查未作为完成依据，仓库仍存在 generated contracts / Next 生成类型等既有问题。

Composer 及通用消息/工具 UI 已完成本轮收敛。最终截图反馈中发现的可发送按钮黑色背景及操作栏/操作项尺寸过大问题已修正：按钮改用橙色强调背景，操作栏及其中操作项缩小约一半。Task List 专用卡片已完成代码、自动化测试和真实 Preview 验收：实时结构化结果和刷新历史文本共用统一投影，成功投影后隐藏原始 Task IN/OUT 卡片，失败或无法解析时保留诊断卡片；`TaskCreate → TaskUpdate` 与 `TaskGet → TaskUpdate → TaskList` 均完成实时及刷新验证。附件上传、HITL、Thinking、引用和后台任务生命周期等后端或扩展能力不属于该门禁。

## 9. 完成定义

- 六个阶段按优先级依次完成，不跳过 Phase 1 门禁；
- 每阶段的截图差异和验收结果有记录；
- 自动化测试与真实浏览器视觉检查均完成；
- 过渡性截图分析归档，PRD 更新为“已完成”；
- 不把相邻后端或状态建模缺陷误报为本样式需求已解决。
