# 插件运行 API 与 SDK 使用

<cite>
**本文档引用的文件**
- [__init__.py](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py)
- [_runtime/api.py](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py)
- [regions.py](file://tools/plugin-sdk/bcm_plugin_sdk/regions.py)
- [schema.py](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py)
- [validate.py](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py)
- [runner.py](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py)
- [__main__.py](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py)
- [input-schema.schema.json](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json)
- [manifest.schema.json](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json)
- [contract_template.py](file://tools/plugin-sdk/templates/contract_template.py)
- [industry_template.py](file://tools/plugin-sdk/templates/industry_template.py)
- [manifest.example.yaml](file://tools/plugin-sdk/templates/manifest.example.yaml)
- [contract_purchase.py](file://tools/plugin-sdk/examples/contract_purchase.py)
- [useCompetitions.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useCompetitions.ts)
- [useFiscalYears.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useFiscalYears.ts)
- [AppSidebar.vue](file://BusinessCompetitionManagerWebFrontend/src/components/layout/AppSidebar.vue)
- [TopBar.vue](file://BusinessCompetitionManagerWebFrontend/src/components/layout/TopBar.vue)
- [AppLayout.vue](file://BusinessCompetitionManagerWebFrontend/src/components/layout/AppLayout.vue)
- [auth.ts](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录](#附录)

## 引言

`bcm-plugin-sdk` 是「比赛包插件 SDK」，它同时承担两个职责：

- **对插件作者**：提供 `Effect`、`ContractContext`、`IndustryContext` 等运行时上下文类型（通过 `TYPE_CHECKING` 导入，运行时由引擎注入同对象），以及 `INPUT_SCHEMA` / `PARTY_ROLES` / `FIELDS` 的构造函数，让写 `check(ctx)` / `apply(ctx)` 更省心。
- **对开发者**：提供静态校验器（`validate`）、本地试跑 Runner（`runner`）和 CLI 入口（`__main__.py`），用于在**不启动 Django、不连数据库**的情况下验算 `check` 与模拟落账后的字段变化。

SDK 明确划分了「插件运行时 API」（仅导出 ctx 类型、Effect、构造函数）与「开发工具模块」（`validate`、`runner`、`python -m bcm_plugin_sdk`），并在导入时把 `_runtime` / `regions` / `schema` / `validate` 子模块从包属性上移除，避免内部实现泄露到插件运行时环境。

**插件生态章节补充：前端能力与权限状态来源变更**

随着前端引入共享竞争列表缓存、财年订阅以及“进入比赛 5 秒内跳过重复身份刷新”的规则，插件侧关注的前端行为也发生了变化，开发者需要留意以下影响面：

| 变更前 | 变更后 | 插件视角影响 |
| --- | --- | --- |
| 侧栏每个角色拉取自己的权限 | 侧栏统一由 `AppSidebar` 通过 `getCompetitionPermissions` 拉取并按参与方 role 渲染 | 菜单显示不再依赖逐条请求，权限数据变更需通过广播或强制刷新驱动 |
| 顶栏下拉切换比赛立即重新请求 | 顶栏复用 `useCompetitions` 共享缓存（TTL 30s），仅在超管或 force 时才拉 | 切换比赛的间隔极短时不会重复网络请求，但旧结果仍可在 30s 内可见 |
| 登录成功即全量拉权限 | `refreshMeIfStale(maxAgeMs=5000)` 进入比赛页才会按需刷新，5s 内直接跳过 | 冷启动后快速切入合同、审计等页面的首次菜单可能仍为上一次身份，后续再刷一次 |

这些行为属于**运行时 API 的观察面**，因此本章末尾保留引用，说明 SDK 提供的权限语义（公司/参与方角色）仍是后端唯一权威，前端只负责展示：

- `AuthStore` 中的 `isSuperuser`、`memberships`、`currentIdentityLabel`、`booting`；
- `invalidateCompetitions()` 登出/换账号时清空 `competitions` 共享缓存（TTL 失效），使下次 `load({force})` 必重拉；
- `invalidateFiscalYears(cid)` 作废某比赛的财年缓存与在飞请求，保证业务页看到新财年；
- `AppLayout` 在 `route.params.cid` 变化时调用 `auth.refreshMeIfStale()`，配合 `AppSidebar` 的 `can(...)` 判定重新渲染受限菜单项。

**图表来源**
- [useCompetitions.ts:1-58](file://BusinessCompetitionManagerWebFrontend/src/composables/useCompetitions.ts#L1-L58)
- [useFiscalYears.ts:1-86](file://BusinessCompetitionManagerWebFrontend/src/composables/useFiscalYears.ts#L1-L86)
- [TopBar.vue:120-175](file://BusinessCompetitionManagerWebFrontend/src/components/layout/TopBar.vue#L120-L175)
- [AppLayout.vue:92-135](file://BusinessCompetitionManagerWebFrontend/src/components/layout/AppLayout.vue#L92-L135)
- [auth.ts:1-174](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L174)

## 项目结构

SDK 的核心组织方式如下：

```mermaid
graph TB
    subgraph "bcm_plugin_sdk 包"
        Root["__init__.py<br/>公开导出与 __version__"]
        RuntimeAPI["_runtime/api.py<br/>Effect / ContractContext / IndustryContext"]
        Schema["schema.py<br/>InputSchema / PartyRoles / FIELDS 构造器"]
        Regions["regions.py<br/>RegionFieldSpec / region_field"]
        Validate["validate.py<br/>AST 静态校验 + check 命令"]
        Runner["runner.py<br/>本地试跑 runner + run 命令"]
        Main["__main__.py<br/>CLI 分发：check / run"]
        Schemas["schemas/<br/>input-schema.schema.json<br/>manifest.schema.json"]
    end

    subgraph "模板与示例"
        TemplateContract["templates/contract_template.py"]
        TemplateIndustry["templates/industry_template.py"]
        ManifestEx["templates/manifest.example.yaml"]
        ExamplePurchase["examples/contract_purchase.py"]
    end

    Root --> RuntimeAPI
    Root --> Schema
    Root --> Regions
    Root --> Validate
    Root --> Runner
    Root --> Schemas

    Runner --> RuntimeAPI
    Runner --> Validate
    Main --> Runner
    Main --> Validate

    TemplateContract -. 供开发者复制 .-> ExamplePurchase
```

**图表来源**
- [__init__.py:1-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L1-L97)
- [__main__.py:1-19](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L1-L19)

**本节来源**
- [__init__.py:1-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L1-L97)
- [__main__.py:1-19](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L1-L19)

## 核心组件

### Effect —— 落账效果

`Effect` 是一个 frozen dataclass，代表一次「对公司字段或区域字段的落账效果」。核心语义：

| 属性 | 含义 |
| --- | --- |
| `company` | 参与方角色（如 `'buyer'`）或公司名；匹配不到时执行阶段报「效果指向未知公司/角色」 |
| `field` | 公司字段键（产业插件 FIELDS 中的 key），或区域字段键 |
| `op` | `ADD` / `SUB` / `SET`，既可用常量也可直接写字符串 |
| `value` | 数值（ADD/SUB）或任意字段值（SET）；字典 ADD 同名键数值相加，SUB 逐键减；列表 ADD 并集去除重复后追加，SUB 移除给定值 |
| `region` | 非空时表示**区域字段**效果；`company` 是发起方公司，`field` 是区域字段键，`region` 是区域名或 ID |

工厂方法等价于直接传 `op`：

- `Effect.add(company, field, value, region='')`
- `Effect.sub(company, field, value, region='')`
- `Effect.set(company, field, value, region='')`

校验逻辑：`__post_init__` 会调用 `ops.is_valid(self.op)`，非法操作抛出 `ValueError`，从而在插件编写期就拦截错误。

#### 回滚快照与一致性保证

`Effect` 本身只描述「应该发生的变化」，回滚语义由上游落账管线完成：

- 应用前记录 `before_map`（按 `@{company}.{field}` 或区域维度）；
- 逐个 Effect 应用 `ops.apply(before, op, value)` 得到 `after_map`；
- 生成 changes 时对比 before/after，同一 key 多次 effect 叠加写入；
- 回滚时按变更顺序反向还原 before 值，保证失败可撤销而不遗留中间态。

因此插件侧只需保证 `apply(ctx)` 返回幂等可重现的效果序列；不要直接修改任意全局变量或副作用之外的数据结构。

### ContractContext —— 合同插件上下文

`ContractContext` 是合同插件唯一的数据访问点，只提供只读数据与 Effect 构造。关键方法与语义：

| 方法/属性 | 说明 |
| --- | --- |
| `party(role)` | 角色 → 公司名；未分配返回 `None`；`role` 必须是 `PARTY_ROLES` 里的 role |
| `parties()` | `{role: 公司名}` 的只读副本 |
| `fiscal_year()` | 当前财年序号；补录合同返回目标财年 |
| `is_backfill()` | 是否为补录合同 |
| `contract()` | 合同基础信息只读副本（含 `id/name/contract_type/plugin_version/number/round/status/is_backfill/fiscal_year`） |
| `company_field(role, field, default=0, *, fiscal_year=None)` | 公司字段读取；精确财年 → 最新财年 → 无财年 → default |
| `company_fields(role, fiscal_year=None)` | 某公司全部字段当前/指定财年值 |
| `company_field_history(role, field)` | `[{'fiscalYear': ...}, ...]` 历史序列 |
| `company_industry(role)` | 公司所属产业 key |
| `company_region(role, default='')` / `company_regions(role)` | 主区域 / 所属区域列表 |
| `companies()` / `company(...)` | 全公司基础信息 / 单个公司 |
| `regions()` / `region_fields(region)` / `region_field(...)` / `region_demand(...)` | 区域维度读写 |
| `input(key)` / `input_list(key)` / `input_number` / `input_text` / `input_bool` | 输入项取数 |
| `basedata(table, code)` | 基础数据条目（表+编码） |
| `items(table)` / `item(table, name)` / `item_names(table)` | 动态数据明细表 |
| `links(table, name, relation_key, direction)` / `related(...)` | 动态记录关系 |
| `price(...)` / `prices(...)` / `price_names()` | 原料参考价 |
| `node_region(node)` / `node_city(node)` / `node_regions()` / `node_cities()` | 地图节点 |

#### 公司字段按财年的回溯语义（重点）

这是本 SDK 最容易出错的地方，分两种调用形式：

**无 `fiscal_year`（合同执行口径）**：`_pick_current` 的实现逻辑是先查 `self._fiscal_year` 是否精确命中 entries；没有则取所有数值型财年中的最大值（最新财年）；若也没有，则回退到 `None` 财年实体字段；仍不存在则返回 `default`。

**有 `fiscal_year`（历史快照口径）**：`_pick_year` 先做整数转换失败即返回 default；精确财年命中则返回；否则在所有 `<= fiscal_year` 的数值年份中取最大者（不晚于该财年的最新财年）；再回退到 `None`；最后返回 default。

两者共同保证：**不会读到未来财年的值**。这个语义保证了历史补录、回滚快照一致性以及财务审计的可重现性。

### IndustryContext —— 产业插件上下文

`IndustryContext` 非常精简，只提供 `field(key, default)`，返回本产业字段的当前值（来自插件 `FIELDS` 定义的表）。其能力边界明确为**只读**，不暴露任何 Django ORM、数据库连接或文件系统访问；所有外部数据只能通过 SDK 提供的上下文方法获取。

## 架构总览

```mermaid
sequenceDiagram
    participant Dev as "开发者终端"
    participant CLI as "__main__.py"
    participant Run as "runner.py"
    participant Val as "validate.py"
    participant Mod as "被加载插件模块"
    participant Ctx as "ContractContext"

    Dev->>CLI: python -m bcm_plugin_sdk check <file>
    CLI->>Val: main(args)
    Val->>Val: ast.parse + AST 白名单扫描
    Val-->>Dev: ✓ / ✗ 问题列表

    Dev->>CLI: python -m bcm_plugin_sdk run <plugin> [--case]
    CLI->>Run: main(args)
    Run->>Run: load_plugin_local()
    Run->>Val: validate_file(path)
    Val-->>Run: 校验结果
    Run->>Mod: import_module + exec_module
    Run->>Mod: check(ctx)
    Mod->>Ctx: 读取 party / company_field / input
    Ctx-->>Mod: 返回值
    Mod-->>Run: 问题列表
    Run->>Mod: apply(ctx)
    Mod->>Ctx: 同上
    Ctx-->>Mod: 返回值
    Mod-->>Run: list[Effect]
    Run->>Run: ops.apply(before, op, value)
    Run-->>Dev: 格式化输出 / JSON
```

**图表来源**
- [__main__.py:1-19](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L1-L19)
- [runner.py:921-974](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L921-L974)
- [validate.py:400-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L400-L425)

## 详细组件分析

### Effect 数据结构与时序

```mermaid
flowchart TD
    Start(["创建 Effect"]) --> CheckOp{"op 合法?"}
    CheckOp -->|"否"| Err["抛出 ValueError: 非法效果操作"]
    CheckOp -->|"是"| ApplyOps["传入 ops.apply(before, op, value)"]
    ApplyOps --> OpType{"op 类型"}
    OpType -->|"ADD"| Add["数值相加 / 字典同名键相加 / 列表并集去重追加"]
    OpType -->|"SUB"| Sub["数值相减 / 字典逐项减 / 列表移除值"]
    OpType -->|"SET"| Set["覆盖原值"]
    Add --> Save["写入 before_map[field] = after"]
    Sub --> Save
    Set --> Save
    Save --> End(["生成 changes 记录"])
```

**图表来源**
- [_runtime/api.py:11-60](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L11-L60)
- [runner.py:521-700](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L521-L700)

#### 区域字段 effect 写法

当 `region` 非空时，effect 作用于区域字段：`target = '@{region}'`，初始值取自 `region_state` 中该区域的字段值（默认为 `0`）。区域字段没有财年维度，因此落账预览以 `区域{region}.{field}: before → after` 的形式展示。

### ContractContext 的回溯语义流程

```mermaid
flowchart TD
    Entry(["company_field(role, field, default, fiscal_year)"]) --> Strip{"field 为空?"}
    Strip -->|"是"| ReturnDefault["返回 default"]
    Strip -->|"否"| PartyRole["解析参与方 role"]
    PartyRole --> FYCheck{"fiscal_year 是否给出?"}
    FYCheck -->|"否"| PartyHit{"参与方已分配?"}
    PartyHit -->|"是"| Direct["直接从 _fields 取当前值"]
    PartyHit -->|"否"| Provider["provider_company 查询"]
    Provider --> PickCurrent["_pick_current(entries, default)"]
    PickCurrent --> PCExact{"精确财年?"}
    PCExact -->|"是"| PCRet["返回该财年值"]
    PCExact -->|"否"| PCLatest["取数值型财年最大值"]
    PCLatest --> PCNone{"有无 None 财年?"}
    PCNone -->|"是"| PCNRet["返回 None 财年值"]
    PCNone -->|"否"| PCDefault["返回 default"]
    FYCheck -->|"是"| PickYear["_pick_year(entries, fiscal_year, default)"]
    PickYear --> PYTarget["整型目标财年"]
    PYTarget --> PYExact{"精确命中?"}
    PYExact -->|"是"| PYRet["返回该财年值"]
    PYExact -->|"否"| PYLate["取 <= fiscal_year 的最大财年"]
    PYLate --> PYNone{"有无 None 财年?"}
    PYNone -->|"是"| PYNRet["返回 None 财年值"]
    PYNone -->|"否"| PYDefault["返回 default"]
```

**图表来源**
- [_runtime/api.py:150-260](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L150-L260)
- [_runtime/api.py:460-500](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L460-L500)

### 合同插件 vs 产业插件差异

| 维度 | 合同插件 | 产业插件 |
| --- | --- | --- |
| 标识常量 | `CONTRACT_KEY` / `CONTRACT_NAME` | `INDUSTRY_KEY` / `INDUSTRY_NAME` |
| 参与方 | 必须定义 `PARTY_ROLES` | 无需定义 |
| 输入定义 | `INPUT_SCHEMA`（list） | 无需定义 |
| 字段定义 | 无 | `FIELDS`（list of IndustryFieldSpec） |
| `table` 取值 | 不适用 | `'entity'`（实体信息表）或 `'finance'`（财务报表） |
| 公式 | 不适用 | NUMBER 字段可声明 `formula` |
| 计算接口 | `check(ctx)` 与 `apply(ctx)` | 仅有 `FIELDS`（`initial_values` 由引擎按 `formula` 实时重算） |
| 静态校验入口 | 必须包含 `check` / `apply` | 无需这两个函数 |

`IndustryFieldSpec` 的关键字段：`key`、`name`、`type`（`NUMBER` / `TEXT` / `BOOL` / `REF` / `DATE` / `DICT` / `LIST`）、`table`、`default`、`formula`、`group`，以及财年定时器相关字段 `timerEnabled` / `timerTrigger` / `timerOp` / `timerValue` / `timerValueField`。其中只有 `NUMBER` 字段可以写 `formula`。

### SDK 开发辅助总览

| 类别 | 成员 | 用途 |
| --- | --- | --- |
| 类型构造 | `number_field` / `text_field` / `bool_field` / `ref_field` / `list_field` | 生成 `INPUT_SCHEMA` 条目 |
| 参与方 | `party_role` | 生成 `PARTY_ROLES` 项 |
| 产业字段 | `industry_field` / `industry_number_field` / `industry_text_field` / `industry_bool_field` / `industry_dict_field` / `industry_list_field` | 生成 `FIELDS` 项 |
| 区域字段 | `region_field` / `region_fields_document` | 生成 `region-fields.json` |
| 校验 | `validate_source` / `validate_file` | 静态语法 + 白名单 + 结构校验 |
| 类型提示 | `TYPE_CHECKING` 导入方式 | 编辑器补全，运行时不导入 |

注意 `ref_field` / `list_field` 的第二个参数是 `table`（类型名键），`list_field` 还需 `item_label` 作为清单条目的中文标签。

#### 财年定时器配置校验

`validate.py` 中的 `_timer_field_problem` 实现了完整校验：不能与 `formula` 同时存在；`timerTrigger` 必须是 `FY_START` / `FY_END`；`timerOp` 必须是 `SET` / `ADD` / `SUB`；引用字段必须类型一致且不能引用自身；定时值类型必须与字段类型匹配（NUMBER 必须是有限数字，BOOL 必须布尔，TEXT/REF/DATE 必须文本，DICT 必须字典，LIST 必须列表）。

### 模板与 schema 文件的用途

| 文件 | 用途 |
| --- | --- |
| `templates/contract_template.py` | 合同插件模板，含类型提示与 `check` / `apply` 骨架；复制到 `media/plugins/<key>/<version>/contract_<key>.py` |
| `templates/industry_template.py` | 产业插件模板，含 `FIELDS` 骨架与 `formula` 注释 |
| `templates/manifest.example.yaml` | 包清单示例，声明 `packageVersion`、`plugins`（含 `file/kind/key/version/sha256`） |
| `schemas/input-schema.schema.json` | 描述 `INPUT_SCHEMA` 的 JSON Schema，约束 `type` 模式 `^(NUMBER\|TEXT\|BOOLEAN\|BOOL\|(REF\|LIST):[a-z][a-z0-9_]*)$` |
| `schemas/manifest.schema.json` | 描述 `manifest.yaml` 的 JSON Schema，约束 `kind` 枚举为 CONTRACT / INDUSTRY、`sha256` 为 64 位 hex |

**本节来源**
- [validate.py:201-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L201-L425)
- [schema.py:1-220](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py#L1-L220)
- [regions.py:1-74](file://tools/plugin-sdk/bcm_plugin_sdk/regions.py#L1-L74)
- [contract_template.py:1-71](file://tools/plugin-sdk/templates/contract_template.py#L1-L71)
- [industry_template.py:1-33](file://tools/plugin-sdk/templates/industry_template.py#L1-L33)
- [manifest.example.yaml:1-17](file://tools/plugin-sdk/templates/manifest.example.yaml#L1-L17)
- [input-schema.schema.json:1-41](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json#L1-L41)
- [manifest.schema.json:1-52](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json#L1-L52)

### 最小合同插件示例

以下是一个最小可用的合同插件结构（参考 `examples/contract_purchase.py` 与模板）：

- 用 `TYPE_CHECKING` 导入 `ContractContext`、`Effect`、`InputSchema`、`PartyRoles`；
- 定义 `CONTRACT_KEY`（必需）、`CONTRACT_NAME`、`PARTY_ROLES`（非空列表，每项含 `role` 与 `label`）、`INPUT_SCHEMA`；
- 实现 `check(ctx) -> list[str]`，空列表表示通过；
- 实现 `apply(ctx) -> list[Effect]`，返回 Effect 列表，不要直接改数据。

前端渲染约定（基于 `InputSchema` 结构与 schema）：

- 每项必填 `key` / `label` / `type`；
- `type` 为 `NUMBER` / `TEXT` / `BOOLEAN` / `REF:<表>` / `LIST:<表>`，前者决定界面控件；
- `optional=True` 表示可选（REF/LIST 显示为选填）；
- `minItems` 控制清单最少行数，`itemLabel` 为清单条目中文名；
- `min` / `max` 用于数值范围校验。

**本节来源**
- [contract_purchase.py:1-63](file://tools/plugin-sdk/examples/contract_purchase.py#L1-L63)
- [contract_template.py:1-71](file://tools/plugin-sdk/templates/contract_template.py#L1-L71)
- [input-schema.schema.json:1-41](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json#L1-L41)

## 依赖关系分析

```mermaid
graph LR
    A["__main__.py"] --> B["runner.py"]
    A --> C["validate.py"]
    D["runner.py"] --> E["_runtime/api.py"]
    D --> C
    D --> F["schema.py"]
    G["__init__.py"] --> E
    G --> H["regions.py"]
    G --> F
    I["schema.py"] --> J["typing"]
    K["validate.py"] --> L["_runtime/ops<br/>(导入 OPS)"]
    M["runner.py"] --> N["_runtime/ops<br/>(ops.apply)"]
```

**图表来源**
- [__main__.py:1-19](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L1-L19)
- [__init__.py:1-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L1-L97)
- [runner.py:1-30](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L1-L30)

耦合特点：

- `__init__.py` 在导入子模块后主动 `globals().pop` 掉 `_runtime` / `regions` / `schema` / `validate`，使插件只能拿到包级公开符号，无法通过 `bcm_plugin_sdk._runtime` 等路径访问内部实现。
- `validate.py` 与 `BusinessCompetitionManagerWeb/plugins_runtime/ast_guard.py` 保持白名单/黑名单集合一致，确保编辑器校验与运行时导入行为一致。
- `runner.py` 通过 `from ._runtime import ops` 复用落账算子，使本地模拟与平台服务端落账逻辑对齐。

**本节来源**
- [__init__.py:88-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L88-L97)
- [validate.py:1-100](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L1-L100)

## 性能考量

- `ContractContext` 的公司/区域数据采用懒加载缓存（`_company_cache` / `_region_cache`），首次访问才调用 provider，异常时返回空列表，不会拖垮合同检查。
- 基础数据明细（`ctx.items` / `ctx.item`）按表名缓存；链接关系（`ctx.links`）按 `(table, name, relation_key, direction)` 组合键缓存。
- 所有 provider 调用都包裹了 `try/except`，失败降级为默认值而非中断整体校验流程，保证 `check` 的鲁棒性。

**本节还涵盖前端侧的共享缓存设计，这对理解插件页面初始化时的性能表现很重要：**

- `useCompetitions` 使用模块级 `ref<Competition[]>`，并以 `CACHE_TTL_MS = 30000` 控制短期命中；并发调用通过 `inflight` Promise 合并，返回结果时用 `seq` 编号丢弃过期响应；`load({force: true})` 会作废在飞请求并递增 `seq`，防止旧响应污染最新列表。
- `useFiscalYears` 使用 `yearsByCid`、`loadedCids`、`inflight`、`seqByCid` 四个 Map，按比赛 id 隔离；`load({force})` 删除对应 `loadedCids` 与 `inflight` 条目并重号；`invalidateFiscalYears(cid)` 对外提供显式失效入口，适合广播写操作后刷新。
- `AppLayout` 在路由切换到某个比赛时调用 `auth.refreshMeIfStale()`，`refreshMeIfStale(maxAgeMs = 5000)` 若最近 5 秒内已拉过 `/me` 就直接跳过，避免与冷启动首屏的 `fetchMe()` 重复请求；`lastMeAt` 与 `mePromise` 双重保护保证并发只发一个请求。
- `TopBar` 通过 `useCompetitions()` 取得 `sharedCompetitions`，只在 `isSuperuser` 变化或 `sharedCompetitions` 变化时重新映射为 superAdmin 选项，复用同一份缓存；非超管用户不会触发额外请求。
- `AppSidebar` 的权限判断走 `can('view.contracts')` 等单点判定，结合 `AppLayout` 进入比赛页的身份刷新，保证菜单项在角色变化后重新渲染；`auth.booting` 期间侧栏元区先显示骨架，避免“未选择比赛”文案闪烁。

## 故障排查指南

### `python -m bcm_plugin_sdk check` 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 禁止 import `<模块>` | 不在 `ALLOWED_MODULES` 白名单 | 仅使用允许的标准库与 `bcm_plugin_sdk` |
| 禁止 from `typing` import ... | 未在 `ALLOWED_TYPING_IMPORTS` 列表 | 改用允许的 typing 名称 |
| 禁止从 `bcm_plugin_sdk` 导入开发接口 | 导入了 `validate` / `runner` 等开发接口 | 改为 `TYPE_CHECKING` 分支内导入或直接不导入 |
| 合同插件缺少常量 `CONTRACT_KEY` | 未定义或值为空 | 补充 `CONTRACT_KEY` 并设为合法标识符 |
| PARTY_ROLES 重复 | 两个角色使用了相同 `role` | 合并或改名 |
| `inputs` 必须是对象 | `case.inputs` 不是 dict | 修改用例格式 |
| 效果 #n 非法算子 | `op` 不是 `ADD`/`SUB`/`SET` | 使用常量或正确字符串 |

### `python -m bcm_plugin_sdk run` 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `LocalRunError: 插件静态校验未通过` | `validate_file` 发现问题 | 先运行 `check` 修复 |
| `check() 返回了字符串` | 约定应返回列表 | 返回 `list[str]` |
| `apply() 应返回 list[Effect]` | 返回了非列表类型 | 返回 Effect 列表或空列表 |
| 效果指向未知公司/角色 | `effect.company` 不在 `parties` / `name_to_role` / `company_state` | 使用已定义的 role 或实际公司名 |
| 效果 #n：X 是数值字段，写入值不是数字 | 数值字段收到非数字 | 确保值为可转浮点类型 |
| 效果 #n：X 是 DICT 字段，ADD 的值必须是对象 | DICT/LIST 的增减值必须同类型容器 | 传入 dict/list |
| 提交前校验：未通过 | 必选参与方缺失或 REF/LIST 数据缺失 | 补齐 `case.parties` 与 `case.inputs` |

CLI 行为要点：

- `--json` 输出结构化结果，包含 `pluginKey` / `pluginName` / `cases`；
- `--strict` 在 `check` 未通过或存在警告时返回非 0 退出码；
- `errors` 始终返回非 0。

### 前端侧缓存与刷新相关问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 切换比赛后下拉列表不更新 | 共享缓存 TTL 30s 内命中 | 在写操作后调用 `invalidateCompetitions()` 或 `load({force:true})` |
| 财年徽章显示旧值 | 财年列表仍在 `loadedCids` 中 | 调用 `invalidateFiscalYears(cid)` 后再 `useFiscalYears` 的 `load({force:true})` |
| 刚登录切进合同页菜单权限不对 | 5s 内跳过身份刷新 | 等待 5 秒后再次进入，或调用 `refreshMeIfStale(0)` 强制刷新 |
| 超级管理员视图下比赛列表不出现 | 顶栏只在 `isSuperuser === true` 时读取 sharedCompetitions | 确认登录状态已完成且 `fetchMe` 成功 |

**本节来源**
- [validate.py:400-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L400-L425)
- [runner.py:521-974](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L521-L974)
- [useCompetitions.ts:1-58](file://BusinessCompetitionManagerWebFrontend/src/composables/useCompetitions.ts#L1-L58)
- [useFiscalYears.ts:1-86](file://BusinessCompetitionManagerWebFrontend/src/composables/useFiscalYears.ts#L1-L86)
- [TopBar.vue:120-175](file://BusinessCompetitionManagerWebFrontend/src/components/layout/TopBar.vue#L120-L175)
- [AppLayout.vue:92-135](file://BusinessCompetitionManagerWebFrontend/src/components/layout/AppLayout.vue#L92-L135)
- [auth.ts:1-174](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L174)

## 结论

本 SDK 通过「运行时 API（ctx / Effect / Context）+ 开发工具（validate / runner / CLI）」的双层设计，既保证了插件代码的安全沙箱与类型提示体验，又提供了完整的离线验证链路。理解以下三点即可写出正确的插件：

1. **Effect 的语义**：`ADD` / `SUB` / `SET` 三者区别，及 `region` 触发区域字段效果；
2. **Company 字段回溯语义**：无财年参数走「精确→最新→无财年→default」，有财年参数走「精确→不晚于财年最新→无财年→default」，绝不读未来财年；
3. **契约边界**：合同插件给 `check` / `apply` + `INPUT_SCHEMA` / `PARTY_ROLES`；产业插件给 `FIELDS`（`entity` / `finance`）与 `NUMBER` 公式。

此外，插件生态所面对的前端不再是「每次切菜单、每次换比赛就全量拉权限」的模式，而是由 `AppSidebar` 统一判权、`TopBar` 复用比赛列表缓存、`AppLayout` 进入比赛时做一次最多 5 秒的增量身份刷新共同支撑。插件作者仍需以 SDK 返回的公司/角色/字段值为权威数据，把这些前端刷新语义纳入验收脚本和端到端测试的预期中。

## 附录

### 验收命令与输出示例

验收命令（在项目根目录或安装 `bcm_plugin_sdk` 后）：

```bash
python -m bcm_plugin_sdk check plugins/xxx.py
```

预期输出样例（简洁版）：

```
✓ plugins/purchase_demo.py
```

如果存在问题：

```
✗ plugins/purchase_demo.py
    - 合同插件缺少常量 CONTRACT_NAME
    - INPUT_SCHEMA[0].type 非法：'Integer'
```

带 `--all` 扫描目录：

```bash
python -m bcm_plugin_sdk check --all tools/plugin-sdk/examples
```

本地试跑：

```bash
python -m bcm_plugin_sdk run examples/contract_purchase.py
```

预期文本输出（节选示意）：

```
插件文件：examples/contract_purchase.py
合同类型：示例采购合同，key=purchase_demo
用例文件：未提供，使用自动生成的占位输入
用例数量：1
试跑方式：执行插件代码 check/apply 并模拟落账，不写入数据库

=== 用例：自动生成输入，未提供 --case ===
参与方模拟：
  buyer = buyer
  字段初值：
    cash = 0
  字段终值：
    cash = -100

check：通过，共 0 个问题
apply：共 2 个效果
  1. 公司/角色 buyer，字段 cash，操作 SUB，值 100.0
  2. 公司/角色 seller，字段 cash，操作 ADD，值 100.0
落账预览：共 2 处字段变化
  1. buyer.cash：0 → -100.0
  2. seller.cash：0 → 100.0
警告：共 0 条
错误：共 0 条
```

JSON 模式（`--json`）会把上述内容转为 `cases[]` 数组，便于 CI 集成与断言。

**本节来源**
- [runner.py:921-974](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L921-L974)
- [validate.py:400-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L400-L425)