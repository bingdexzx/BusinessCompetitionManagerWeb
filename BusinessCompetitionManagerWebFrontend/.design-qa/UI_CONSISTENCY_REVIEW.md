# UI 控件一致性与风格统一审查（Component Library Alignment）

> **执行记录（2026-12-16/17，P1+P2+P3 全部完成）**：
> - **P1 机械统一**：刷新按钮 16 处统一为 `:icon="Refresh" :loading`（无 loading 态的 Dashboard 补 icon）；新建/保存按钮 success→primary ×3（UserManagement 新建账号、RegionOverview 添加需求+保存——同视图内 success/primary 混用已消除）；三个重名搜索类（search-input/filter-search/stock-search 同值 220px）合并为全局 `.search-input`（220/180/100% 三断点）；内联魔法宽度 → `.filter-md`(150px)/`.filter-sm`(120px) 刻度（FieldLogs/LogsView 共 7 处）；MapsManager 死代码 `.mm-title` 删除。
> - **P2 容器收敛（方向：el-card）**：PageHeader #actions 插槽去重包裹（MapsManager/StockManage/StockMarket 的 mm-actions 内层 div 删除——PageHeader 自带 page-actions）；head-actions→page-actions（ContractDetail 保留 role=group、UpdateLogs）；死 CSS 清除（mm-toolbar×3、page-head-actions）；global.scss 死枚举清理（6 前缀标题类/8 容器类/6 工具栏类枚举 → 仅 page-title/page-actions/page-toolbar）+ 标准 `.page-actions` 定义上收；.panel→el-card 转换 6 视图（FiscalView、SettingsView×4、FiscalSnapshots、AuditLog、CompanyManagement×2、TeamsView 空态）；保留的合法 .panel：骨架屏（Competitions/Dashboard/Contracts/CompetitionDetail）与 ContractDetailView 页面区域布局（head/track/main/aside）。**遗留死枚举已从 global.scss 移除**。
> - **P3 固化契约**：[DESIGN.md](../../DESIGN.md) 已生成并通过 design-md 审计（frontmatter 可解析、章节齐全），含按钮语义矩阵/宽度刻度/卡片原语规则/Do&Don't/防漂移闸。
> - 复验：vue-tsc / eslint / vitest 8 用例 / 12 页桌面截图（settings、snapshots、audit、maps、users、stocks 等逐页确认）。
>
> 以下为审查时的原始记录。

审查时间：2026-12-16 · 范围：src/views 全部 35 个视图 + 布局组件 · 方法：类体系量化 + 代表视图桌面截图比对

## Summary

统一原语**已经存在**且大部分被采用（PageHeader 32/35 视图、`.page` 骨架 34/35、标题类 11/35 收敛到 `page-title`），但视图层残留**多套并行演进的家族类体系**（mm-/dm-/pm- 前缀时代遗产），迁移不彻底。[global.scss:232-264](../../src/assets/styles/global.scss) 用 `!important` 强制归一 6 种标题类、[884-917](../../src/assets/styles/global.scss) 强制归一 6 种工具栏——这种"枚举所有变体打补丁"本身就是分裂的证据。控件级漂移（刷新三形态、新建按钮双色、搜索框两套宽度）是用户直接感知到"位置不统一、风格不一样"的来源。

## Findings

### [major] 操作区容器四套并行体系
- Evidence: `page-actions`(8 文件) / `head-actions`(3) / `page-head-actions`(1) / `mm-actions`(3)；[global.scss:275-284](../../src/assets/styles/global.scss) 必须同时枚举 8 个容器类才能统一按钮间距。
- Observed: 同为「标题行右侧动作区」，不同视图用不同容器类。
- Recommended fix: 收敛到 `page-actions` 一个类；PageHeader 的 `#actions` 插槽内部固定用 `page-actions`，逐步替换。

