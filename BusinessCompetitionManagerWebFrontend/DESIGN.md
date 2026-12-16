---
version: alpha
name: BCM 商赛办赛系统设计契约
description: 从 variables.scss / global.scss / Element Plus 覆盖层与 35 个视图的既有实现捕获。视觉基调：亮色高级感、品牌靛紫渐变、柔和阴影、克制动效；控件规范以 2026-12 统一批次后的形态为准。
colors:
  primary: "#4f46e5"
  on-primary: "#ffffff"
  primary-rgb: "79, 70, 229"
  accent: "#8b5cf6"
  accent-2: "#06b6d4"
  brand-light-rgb: "99, 102, 241"
  ink: "#1a1d29"
  text-secondary: "#6b7280"
  text-tertiary: "#9ca3af"
  text-regular: "#374151"
  canvas: "#f6f7fb"
  surface: "#ffffff"
  surface-2: "#fbfbfd"
  surface-sunken: "#f3f4f8"
  hairline: "#eceef2"
  hairline-strong: "#e2e5eb"
  success: "#16a34a"
  success-soft-fg: "#15803d"
  warning: "#f59e0b"
  warning-soft-fg: "#b45309"
  danger: "#ef4444"
  danger-soft-fg: "#b91c1c"
  info: "#3b82f6"
  info-soft-fg: "#1d4ed8"
  up: "#ec0000"
  down: "#00a800"
  inverse: "#2c3544"
typography:
  display-md:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 24px
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: -0.01em
  heading-lg:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 20px
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: -0.01em
  heading-md:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: 0px
  body-md:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0px
  body-sm:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0px
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: 0px
  metric-value:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif"
    fontSize: 26px
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: 0px
rounded:
  none: 0px
  xs: 8px
  sm: 10px
  md: 14px
  lg: 18px
  xl: 24px
  full: 999px
spacing:
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 20px
  xl: 24px
  section: 28px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.body-md}"
    rounded: "{rounded.sm}"
    height: 32px
  button-plain:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.primary}"
    typography: "{typography.body-md}"
    rounded: "{rounded.sm}"
    height: 32px
  button-link:
    backgroundColor: "transparent"
    textColor: "{colors.primary}"
    typography: "{typography.body-md}"
  search-input:
    width: 220px
    rounded: "{rounded.sm}"
  filter-select:
    width: 200px
    rounded: "{rounded.sm}"
  filter-md:
    width: 150px
  filter-sm:
    width: 120px
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
  page-title:
    textColor: "{colors.ink}"
    typography: "{typography.heading-lg}"
  notice-info:
    backgroundColor: "rgba(59, 130, 246, 0.1)"
    textColor: "{colors.info-soft-fg}"
    rounded: "{rounded.sm}"
  metric-card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
  table-row-hover:
    backgroundColor: "#f1f0fd"
---

# BCM 商赛办赛系统 — 设计契约（DESIGN.md）

由 design-system-capture 从代码证据生成（2026-12-16）。**令牌唯一来源：`src/assets/styles/variables.scss`（CSS 变量）+ `global.scss`（Element Plus 覆盖层与页面原语）**。本文档把实现固化为契约，供 Design QA 自动化与 AI 生成防漂移使用。

## Overview

亮色高级感中后台：靛紫品牌渐变 + 白卡 + 柔和阴影 + 克制动效。技术栈 Vue3 + Element Plus（全局主题覆盖）+ ECharts。页面拼装规则：`page` 骨架 + PageHeader（标题/动作唯一入口）+ el-card 内容卡 + filter-bar 筛选行 + 表格（桌面 el-table / 手机 MobileCards）。所有视觉决策先查 variables.scss 令牌；控件形态遵从下方 Components 矩阵；无障碍（键盘焦点环、aria-label、reduced-motion）是契约的一部分，不是可选项。改动设计前先改令牌与本文档，再动视图。

## Shapes

