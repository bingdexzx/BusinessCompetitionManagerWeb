# Design QA 报告 — BCM 前端全量审查

> **修复记录（2026-12-16，两轮）**
>
> **第一轮**：blocker、major 2-6、P1 设计债全部修复（vue-tsc/eslint/vitest/axe/截图复验通过）。
>
> **第二轮（拿到测试账号 RICE 后，登录后页面渲染验证）**：
> - 发现并修复 el-link 无 href 时不具备键盘语义（`<a>` 无 tabindex、Enter 不触发）——三处改用 `el-button link`（原生 button），实测：Tab 10 步可达合同按钮，Enter 成功导航至合同详情。blocker 彻底关闭。
> - 修复共享层 a11y：TopBar 比赛切换器/合同/股票筛选控件与搜索框 aria-label、Settings 开关与表格内数字输入 aria-label、FiscalYearBadge 可见文本与可访问名一致、AppSidebar 组标题对比度（#9ca3af→--el-text-color-regular）、AppLayout 内容区改 `<main>`（所有登录后页面获得 main landmark）、AppSidebar 根改 `<aside>`、el-menu-item-group 加 `role="group"`。
> - **Major 7 移动适配完成**：15 张表格 × 11 个视图接入 MobileCards/useBreakpoint（UserManagement、FieldLogs、Settlement×4、Logs、UpdateLogs、Plugins、SchoolManage、StockAdmin×2、FiscalSnapshots、CompanyManagement、Fiscal）；**DynamicDataView 例外**——列完全由数据模式动态生成（5 种特殊渲染+关系列），MobileCards 静态列模型不适配，按报告兜底方案保留横向滚动。375px 视口实测：有数据的 4 页正确渲染卡片（7/20/1/30 张），空数据页正确显示卡片空态；桌面端回归确认表格正常（1/1/1/3 张可见）。
> - 复验：vue-tsc / eslint / vitest 8 用例 / 桌面+移动双端截图。
>
> **遗留（needs-design-decision / Element Plus 上游限制）**：
> 1. 侧栏 el-menu-item-group 的 ARIA 结构（aria-required-children/parent、list）：EP 内部 `<li>→<ul>→li[menuitem]` 嵌套不符合 ARIA menu 语义，需产品决策（改 el-sub-menu 会引入折叠交互）。
> 2. el-pagination 的「每页条数」选择器无可访问名称：EP 未透传 aria 属性（sizes 组件硬编码），需上游修复或全局 DOM patch（不建议）。
> 3. P2 设计债（间距令牌、静态内联 style、字号 px、非标断点归并）与 StockMarketView CSS 侧 MA 图例色镜像未动。
>
> 以下为审查时的原始记录。

生成时间：2026-12-16 · 审查范围：BusinessCompetitionManagerWebFrontend/src（50 个 .vue + 35 个 .ts + 2 个样式文件，共 87 个文件全量扫描）

**总判定：Fail（实现质量维度）——视觉还原度无法判定（无设计契约）**

- 视觉一致性 vs 设计稿：**Inconclusive**。仓库内不存在 DESIGN.md / SCREEN_SPEC.md / Figma 导出 / 基线截图，没有任何可对照的「源真值」。本次审查不评估「是否按设计稿实现」。
- 实现质量（组件对齐 / 设计债 / 可访问性 / 响应式 / 状态覆盖）：可访问性维度存在 1 项 blocker + 5 项 major，其余维度整体良好但有系统性债务。

## 审查证据

- 设计契约：**缺失**（DESIGN.md、SCREEN_SPEC.md 均不存在）。事实上的令牌契约 = [variables.scss](../../src/assets/styles/variables.scss)（颜色/圆角/阴影/字号/动效/断点令牌）+ [global.scss](../../src/assets/styles/global.scss)（Element Plus 覆盖层 + 页面原语类）。
- 渲染证据：登录页/注册页（1440×900，[截图](../actual/login.png)），axe-core 全量规则扫描（[a11y.json](reports/a11y.json)）。
- 自动化报告：[design-debt.json](reports/design-debt.json)（1000 条，截断）、[component-alignment.json](reports/component-alignment.json)（17 条）、[a11y.json](reports/a11y.json)（9 条）。
- 静态深查：3 路并行代码级审查（a11y / 响应式+状态 / 令牌遵循度），全部发现经主审逐条核实，排除 7 类误报（见「已排除的误报」）。
- 局限：登录后页面无测试账号，未能做渲染层扫描；a11y 深查以代码级审查覆盖（25+ 视图）。