### [major] 「刷新」按钮三种形态
- Evidence: `:icon="Refresh"`+文本（LogsView:234、FieldLogsView:196、PluginsView:125、SchoolManageView:119 等 8+ 处）；仅 `:loading` 无图标（CompanyManagementView:11、MapsManager:8）；无图标无 loading（DashboardView:5、UserManagementView 为 :icon 无 loading）。
- Observed: 同一语义动作的图标、加载态、位置（标题行 vs 筛选行）三个维度均不一致。
- Recommended fix: 统一规范：列表刷新 = `:icon="Refresh" :loading="loading"`，位置固定在 PageHeader actions（或筛选行末尾，二选一全局拍板）。

### [major] 新建按钮双色
- Evidence: [UserManagementView.vue:300](../../src/views/UserManagementView.vue) `type="success"`（绿）vs [SchoolManageView.vue:120](../../src/views/SchoolManageView.vue) `type="primary"`（品牌渐变）。
- Observed: 「新建账号」绿色、「新建学校」品牌色；CompetitionsView 创建比赛为渐变 primary。
- Recommended fix: 全站创建类主按钮统一 `type="primary"`（品牌渐变）；success 色保留给状态语义。

### [major] 内容容器两套体系
- Evidence: `el-card` 21 个视图 vs `.panel` 11 个视图；global.scss 同时维护两套外观覆盖（.el-card 59-79 与 .panel 345-350 值几乎相同）；卡片类名增殖：table-card/block-card/chart-card/section-card/log-card/school-card/plugin-card/audit-panel 全是一次性包装。
- Recommended fix: 收敛到 el-card（组件能力更全），`.panel` 保留给纯展示区块；或反之，二选一。一次性包装类名归并为共享 variant。

### [debt] 搜索框两套宽度 + 三个重名类
- Evidence: [CompanyManagementView.vue:613](../../src/views/CompanyManagementView.vue) `.search-input` 220px / [ContractsView.vue:787](../../src/views/ContractsView.vue) `.filter-search` 220px / [StockMarketView.vue:763](../../src/views/StockMarketView.vue) `.stock-search` 220px——同值三重名；global.scss `.filter-bar .el-input` 却是 200px。
- Recommended fix: 定义全局 `.search-input`（220px）于 global.scss，三处重名类删除；filter-bar 内普通输入统一 200px、搜索框统一 220px，写进 DESIGN.md。

### [debt] 筛选控件内联魔法宽度
- Evidence: FieldLogsView.vue:251/261/280（150/130/190px 内联 style）、LogsView.vue:189/208（110/120px）。
- Recommended fix: 并入 filter-bar 宽度约定（select 150px、短输入 120px 等，形成 2-3 档刻度），去内联。

### [minor] 标题类残留与强制归一补丁
- Evidence: MapsManager 仍用 `mm-title`（唯一残留）；global.scss 232-264 用 6 个类的 `!important` 并集统一标题样式。
- Recommended fix: MapsManager 标题改 `page-title`，随后删除 !important 并集里已死的前缀类。

## 确认合格的方面
- PageHeader 组件采用率 32/35（例外均为公开页/工具页，合理）。
- `.page` 骨架 34/35；标题 11 个视图已收敛 `page-title`（视觉统一已由 global.scss 强制达成）。
- 主题令牌（颜色/圆角/阴影/动效）全站一致——风格漂移在「控件形态与位置」，不在令牌。

## Suggested Refactors（分阶段）

| 阶段 | 内容 | 风险 | 规模 |
|---|---|---|---|
| P1 机械统一 | 刷新/新建按钮形态、删除 3 个重名搜索类、MapsManager 标题类、内联宽度入约定 | 低（不动结构） | ~12 文件 |
| P2 容器收敛 | 操作区四体系→page-actions；el-card vs .panel 二选一铺开 | 中（动模板结构） | ~20 文件 |
| P3 固化契约 | design-system-capture 生成 DESIGN.md：toolbar/actions/filter/按钮语义矩阵 | 无 | 1 文档 |

## Verification Checklist
- [ ] P1 后全站截图比对刷新/新建按钮形态一致
- [ ] P2 后 grep 顶部操作区类只剩 page-actions；容器二选一计数归零
- [ ] DESIGN.md 落盘按钮语义矩阵（primary=主操作/渐变、success 仅状态、danger 仅破坏性）