- 圆角刻度 `{rounded.xs}`(8, 输入/tag) / `{rounded.sm}`(10, 按钮/输入/小卡) / `{rounded.md}`(14, 卡片/表格容器) / `{rounded.lg}`(18, 弹窗) / `{rounded.xl}`(24) / `{rounded.full}`(999, 圆形按钮/标签点)。
- Element Plus 映射：`--el-border-radius-base: 10px`、`--el-border-radius-small: 8px`、`--el-border-radius-round: 999px`；el-dialog 固定 `{rounded.lg}`。
- 卡片圆角手机端降为 `{rounded.sm}`（global.scss 640px 断点）。

## Colors

- 品牌主色 `{colors.primary}`（#4f46e5），主按钮/激活态使用品牌渐变 `--gradient-brand`（#6366f1→#8b5cf6→#06b6d4），**不是**纯色 primary；带透明度的品牌色一律用 `rgba(var(--color-primary-rgb), x)` / `rgba(var(--color-brand-light-rgb), x)`，禁止字面量 rgb。
- 画布 `{colors.canvas}`、卡面 `{colors.surface}`、凹面 `{colors.surface-sunken}`；文本三级：ink / text-secondary / text-tertiary。
- 软状态背景配对 foreground：success-soft → `{colors.success-soft-fg}` 等四对，**必须成对使用**（global.scss `.notice--*` / `.el-alert--*`）。
- 行情语义（A 股口径）：涨 `{colors.up}`、跌 `{colors.down}`，且必须配 ± 号/箭头等非颜色辅助（无障碍要求）。
- 深色反转面板 `{colors.inverse}`（地图左栏、行情图表底），前景 rgba(255,255,255,.92)。

## Typography

- 页面标题走 PageHeader 的 `page-title`（heading-lg），区块小标题 `.section-title`（heading-md），正文 body-md。
- 数字一律加 `.value-num`（tabular-nums），金额/行情/表格数字纵对齐。

## Layout

- 页面骨架：根元素 `class="xxx page"`（flex 纵向 + 16px 间距）；页面标题与动作区**只**由 `PageHeader` 组件承担（内部 `page-title` / `page-actions`）。
- 工具栏：`page-toolbar` 包裹 PageHeader；筛选行 `filter-bar`（标题下一行、独立于动作区）。
- 断点：≤1024 平板（侧栏抽屉、search-input 180px）、≤640 手机（密度收紧、search-input/filter-md/filter-sm 满宽、对话框近满宽）；JS 侧统一用 `useBreakpoint`（isCompact/isPhone），禁止自写 matchMedia。
- 卡片：**唯一卡片原语是 `el-card shadow="never"`**；el-card 内部再包内容区块。`.panel` 仅剩骨架屏与 ContractDetailView 页面区域布局两处合法用法，不得新增。

## Elevation & Depth

- 阴影刻度 `--shadow-xs/sm/md/lg/xl` + 品牌发光 `--shadow-glow(-sm)`（仅主按钮 hover 与强调位）。
- 遮罩两档：`--overlay-bg`（普通弹层）/ `--overlay-bg-strong`（全屏阻断），不做 backdrop blur。

## Components

- **按钮语义矩阵（2026-12 统一）**：
  - 主操作（新建/创建/发布/开始结算）：`type="primary"`（自动渲染品牌渐变）。success 色**只**用于状态语义，不用于创建类按钮。
  - 列表刷新（唯一形态）：`<el-button :icon="Refresh" :loading="<loading-ref>" @click="loadX">刷新</el-button>`。
  - 表格行内打开详情：`<el-button link type="primary" @click.stop="openDetail(row)">`。**禁止 el-link**（无 href 时不具备键盘语义）。
  - 危险操作：`type="danger"`；行内危险用 `link type="danger"`。
  - 键盘焦点：全局 `:focus-visible` 焦点环（global.scss:451-461），自定义原语必须保留。
