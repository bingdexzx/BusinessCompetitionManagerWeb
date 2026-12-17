# 通用组件与 Composable

<cite>
**本文档引用的文件**
- [PageHeader.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/PageHeader.vue)
- [TablePager.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/TablePager.vue)
- [FiscalYearBadge.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/FiscalYearBadge.vue)
- [SearchToggle.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/SearchToggle.vue)
- [TableSkeleton.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/TableSkeleton.vue)
- [MobileCards.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/MobileCards.vue)
- [UpdateLogDialog.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/UpdateLogDialog.vue)
- [BigNumberInput.vue](file://BusinessCompetitionManagerWebFrontend/src/components/common/BigNumberInput.vue)
- [ChangePasswordDialog.vue](file://BusinessCompetitionManagerWebFrontend/src/components/ChangePasswordDialog.vue)
- [JoinTicketOverlay.vue](file://BusinessCompetitionManagerWebFrontend/src/components/competition/JoinTicketOverlay.vue)
- [MessageToastHost.vue](file://BusinessCompetitionManagerWebFrontend/src/components/MessageToastHost.vue)
- [useNotifications.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts)
- [useListOptions.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useListOptions.ts)
- [useMotion.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useMotion.ts)
- [useBreakpoint.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useBreakpoint.ts)
- [useCatalog.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts)
- [useAuthedImage.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts)
- [useStockSync.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts)
- [auth.ts](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts)
- [types.ts](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [公共组件清单](#公共组件清单)
4. [业务组件](#业务组件)
5. [Composable 复用方式](#composable-复用方式)
6. [组件间通信约定](#组件间通信约定)
7. [新增组件的标准写法](#新增组件的标准写法)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)

## 简介

本文档面向希望在本项目前端代码库中编写、扩展或使用通用 UI 组件与 Composable 的开发者。内容覆盖：

- `src/components/common` 下的公共基础组件及其 Props / 事件 / Slot 规范；
- `src/components` 根下与 `src/components/competition` 下的业务组件；
- `src/composables` 中的可复用逻辑（消息通知、列表选项、动画、断点、侧边栏目录、受保护图片）；
- 组件间通信约定（`provide/inject`、事件冒泡与命名）；
- 新增组件的最小可用模板；
- 高频问题与排查建议。

所有说明均基于仓库源码实现，不含臆测性内容。

## 项目结构

前端采用 Vue 3 + TypeScript + Element Plus 单页应用，核心目录为 `BusinessCompetitionManagerWebFrontend/src`。通用组件按职责分层组织：

```mermaid
graph TB
    subgraph "components"
        Common["common 公共组件"]
        Layout["layout 布局组件"]
        Business["业务组件<br/>ChangePasswordDialog / JoinTicketOverlay"]
    end
    subgraph "composables"
        C1["useNotifications"]
        C2["useListOptions"]
        C3["useMotion"]
        C4["useBreakpoint"]
        C5["useCatalog"]
        C6["useAuthedImage"]
        C7["useStockSync"]
    end
    subgraph "stores"
        Auth["auth Pinia Store"]
    end
    subgraph "api"
        Types["types 类型定义"]
    end

    Common --> C4
    Common --> Types
    Business --> Auth
    Business --> C6
    Business --> Types
    Layout --> C4
    C1 --> Types
    C2 --> Types
    C5 --> Types
    C7 --> Types
```

**图表来源**
- [PageHeader.vue:1-58](file://BusinessCompetitionManagerWebFrontend/src/components/common/PageHeader.vue#L1-L58)
- [useNotifications.ts:1-50](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L50)
- [useListOptions.ts:1-40](file://BusinessCompetitionManagerWebFrontend/src/composables/useListOptions.ts#L1-L40)
- [auth.ts:1-40](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L40)

各层职责简述：

| 层级 | 目录 | 职责 |
| --- | --- | --- |
| 视图层 | `src/views` | 页面级视图（Dashboard、合同、股票等） |
| 组件层 | `src/components/common` | 无状态或弱状态的通用 UI 单元 |
| 组件层 | `src/components` / `competition` | 带副作用的业务组件 |
| 组合式逻辑 | `src/composables` | 跨组件复用的响应式函数 |
| 状态 | `src/stores` | Pinia 全局状态（认证、比赛上下文） |
| 接口契约 | `src/api/types.ts` | 前后端数据结构 TypeScript 定义 |

**章节来源**
- [PageHeader.vue:1-58](file://BusinessCompetitionManagerWebFrontend/src/components/common/PageHeader.vue#L1-L58)
- [types.ts:1-80](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts#L1-L80)

## 公共组件清单

本节列出 `src/components/common` 下的 8 个公共组件，并给出其 Props、事件、Slot 与使用要点。

### PageHeader — 页面头部

用于列表页/详情页统一的左标题 + 右操作区布局。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `title` | `string` | 是 | — | 一级标题 |
| `hint` | `string` | 否 | `''` | 标题下一行说明 |

Slots：

| Slot 名称 | 插槽作用域 | 说明 |
| --- | --- | --- |
| `meta` | 无 | 状态标签、徽标等，放在标题旁 |
| `actions` | 无 | 右侧动作按钮区 |

内部样式使用 Flex 布局，`page-actions` 用 `gap: 8px`，避免依赖相邻兄弟元素的 `margin-left` 归零行为。

**章节来源**
- [PageHeader.vue:1-58](file://BusinessCompetitionManagerWebFrontend/src/components/common/PageHeader.vue#L1-L58)

### TablePager — 分页参数双向绑定

Element Plus 分页器的薄封装，只做 props 透传与事件转发。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `total` | `number` | 是 | — | 总条数 |
| `page` | `number` | 是 | — | 当前页 |
| `pageSize` | `number` | 是 | — | 每页条数 |
| `pageSizes` | `number[]` | 否 | `[20, 50, 100]` | 可选每页条数 |

事件：

| 事件名 | 参数 | 说明 |
| --- | --- | --- |
| `update:page` | `number` | 当前页变化时由父级通过 `v-model:page` 接收 |
| `update:pageSize` | `number` | 每页条数变化时由父级通过 `v-model:pageSize` 接收 |

该组件不持有自身分页状态，要求上层维护一份 `page` / `pageSize` 响应式数据，以保证“上一页/下一页”与“每页切换”都落在同一份数据源上，避免两侧分页状态分裂。

**章节来源**
- [TablePager.vue:1-38](file://BusinessCompetitionManagerWebFrontend/src/components/common/TablePager.vue#L1-L38)

### FiscalYearBadge — 财年周期彩色徽章

用于比赛名称下方展示「当前进行中的财年 + 已进行时长」，每秒刷新；收到后端广播 `resource:changed=fiscal-years` 后自动重拉。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `cid` | `string \| number` | 是 | — | 比赛 id，为空时直接渲染空态 |

生命周期细节：

- 首次挂载通过 `watch(() => props.cid, load, { immediate: true })` 立即请求 `getFiscalYears`；
- 内部维护 `years`、`loaded`、`now` 三个 ref，并使用 `setInterval(1000)` 计算 `elapsed`（天 + 时:分:秒）；
- `onBeforeUnmount` 中清理定时器，防止内存泄漏；
- `current` 指向 `status === 'OPEN'` 的财年，`target` 在无进行中财年时回退到最近一个财年（升序取末项）；
- 点击按钮跳转到 `/competitions/${cid}/fiscal`。

注意：该组件失败时静默置空（`catch` 分支只清空 `years`），**不影响主流程**。

**章节来源**
- [FiscalYearBadge.vue:1-199](file://BusinessCompetitionManagerWebFrontend/src/components/common/FiscalYearBadge.vue#L1-L199)

### SearchToggle — 搜索框显隐

在桌面端常驻内联输入框；平板/手机（≤1024px）显示放大镜按钮，点击展开输入框。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `modelValue` | `string` | 是 | — | 搜索关键字（双向绑定） |
| `placeholder` | `string` | 否 | — | 占位提示 |

内部行为：

- 通过 `useBreakpoint().isCompact` 判断是否收起为按钮模式；
- `expanded` 控制展开态；失焦且值为空时自动收回以释放顶栏空间；
- 展开后用 `nextTick` 调用 `inputRef.focus()`；
- 通过 `defineEmits<{ 'update:modelValue': [string] }>()` 上报。

**章节来源**
- [SearchToggle.vue:1-93](file://BusinessCompetitionManagerWebFrontend/src/components/common/SearchToggle.vue#L1-L93)

### TableSkeleton — 骨架屏占位

首屏加载时使用骨架，二次刷新改用 `v-loading`，两者语义分离。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `rows` | `number` | 否 | `6` | 骨架行数 |
| `columns` | `number` | 否 | `5` | 列数 |

容器设置 `aria-busy="true"` 与 `aria-label="加载中"`；第一列单元格额外加宽（`table-skeleton__cell--wide`）。

**章节来源**
- [TableSkeleton.vue:1-48](file://BusinessCompetitionManagerWebFrontend/src/components/common/TableSkeleton.vue#L1-L48)

### MobileCards — 移动端卡片自适应排版

将二维表格数据转成卡片列表，适配移动端竖排阅读。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `data` | `T[]` | 是 | — | 数据数组 |
| `columns` | `MobileColumn[]` | 是 | — | 列配置 |
| `loading` | `boolean` | 否 | `false` | 是否加载中 |
| `rowKey` | `(row: T) => string \| number` | 否 | — | 稳定的 key 生成器 |
| `titleKey` | `string` | 否 | `"name"` | 标题字段路径 |
| `emptyText` | `string` | 否 | `"暂无记录"` | 空态文案 |

`MobileColumn` 结构：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `prop` | `string` | 支持点路径取值（如 `"company.name"`） |
| `label` | `string` | 左对齐标签 |
| `formatter` | `(row: T) => unknown` | 自定义单元格值 |
| `slot` | `string` | 自定义插槽名 |

Slot：

| Slot 名称 | 插槽作用域 | 说明 |
| --- | --- | --- |
| `actions` | `{ row }` | 卡片底部操作区 |
| 任意槽名 | `{ row }` | 当 `columns[].slot` 匹配时传入对应行 |

内部对 `titleFor` 做了三级兜底：`titleKey` → 第一列值 → `"未命名"`；并对 `colKey` 以 `prop || slot || label` 作为稳定键。卡片进入时播放 `fade-in-up`，前 4 张依次错峰 28ms。

**章节来源**
- [MobileCards.vue:1-153](file://BusinessCompetitionManagerWebFrontend/src/components/common/MobileCards.vue#L1-L153)

### UpdateLogDialog — 变更记录抽屉

挂载在布局根节点，登录后检查最新版本更新日志，若需展示则弹出自闭对话框；关闭时异步标记已读。

主要特性：

- `append-to-body` 确保弹窗不被 `backdrop-filter` 裁剪；
- `close-on-click-modal=false` 防误关；
- 通过 `getLatestUpdateLog` 拉取最新记录，仅在 `shouldShow && log` 时可见；
- 关闭时调用 `markUpdateLogRead(id)`，失败不打扰用户（下次再提示）；
- 内容区域固定最大高度 `52vh` 并滚动。

**章节来源**
- [UpdateLogDialog.vue:1-105](file://BusinessCompetitionManagerWebFrontend/src/components/common/UpdateLogDialog.vue#L1-L105)

### BigNumberInput — 大整数/金额输入校验

安全承载 `> 2^53` 的数字字符串，不做数值计算，仅做搬运与宽松校验。

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `modelValue` | `string \| number \| null` | 否 | `''` | 双向绑定值 |
| `placeholder` | `string` | 否 | `''` | 占位提示 |
| `disabled` | `boolean` | 否 | `false` | 禁用 |
| `readonly` | `boolean` | 否 | `false` | 只读 |
| `size` | `"large" \| "default" \| "small"` | 否 | `"default"` | 尺寸 |
| `min` | `number` | 否 | 不限 | 宽松下限 |
| `max` | `number` | 否 | 不限 | 宽松上限 |
| `clearable` | `boolean` | 否 | `false` | 可清空 |
| `inputStyle` | `Record<string, string>` | 否 | `{}` | 内联输入样式 |

正则 `NUM_RE = /^[+-]?\d+(\.\d+)?$/` 校验纯数字；`clean` 剥离千分位逗号、空格、全角逗号与下划线，兼容粘贴含分隔符的内容；空串交由表单必填校验处理；超出 `min/max` 时增加红色边框阴影。

**章节来源**
- [BigNumberInput.vue:1-95](file://BusinessCompetitionManagerWebFrontend/src/components/common/BigNumberInput.vue#L1-L95)

## 业务组件

### ChangePasswordDialog — 修改密码弹窗

位于 `src/components/ChangePasswordDialog.vue`，通过 Pinia 的 `useAuthStore` 完成改密与会话清理。

Props：

| 名称 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `modelValue` | `boolean` | 是 | 对话框显控（`v-model`） |

事件：`update:modelValue`。

表单校验规则：

| 字段 | 规则 | 触发时机 |
| --- | --- | --- |
| `oldPassword` | 必填 | `blur` |
| `newPassword` | 必填、长度 8–128 | `blur` |
| `confirmPassword` | 必填 + 一致性自定义校验 | `blur`、`change` |

提交流程：校验通过后调用 `api.changePassword(oldPassword, newPassword)`，成功后弹出成功提示、关闭弹窗、调用 `auth.clearSession()` 清空会话并跳转登录页。由于后端会顶号（tokenVersion+1），必须同步清除本地会话。新增密码改动后会重新校验确认字段，避免先填确认后改新密码导致校验状态过期。

样式注意事项：`append-to-body` 必须开启——因为该组件挂在 `.topbar`（设置了 `backdrop-filter`）内部，不开启会导致弹窗被裁剪消失。

**章节来源**
- [ChangePasswordDialog.vue:1-121](file://BusinessCompetitionManagerWebFrontend/src/components/ChangePasswordDialog.vue#L1-L121)
- [auth.ts:1-153](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L153)

### JoinTicketOverlay — 组队票据悬浮窗

位于 `src/components/competition/JoinTicketOverlay.vue`，是复杂的沉浸式出票展示组件，包含出票机、票面、副券、撕票手势、截图下载等功能。

关键 Props：

| 名称 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `competitionId` | `number` | 是 | — | 比赛 id |
| `competitionName` | `string` | 是 | — | 比赛名 |
| `identityLabel` | `string` | 否 | `''` | 身份标签 |
| `userName` | `string` | 否 | `''` | 持有人名 |
| `joinedAt` | `string` | 否 | `''` | 加入时间 |
| `ticketImage` | `string` | 否 | `''` | 票据图片地址 |
| `ticketNo` | `number \| string \| null` | 否 | `null` | 票据编号 |
| `inline` | `boolean` | 否 | `false` | 页面内静态预览 |
| `bare` | `boolean` | 否 | `false` | 仅票面（无背景/按钮） |
| `showTearHandle` | `boolean` | 否 | `true` | 是否显示撕票根手柄 |
| `torn` | `boolean` | 否 | `false` | 初始即剪开 |
| `imageOnly` | `boolean` | 否 | `false` | 只显示图片本身 |
| `stub` | `boolean` | 否 | `false` | bare 模式下保留副券 |

事件：`enter`、`skip`。

内部机制：

- 使用 `Teleport to body` 脱离父级 `overflow:hidden` 限制；
- 使用 `useAuthedImage` 缓存受保护的图片 URL（解决不带 Authorization 头 401 的问题）；
- 阶段态 `phase = 'flying' | 'settled'` 驱动出票动画；
- 提供 `downloadTicket` 下载票据、`onEnter` 进入比赛。

**章节来源**
- [JoinTicketOverlay.vue:1-200](file://BusinessCompetitionManagerWebFrontend/src/components/competition/JoinTicketOverlay.vue#L1-L200)
- [useAuthedImage.ts:1-66](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts#L1-L66)

## Composable 复用方式

### useNotifications — 集中式消息提醒

提供 WebSocket 实时通知通道（`/ws/notifications`），负责鉴权、自动重连、心跳保活、按比赛作用域订阅、游标持久化与增量重放。

核心导出成员（部分）：

| 名称 | 说明 |
| --- | --- |
| `startNotifications` | 启动通知客户端 |
| `stopNotifications` | 停止通知客户端 |
| `useResourceRefresh` | 监听资源变更并触发回调（400ms 去抖） |
| `NotificationPayload` | 通知载荷类型 |
| `ResourceChangeEvent` | 资源变更事件类型 |

运行时细节：

- 连接断开重试延迟从 1000ms 起步；
- 支持 `replay` 续拉，每页 200 条，单次最多 `MAX_REPLAY_PAGES = 20`；
- 系统级作用域 `GLOBAL_SCOPE = 'global'`，有比赛上下文时用 `competitionId` 作用域；
- 心跳检测半开连接，NAT/代理静默断开后强制重连；
- 控制帧（`pong`、`resource:subscribed`、`resource:unsubscribed`、`resource:denied`）不得进入通知处理器。

`MessageToastHost.vue` 在其之上再包装一次：收到 `type === 'notification'` 时通过 `ElNotification` 弹出，点击跳转消息中心。

**章节来源**
- [useNotifications.ts:1-200](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L200)
- [MessageToastHost.vue:1-43](file://BusinessCompetitionManagerWebFrontend/src/components/MessageToastHost.vue#L1-L43)

### useListOptions — 分页、排序、搜索之外的“下拉选项”通用能力

注意：该 Composable 实际承担的是 **动态下拉选项懒加载**（按 `REF:<table>` / `LIST:<table>` 引用表取数），而非列表分页本身（分页由各视图自行维护）。

核心导出：

| 名称 | 签名 | 说明 |
| --- | --- | --- |
| `optionsFor` | `(type) => ListOption[]` | 按类型键取选项，同时识别 `LIST:` 与 `REF:` |
| `ensure` | `(table) => Promise<ListOption[]>` | 懒加载并缓存某表的选项 |
| `listTableOf` | `(type) => string` | `LIST:parts` → `parts` |
| `refTableOf` | `(type) => string` | `REF:companies` → `companies` |
| `nameFor` | `(type, id, fallback?) => string` | 按 ID 取展示名，找不到退回原始 name |

内置数据源映射（`LOADERS`）：`materials`、`parts`、`products`、`fuels`、`tech_nodes`、`infrastructures`、`warehouses`、`production_lines`、`vehicles`、`cities`、`companies`、`regions`、`map_nodes`。其中 `map_nodes` 会过滤掉自动命名的路网点（正则 `\s*节点\(`）并去重同名项。

对于不在 `LOADERS` 中的表，会走 `loadDynamicType` 从数据建模 API（`dataModelApi.listTypes` / `listRecords`）读取，同页同表只拉一次。

**章节来源**
- [useListOptions.ts:1-181](file://BusinessCompetitionManagerWebFrontend/src/composables/useListOptions.ts#L1-L181)

### useMotion — 进出场动画

提供两类动效工具，均遵守系统「减少动态效果」偏好（`prefers-reduced-motion: reduce`）。

| 名称 | 说明 |
| --- | --- |
| `prefersReducedMotion` | 检测系统偏好，服务端渲染时默认返回 `false` |
| `useCountUp` | 数值滚动，首次赋值不播动画，卸载取消 rAF |
| `useFlash` | 临时高亮（闪一下类），适合推送更新的元素 |

`useCountUp` 选项：

| 名称 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `duration` | `number` | `600` | 动画时长（毫秒） |
| `precision` | `number` | `0` | 小数精度 |

缓动函数为 `easeOutExpo`。

**章节来源**
- [useMotion.ts:1-99](file://BusinessCompetitionManagerWebFrontend/src/composables/useMotion.ts#L1-L99)

### useBreakpoint — 断点监听

基于 `matchMedia` 的响应式断点（纯展示层），与 `variables.scss` 中的 `@media` 一致。

返回值：

| 名称 | 类型 | 说明 |
| --- | --- | --- |
| `isMobile` | `Ref<boolean>` | ≤ 640px |
| `isTablet` | `Ref<boolean>` | ≤ 1024px |
| `isCompact` | `ComputedRef<boolean>` | 等于 `isTablet`，供 `SearchToggle` 等使用 |
| `isPhone` | `ComputedRef<boolean>` | 等于 `isMobile` |

兼容性：旧浏览器无 `addEventListener` 时降级为 `resize` 轮询；卸载时自动移除监听器。

**章节来源**
- [useBreakpoint.ts:1-55](file://BusinessCompetitionManagerWebFrontend/src/composables/useBreakpoint.ts#L1-L55)

### useCatalog — 侧边栏目录数据

产业 / 字段 / 合同类型的“键 → 中文名”目录，按比赛维度缓存，并发请求合并，失败不清空旧值并自动重试。

| 名称 | 类型 | 说明 |
| --- | --- | --- |
| `industries` | `Ref<IndustryOption[]>` | 产业列表 |
| `fields` | `Ref<IndustryFieldMeta[]>` | 字段元信息 |
| `contractTypes` | `Ref<ContractType[]>` | 合同类型 |
| `loading` | `Ref<boolean>` | 是否在加载 |
| `ready` | `Ref<boolean>` | 是否已完成首次加载 |
| `industryLabel` | `(key) => string` | 产业键 → 中文名 |
| `fieldLabel` | `(key) => string` | 字段键 → 中文名 |
| `contractTypeLabel` | `(key) => string` | 合同类型键 → 中文名 |
| `inputLabel` | `(typeKey, inputKey) => string` | 合同输入项键 → 插件 `INPUT_SCHEMA[].label` |
| `partyRoleLabel` | `(typeKey, role) => string` | 参与方角色 → 中文名 |
| `industryOptions` | `ComputedRef` | value=key、label=中文的选项数组 |
| `fieldOptions` | `ComputedRef` | 同上 |
| `reload` | `() => void` | 手动重新加载 |

缓存策略：`cache Map<string, CatalogEntry>` 以比赛 id 为键，`pending` 承诺合并重复请求；`useResourceRefresh(['packages', 'basedata'], ...)` 在包导入或基础数据变更时失效并重载。

**章节来源**
- [useCatalog.ts:1-182](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L1-L182)

### useAuthedImage — 头像资源缓存与回退

为受保护的文件（`/api/files/view/...`）提供带鉴权的 `<img>` 源，避免不带 `Authorization` 头导致 401。

| 名称 | 类型 | 说明 |
| --- | --- | --- |
| `source` | `() => string \| null \| undefined` | 返回图片 URL 的 getter |

返回值：`src` Ref，指向一个 `object URL`。

内部机制：

- 通过 `fetch` 携带 `Bearer <accessToken>` 获取 blob；
- 遇到 401 会自动调用 `ensureFreshAccessToken()` 刷新令牌并重试一次；
- 使用 `epoch` 防竞态：source 快速变化时旧响应不会覆盖新图；
- 组件卸载或 source 变为空时调用 `URL.revokeObjectURL` 释放引用。

**章节来源**
- [useAuthedImage.ts:1-66](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts#L1-L66)

### useStockSync — 股票数据同步（补充参考）

虽然不属于本文重点，但它是 `composables` 的典型范例：基于 `shallowRef` + Map 幂等覆盖、去抖 1500ms、窗口隐藏退避 10s、增量失败回退 snapshot 重试一次，并按 code/id 统一排序发布。

**章节来源**
- [useStockSync.ts:1-200](file://BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts#L1-L200)

## 组件间通信约定

### provide / inject 场景

项目整体倾向于 **props down / events up** 与 Pinia 全局状态，而非依赖 `provide/inject`。现有 composable 多通过函数参数注入上下文（例如 `useListOptions(cid)`、`useCatalog(cidSource)`）来共享数据。新增通信时优先选择这两种方式。

### 事件冒泡与 $emit 命名

项目中统一的 `$emit` 命名规范如下：

| 模式 | 示例 | 约定 |
| --- | --- | --- |
| 子向父单向事件 | `@click="onClose"` 后 `emit('update:...')` | 变更类事件一律使用 `update:xxx`（Vue 3 `v-model` 语法糖） |
| 模型绑定 | `defineEmits<{ 'update:modelValue': [string] }>()` | 所有 `v-model` 双向绑定的组件必须使用 `update:modelValue` |
| 非表单事件 | `defineEmits<{ enter: []; skip: [] }>()` | 小写驼峰；调用时用 kebab-case（如 `@enter`、`@update-page`） |

具体体现：

- `TablePager` 暴露 `update:page`、`update:pageSize`；
- `SearchToggle` 暴露 `update:modelValue`；
- `BigNumberInput` 暴露 `update:modelValue`（注意始终输出 clean 后的字符串）；
- `JoinTicketOverlay` 暴露 `enter`、`skip`；
- `UpdateLogDialog` 通过 `el-dialog` 的 `v-model`（内部等价 `update:modelValue`）控制显隐。

```mermaid
sequenceDiagram
    participant Parent as "父组件"
    participant Pager as "TablePager"
    participant Child as "业务组件"

    Parent->>Pager: :total :page :pageSize
    Pager->>Parent: @update:page(value)
    Pager->>Parent: @update:pageSize(value)
    Parent->>Child: modelValue / v-model
    Child->>Parent: update:modelValue(newValue)
    Parent->>Child: enter / skip（kebab-case）
```

**图表来源**
- [TablePager.vue:1-38](file://BusinessCompetitionManagerWebFrontend/src/components/common/TablePager.vue#L1-L38)
- [SearchToggle.vue:1-93](file://BusinessCompetitionManagerWebFrontend/src/components/common/SearchToggle.vue#L1-L93)
- [BigNumberInput.vue:1-95](file://BusinessCompetitionManagerWebFrontend/src/components/common/BigNumberInput.vue#L1-L95)
- [JoinTicketOverlay.vue:1-200](file://BusinessCompetitionManagerWebFrontend/src/components/competition/JoinTicketOverlay.vue#L1-L200)

## 新增组件的标准写法

推荐遵循以下结构与规范。

### 1. template / script setup / style scoped

采用单文件组件 SFC 三段式：

- `<template>` 中所有业务 HTML；
- `<script setup lang="ts">` 中声明 `defineProps`、`defineEmits`、响应式变量与函数；
- `<style scoped>` 中以 BEM 或模块化的命名组织样式。

### 2. 导出 Props 用 TypeScript 联合类型标注

使用 `withDefaults` + `defineProps<{ ... }>()` 的模式，明确每个字段的类型、是否可选以及默认值。可选项使用 `?` 并在 `withDefaults` 中给出工厂默认值（对象/数组应写返回函数）。

示例结构参考：

- 可选字符串：`hint?: string`，默认 `''`；
- 可选数组：`pageSizes?: number[]`，默认 `() => [20, 50, 100]`；
- 可选对象：`inputStyle?: Record<string, string>`，默认 `() => ({})`；
- 可选数字：`rows?: number`，默认 `6`。

### 3. 提供最小可用示例

一个新组件应当至少满足：

1. 能独立渲染不出错；
2. 所有 `required` Props 都有合理默认值（或在文档中标注为必填）；
3. 对外暴露的事件使用 kebab-case 形式（`update:page`、`update:modelValue` 等）；
4. 副作用（定时器、事件监听、WebSocket 订阅）在 `onBeforeUnmount` / `onUnmounted` 中清理；
5. 如有网络请求，失败分支应静默处理，不阻塞主流程（参考 `FiscalYearBadge`、`UpdateLogDialog`）。

### 4. 与既有组件协作约定

- 若需要响应式宽度，统一使用 `useBreakpoint`；
- 若需要动画，统一使用 `useMotion` 并尊重 `prefers-reduced-motion`；
- 若需要下拉选项，统一使用 `useListOptions`；
- 若需要展示行业/字段中文名，统一使用 `useCatalog`；
- 若需要受保护图片，统一使用 `useAuthedImage`；
- 若需要弹出通知，统一使用 `useNotifications` 提供的 `useResourceRefresh` 或直接结合 `MessageToastHost`。

```mermaid
flowchart TD
    Start(["新增组件"]) --> Decide{"是否需要外部数据?"}
    Decide -->|"是"| UseCatalog["useCatalog / useListOptions"]
    Decide -->|"否"| NoData["纯 UI 组件"]
    UseCatalog --> Style["style scoped 样式"]
    NoData --> Style
    Style --> Props["defineProps withDefaults"]
    Props --> Events["defineEmits (kebab-case)"]
    Events --> Lifecycle["onMounted / onBeforeUnmount 管理副作用"]
    Lifecycle --> Test["最小可用示例"]
    Test --> Done(["完成"])
```

[此图为概念性工作流示意，不映射具体源码，故不提供图表来源]

## 常见问题排查

### 问题一：Props 必填校验缺失

**症状**：组件渲染出乱码或空态，控制台无声报错；或 `undefined` 一路传到深层属性抛 `TypeError`。

**排查建议**：

- 凡是在模板里直接 `{{ prop.xxx }}` 的属性，如果上游可能传 `null`/`undefined`，应在组件入口处显式判空并返回（参考 `useCatalog` 中的 `String(key ?? '')` + `?? raw` 兜底）；
- `PageHeader.hint`、`SearchToggle.placeholder` 等可选字段必须给 `withDefaults` 默认值；
- `UpdateLogDialog` 使用可选链 `log?.version`、`log?.title` 避免空引用。

**相关实现位置**

- [PageHeader.vue:1-20](file://BusinessCompetitionManagerWebFrontend/src/components/common/PageHeader.vue#L1-L20)
- [SearchToggle.vue:40-60](file://BusinessCompetitionManagerWebFrontend/src/components/common/SearchToggle.vue#L40-L60)
- [useCatalog.ts:95-130](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L95-L130)

### 问题二：TablePager 与上层分页状态不同步

**症状**：切换“每页条数”后列表页数不变；或翻页后页码回到 1；或出现两条分页器（自己内部 + 上层）互不相干。

**原因**：`TablePager` 只做 props 透传与 `emit('update:page'|'update:pageSize')`，不持有自身状态。如果上层没有在同一个响应式对象里同时维护 `page` 与 `pageSize`，就会产生双份状态。

**解决步骤**：

1. 在上层创建一个对象，例如 `{ page: 1, pageSize: 20, total: 0 }`；
2. 组件处使用 `v-model:page`、`v-model:pageSize`；
3. 分页查询函数只接受 `page` 与 `pageSize` 两个参数，不要混用内部状态；
4. 保证 `total` 由真实结果长度（或后端返回总数）回填。

**相关实现位置**

- [TablePager.vue:1-38](file://BusinessCompetitionManagerWebFrontend/src/components/common/TablePager.vue#L1-L38)

### 问题三：FiscalYearBadge 财年边界值异常

**症状**：财年还未开始或已结束时分红点颜色不对；时长显示为 `NaN`；或 `FYNaN` 字样。

**原因与定位**：

- `openedAt` 非合法日期时 `new Date(...).getTime()` 得到 `NaN`，需用 `Number.isFinite(start)` 判断（已实现）；
- `current` 严格匹配 `y.status === 'OPEN'`，若后端枚举不一致会得到 `null`，此时走 `target` 回退逻辑；
- `target` 用 `sort((a, b) => b.year - a.year)[0]` 取最大年份，年份越小排序正确，年份越大的反而排在前面，因此顺序是正确的（降序取第 0 项）；
- `stateLabel` 在未 `loaded` 时显示 `'财年加载中'`，`!target` 时显示 `'暂无财年'`；
- 定时器在 `onBeforeUnmount` 中清理，但**组件实例未销毁时**（例如 keep-alive）会导致间隔累积。

**解决步骤**：

1. 检查后端返回的财年 `status` 是否为 `'OPEN'`；
2. 检查 `openedAt` 是否为合法 ISO 时间字符串；
3. 若为 keep-alive 环境，注意定时器累积问题，可在 `onActivated` 中重启；
4. 查看 `ariaLabel` 拼接结果是否为 `FYNaN …` 来反向定位。

**相关实现位置**

- [FiscalYearBadge.vue:1-100](file://BusinessCompetitionManagerWebFrontend/src/components/common/FiscalYearBadge.vue#L1-L100)

### 其他高频注意点

| 场景 | 现象 | 原因与解法 |
| --- | --- | --- |
| `ChangePasswordDialog` 弹窗不出现 | 弹窗被裁剪 | `.topbar` 有 `backdrop-filter` 使其变成包含块，必须启用 `append-to-body` |
| `BigNumberInput` 超长数字丢失精度 | 末尾几位变化 | 组件始终以**字符串**流转，禁止用 `Number()` 转换后回写 |
| `BigNumberInput` 粘贴千分位报错 | 校验失败 | `clean` 会剥离 `,`、`，`、空格、下划线，请确保上游传递的是干净值 |
| `SearchToggle` 失焦后不收起 | 占据顶栏空间 | 失焦回调仅在 `modelValue` 为空时才收起 |
| `MobileCards` 标题空白 | 显示“未命名” | `titleKey` 不存在于该行，回退到第一列值，仍为空才兜底 |
| `useNotifications` 通知重复 | 重复弹出 | 服务端 `seq` 已去重；若仍重复检查是否多实例启动 |
| `useCatalog` 切比赛后数据陈旧 | 显示上次数据 | 按比赛 id 缓存，切换时 `watch` 会触发重新加载 |

**章节来源**
- [ChangePasswordDialog.vue:1-30](file://BusinessCompetitionManagerWebFrontend/src/components/ChangePasswordDialog.vue#L1-L30)
- [BigNumberInput.vue:1-95](file://BusinessCompetitionManagerWebFrontend/src/components/common/BigNumberInput.vue#L1-L95)
- [SearchToggle.vue:60-93](file://BusinessCompetitionManagerWebFrontend/src/components/common/SearchToggle.vue#L60-L93)
- [MobileCards.vue:1-60](file://BusinessCompetitionManagerWebFrontend/src/components/common/MobileCards.vue#L1-L60)
- [FiscalYearBadge.vue:1-100](file://BusinessCompetitionManagerWebFrontend/src/components/common/FiscalYearBadge.vue#L1-L100)
- [useCatalog.ts:1-60](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L1-L60)
- [useNotifications.ts:1-120](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L120)

## 结论

本项目的前端通用层建立在清晰的“组件 - Composable - Store - API 类型”四层结构之上：

- **组件层**（`common` + 业务组件）专注 UI 呈现，Props 用 TypeScript 联合类型严格标注，对外暴露的事件统一使用 kebab-case；
- **Composable 层**（`composables`）封装跨组件的响应式逻辑，并通过函数参数或 Getter 注入上下文，避免隐式依赖；
- **Store 层**（`auth.ts`）承载认证与会话这类真正的全局状态；
- **类型层**（`api/types.ts`）固化前后端契约，使 JSON 解析与表单校验有类型保障。

遵循本文档的命名约定、默认值策略与生命周期清理习惯，可以在保证一致性的前提下快速新增组件与功能。遇到问题时，优先检查 Props 默认值、`v-model` 双向绑定的一致性、以及定时器/监听器是否在卸载时被清理。