## Blockers

### 1. 合同列表只能靠鼠标整行点击进入，键盘/读屏用户无法查看任何合同

- Severity: blocker（阻断核心流程的无障碍路径）
- Evidence: [ContractsView.vue:506](../../src/views/ContractsView.vue) `@row-click="openDetail"`；合同名列 511-514 是纯 `<span>`；全文件无 el-link / tabindex / keydown；**全 src 无一处 el-link**（grep 0 命中）。
- Observed: el-table 行不可聚焦，键盘用户 Tab 遍历只能落在筛选栏与「新建合同」按钮上。
- Expected: 合同名称列提供键盘可达的入口（el-link / 行内按钮 / row-keydown + 聚焦行）。
- 触发场景：合同工作台是赛事核心操作面（提交/确认/落账入口），键盘与读屏用户完全无法进入详情与状态机操作。
- Recommended fix: 合同名改 `<el-link type="primary" @click="openDetail(row)">`（同时解决读屏可达名）；或给表格加 row 键盘处理。
- 同型问题（有替代路径，随行修复）：[CompanyManagementView.vue:34](../../src/views/CompanyManagementView.vue)（公司详情只能点行）、[StockMarketView.vue:627](../../src/views/StockMarketView.vue)（只能点行选股，键盘用户看不到 K 线）。
- Verification: 键盘 Tab → Enter 可打开任一合同详情；axe 复扫 0 critical。

## Major Issues

### 2. 公开表单页输入缺少可访问名称（仅 placeholder）

- Evidence: 登录页两个输入经 DOM 检查确认无 aria-label/labelledby/title（仅 `placeholder="用户名"/"密码"`，axe 在该页漏报）；注册页学校下拉被 axe 实锤 critical（[RegisterView.vue:163-179](../../src/views/RegisterView.vue) el-select 无 label），displayName 等同为无 label 仅 placeholder 模式（RegisterView.vue:153-161）。
- 触发场景：读屏用户登录/注册时听到的是无名编辑框；placeholder 在输入后消失，明眼用户也会失去字段提示。
- Recommended fix: el-form-item 加 `label` 属性（注册页可见 label 也是 UX 收益）；至少给 el-input/el-select 传 `aria-label`。

### 3. `<html lang="">` —— 语言未声明

- Evidence: [index.html:2](../../index.html)。读屏会按错误语言/发音引擎朗读中文界面；axe serious。
- Recommended fix: 改为 `<html lang="zh-CN">`（一行修复）。

### 4. RegionOverviewView 图标操作键盘不可达

- Evidence: [RegionOverviewView.vue:48-49、61-62、86-87、101](../../src/views/RegionOverviewView.vue)：`el-icon`（渲染为 `<i>`）直挂 `@click` 做「编辑/删除/修改值」，无 tabindex/keydown，可达名仅靠 title。
- 触发场景：键盘用户无法增删区域需求/数据框；读屏听到无名 `<i>`。
- Recommended fix: 换成 icon-only `<el-button link circle :icon="..." aria-label="编辑" />`。

### 5. 地图管理器的创建/右键操作为鼠标专属

- Evidence: [MapsManager.vue:304](../../src/views/data-management/MapsManager.vue)（@contextmenu）、597（「双击空白区域新建节点」）、782-783（右键菜单项为无 tabindex 的 div）；全文件 0 处 keydown/tabindex。
- 触发场景：新建地图节点**没有工具栏替代入口**，键盘用户在该页无法完成任何创建操作。
- Recommended fix: 新建节点提供工具栏按钮；右键菜单改 el-dropdown 或补键盘事件。

### 6. K 线图与模型关系图无任何非视觉替代