- **筛选控件宽度刻度**：搜索框 `.search-input`（220/180/100% 随断点）、默认下拉 200px、`.filter-md` 150px、`.filter-sm` 120px。禁止内联 `style="width: xxxpx"` 与视图内重名类。
- **表格**：桌面 el-table（`table--sticky-head` 按需）；≤640 用 `MobileCards`（列配置 `columns`、标题 `titleKey/titleFormatter`），数据源与桌面同源。选择列（批量操作）仅桌面提供。
- **状态三件套**：加载（TableSkeleton / .skeleton / v-loading / .metrics-loading）、空（el-empty）、错误（catch → ElMessage + 页内 `.notice--danger` role=alert）。
- **图表**：颜色一律取自 `CHART_THEME`（utils/chartTheme.ts）或 `UI_COLORS`（utils/themeColors.ts），canvas 元素必须有 `role="img"` + 文字摘要 aria-label。
- **图标按钮**：icon-only 必须带 `aria-label`；装饰图标容器 `aria-hidden="true"`。

## Do's and Don'ts

- ✅ 新页面：`page` 骨架 + PageHeader + el-card + filter-bar + MobileCards，10 分钟内可拼出列表页。
- ✅ 新颜色/圆角/阴影：先查 variables.scss，有令牌用令牌；没有 → 先加令牌再使用。
- ❌ 禁止视图内重复定义全局已有的布局类（page-actions/page-toolbar/filter-bar 的变体）。
- ❌ 禁止 `rgba(79, 70, 229, x)` 字面量 → `rgba(var(--color-primary-rgb), x)`。
- ❌ 禁止整行点击进详情（el-table row-click）而无行内键盘可达入口。
- ❌ 禁止非 filterable/可见性隐藏的裸 input 承担唯一交互（无障碍名必须显式给出）。

## Responsive Behavior

- 见 Layout 断点；表格列表页移动端必须有 MobileCards 或明确的横向滚动豁免（当前豁免：DynamicDataView，动态 schema 列）。

## Known Gaps

- `needs-design-decision`：间距令牌尚未体系化（--space-* 缺失，本文档 spacing 为事实刻度推断）。
- `needs-design-decision`：侧栏 el-menu-item-group ARIA 结构不符合 menu 语义（EP 上游限制）。
- `needs-design-decision`：el-pagination 每页条数选择器无可访问名称（EP 不透传 aria）。
- StockMarketView CSS 侧 MA 图例色仍为字面量（JS 侧已单源化）。
- 实现偏差（2026-12-17 核对，待代码侧跟进）：
  - 筛选行「查询」按钮在 UserManagementView / SchoolManageView / AuditLogView / LogsView / PluginsView / FieldLogsView 仍为 `type="primary"`，与「整页只保留一个 primary」不一致；
  - 内联宽度：AuditLogView（170/180/320px）、UserManagementView（240px）、SchoolManageView（200px）等筛选控件未使用 `.search-input` / `.filter-*`；
  - `MobileCards` 已接入 11 个列表视图；ContractsView / StockMarketView / StockManageView / SettingsView 仍为桌面表格（DynamicDataView 为明确豁免）；
  - AppLayout.vue:54 与 MapsManager.vue:3946 仍自写 `matchMedia`；
  - 刷新按钮：DashboardView 缺 `:loading`、RegionOverviewView 手工 el-icon；
  - MapsManager（Konva）仍有字面量颜色未走 `UI_COLORS`。

## Drift Prevention

- 扫描配置 `design.qa.yaml` + 审计脚本（.design-qa-tmp/）：设计债 / 组件一致性 / 无障碍 / DESIGN.md 审计 / 设计系统捕获报告入 `.design-qa/reports/`（design-debt / component-alignment / a11y / design-md-audit / design-system-capture）。
- CI 建议项：grep 闸（禁止 `rgba(79, 70, 229`、`<el-link`、`style="width:` 于 views/）、axe 冒烟（登录页+注册页公开可扫）。
- 键盘路径冒烟：合同列表 Tab→Enter 打开详情（Playwright 脚本可复用 .design-qa-tmp/verify2.mjs 模式）。