- Evidence: [StockMarketView.vue:689](../../src/views/StockMarketView.vue)（裸 div canvas，无 role/aria-label，OHLC 只存在于 hover tooltip；690 行操作提示「滚轮缩放·拖拽平移」也是纯鼠标指令）；[DataModelingView.vue:65](../../src/views/DataModelingView.vue)（schema-graph 同型）。
- 触发场景：读屏用户对 K 线区域零感知；键盘用户无法查看历史行情。
- Recommended fix: 图表容器加 `role="img" :aria-label="现价/涨跌摘要"`；头部现价文本已有（667-679），补一条 OHLC 摘要文本即可。

### 7. 11 个表格为主的列表页无移动端适配

- Evidence（均含 el-table、无 @media/matchMedia/MobileCards）: UserManagementView、FieldLogsView、SettlementView、LogsView、UpdateLogsView、PluginsView、SchoolManageView、StockAdminView、FiscalSnapshotsView、CompanyManagementView、DynamicDataView。
- 背景矛盾：断点体系（useBreakpoint.ts + variables.scss 1024/640 + MobileCards 组件）已经建成，但 useBreakpoint 全项目仅 [SearchToggle.vue:44](../../src/components/common/SearchToggle.vue) 一处调用，MobileCards 仅 MapsManager 使用——**体系存在、推广失败**。
- 触发场景：≤640px 手机上这些页面仍渲染横向滚动表格，且全局 640px 断点会对 el-form/el-dialog 做重排，交互可用性下降明显。
- Recommended fix: 优先级从高（赛事管理员现场用手机高频页：UserManagementView、FieldLogsView）逐步接 MobileCards / useBreakpoint；其余页面至少接受横向滚动。

## Minor Issues

- [MapsManager.vue:405](../../src/views/data-management/MapsManager.vue) 图例折叠头是 div @click，非按钮语义、不可聚焦（默认展开，内层 checkbox 可用，影响有限）。
- 登录/注册页无 `<main>` landmark（axe moderate）；页面骨架 `.page` 未带 landmark 语义。
- [AuditLogView.vue:320](../../src/views/AuditLogView.vue) 行展开用自造 `<button class="detail-toggle pressable">`（有焦点环，可用但绕过组件库）。
- 非标准断点 5 处：AuditLogView.vue:539(760px)、JoinTicketOverlay.vue:1366(680px)、ContractDetailView.vue:2054(1080px)、DataModelingView.vue:1872(960px)、StockManageView.vue:764/849(1100px)——与 1024/640 体系不一致，多为局部微调，建议归并或注释说明。

## Design Debt（按治理优先级）

### P1 — 机械替换即可消灭（约 90 处，纯收益）

| 类别 | 数量 | 代表证据 | 修法 |
|---|---|---|---|
| 与令牌同值的硬编码 hex | ~45 | DataModelingView.vue:792 `#4f46e5`(=--color-primary)、MapsManager.vue:1574 等 `#16a34a/#ef4444/#f59e0b`、LoginView.vue:129 `#f6f7fb`(=--color-bg) | 换 var()；ECharts/canvas 场景抽 TS 常量统一 import |
| rgba 字面量与 --color-*-rgb 同源 | ~36 | JoinTicketOverlay.vue:557-568/613/643、LoginView.vue:142/151 的 `rgba(79,70,229,x)` | 换 `rgba(var(--color-primary-rgb), x)`（正确写法已存在于 AppSidebar.vue:464） |
| global.scss 重抄自家软前景色 | 8 | global.scss:300-315、772-787 的 `#1d4ed8/#b45309/#15803d/#b91c1c` | 换 `var(--color-*-soft-fg)`（variables.scss:94-97 已定义） |
| chartTheme 双源 | — | [chartTheme.ts](../../src/utils/chartTheme.ts) 已定义 K 线全套色，StockMarketView.vue:273/335/345/829-837 全部重抄 | 改 import CHART_THEME |

### P2 — 需要小决策

- **间距无令牌可用**：项目没有 `--space-*` 刻度，AuditLogView/CompetitionDetailView 的 px 主要是 gap/padding——「无令牌可违反」。建议先补一套 4/8 基数间距令牌再治理。
- **静态内联 style 129 处**：过半是 el-select/el-input 定宽（SettlementView.vue:697/720 `width:220px`、StockAdminView.vue:806 等），应入 class 或 `.filter-bar` 统一宽度规则（global.scss:340 已有 200px 惯例）。
- **font-size 直写 px 133 处**（Top: MapsManager 32、DataModelingView 25）：换 `--font-*` 刻度。
- **global.scss 一次性值升令牌**：`#d5d9e2`/:39、`#b9bfcc`/:45（滚动条）、`#fafbfe`/:117/122（表头底色，AppSidebar.vue:421 复用中）。

### P3 — 可接受 / 低优先

- JoinTicketOverlay 的 205 处 px 集中在 9 组 @keyframes（撕票/出票/LED 动画表现层），属刻意微调；组件 a11y 规范（role=dialog、焦点管理、reduced-motion、Escape/Enter 键盘路径齐全），是全站 a11y 质量最高的组件之一。
- JoinTicketOverlay:123/126 与 FiscalYearBadge:92 的原生 `<button>`：均为带 type/焦点态的自定义原语，全局 `button:focus-visible` 兜底存在（global.scss:433-443），维持现状可接受，列为组件归并候选而非整改项。
- DataModelingView 的分段切换/卡片按钮（35/42/94/191/232）自造交互原语 5 处，建议未来抽共享 SegmentedControl/CardButton。

## 已排除的误报（拷问记录）

1. audit「global.scss:445 raw input」——CSS 注释文本里含 `<input>`，非模板元素。
2. audit「useListOptions.ts:21 raw table」——JSDoc 注释 `` `REF:<table>` ``，非标记。
3. MapsManager:42/76、DataModelingView:459、DynamicDataView:339、ProfileView:308 的裸 `<input type="file">`——隐藏文件选择器 + el-button 触发的标准模式，非绕过。
4. axe「.panel-entry-btn aria-prohibited」——vite-plugin-vue-devtools 开发注入按钮（vite.config.ts:21，仅 dev），非业务代码、不进生产。
5. MapsManager 节点类型默认色 `#409EFF/#67C23A`（1496-1530）——用户可选数据默认值，半合理，未计入债务。
6. 内联 `style="--anim-delay:60ms"`（CompetitionDetailView.vue:685）——交错入场动画参数，属合理原语用法。
7. 颜色唯一状态指示怀疑——StockMarketView 涨跌带 ± 号（fmtPct:216-219）、MessagesView 未读另有文字标签，均有非颜色辅助。

## 审查确认合格的方面

- **状态覆盖（Pass）**：抽查 8 个视图三态齐全——骨架屏（.skeleton/.metrics-loading/TableSkeleton）+ el-empty + catch→ElMessage 错误路径全部存在；主要列表页均配 el-pagination。
- **焦点体系（Pass）**：全局 `:focus-visible` 焦点环 + 表单控件豁免 + reduced-motion 全面支持（global.scss:433-457、1002-1019），设计意识好。
- **图标按钮命名（Pass）**：TopBar/CompetitionsView/TeamsView/StockAdminView 等 icon-only 按钮均有 aria-label；全站 8 处 img 均有 alt。
- **组件对齐（Pass）**：17 条「绕过」审计发现中 14 条为误报/合理模式，无真实绕过；Element Plus + 全局覆盖层的用法纪律良好。

## Automation Artifacts

- 设计债：`.design-qa/reports/design-debt.json`（扫描 87 文件，summary: px-magic 575 / inline-style 144 / hard-coded-color 147 / functional-color 134，1000 条截断）
- 组件对齐：`.design-qa/reports/component-alignment.json`（17 条）
- a11y：`.design-qa/reports/a11y.json`（login/register 两页，26/32 项 pass）
- 渲染截图：`.design-qa/actual/login.png`、`register.png`
- 审计工具：`.design-qa-tmp/`（插件脚本副本 + 最小依赖，可整目录删除；重跑方式见 design.qa.yaml）

## Verification Checklist

- [ ] 键盘 Tab+Enter 可打开合同详情（Blocker 1 修复后）
- [ ] axe 复扫 login/register：0 critical，html lang 通过
- [ ] RegionOverviewView 图标操作可 Tab 聚焦 + Enter 触发
- [ ] P1 令牌替换后重跑 design-debt 审计，同值 hex/rgba 归零
- [ ] 至少 1 个列表页接通 MobileCards 验证移动端链路
- [ ] 用 design-system-capture 生成 DESIGN.md，把 variables.scss 令牌面固化为契约（本次审查缺失的「源真值」）
