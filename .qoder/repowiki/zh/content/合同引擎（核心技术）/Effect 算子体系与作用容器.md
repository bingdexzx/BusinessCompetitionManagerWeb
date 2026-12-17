# Effect 算子体系与作用容器

<cite>
**本文档引用的文件**
- [values.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py)
- [effects.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py)
- [base.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py)
- [region_effects.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py)
- [engine.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py)
- [api.py](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py)
- [loader.py](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py)
- [contract_purchase.py](file://tools/plugin-sdk/examples/contract_purchase.py)
- [contract_inventory_check.py](file://tools/plugin-sdk/examples/contract_inventory_check.py)
- [case_inventory_check.json](file://tools/plugin-sdk/examples/case_inventory_check.json)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [关键组件分析](#关键组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与审计特征](#性能与审计特征)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：插件使用参考](#附录：插件使用参考)

## 引言

Effect 算子体系是合同系统的“落账承诺”机制。插件只负责声明「谁在哪个字段上做什么变动」，真正的读值、计算、写库、审计和回滚都由引擎统一完成。这样设计的目标是：

- **作用与写入分离**：插件不能直接访问业务数据表；所有变更都必须以 `Effect` 对象表达。
- **算子语义集中管理**：`SET / ADD / SUB` 的行为由受控运行时实现，插件无需理解数据库版本号和快照细节。
- **数值安全**：对 `NUMBER` 字段的无效输入不会静默写成 `0`，而是抛出明确错误。
- **可审计、可回滚**：每条效果都保留 `before`、`after`、`op`、`value_raw`，支持按轮次逆向重放。

本文档聚焦 Effect 的算子语义、类型校验、区域级 effect 扩展、check/apply 两段式约定，以及插件侧的正确用法与常见错误排查路径。

## 项目结构

Effect 相关代码集中在三个相互协作的领域模块中：

- **插件运行时**：定义 `Effect` 数据结构、`ContractContext` 上下文 API，以及加载器的 AST 守卫和 API 注入。
- **落账与回滚实现**：`effects.py` 持有 `apply_effects` 与 `rollback_round`，把 effect 列表落为字段值、审计记录与字段日志；`base.py` 提供 `_upsert_field_value_row`、`recompute_contract_companies`、`_notify_companies_changed` 等共享基元。
- **区域效果扩展与公共取值**：`region_effects.py` 处理带 `region` 的区域字段 effect；`values.py` 提供 `resolve_effect_company`、`ensure_numeric_effect`、`effect_after` 两个分支共用的纯逻辑。

```mermaid
graph TB
    subgraph "插件运行时"
        Api["plugins_runtime.api<br/>Effect、ContractContext"]
        Loader["plugins_runtime.loader<br/>加载插件、注入 Effect"]
    end

    subgraph "合同落账与回滚"
        Effects["contracts.effects<br/>apply_effects、rollback_round"]
        Base["contracts.base<br/>_upsert_field_value_row、recompute_contract_companies<br/>_notify_companies_changed"]
        RegionEffects["contracts.region_effects<br/>apply_region_effect"]
        Values["contracts.values<br/>effect_after、ensure_numeric_effect<br/>resolve_effect_company"]
        Engine["contracts.engine<br/>对外 re-export apply_effects、rollback_round"]
    end

    subgraph "示例插件"
        Purchase["examples.contract_purchase"]
        InventoryCheck["examples.contract_inventory_check"]
    end

    Purchase --> Api
    InventoryCheck --> Api
    Loader --> Api
    Engine --> Effects
    Engine --> Base
    Engine --> Values
    Engine --> RegionEffects
    Effects --> Base
    Effects --> Values
    Effects --> RegionEffects
    RegionEffects --> Values
```

**图表来源**
- [api.py:1-60](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L60)
- [loader.py:29-76](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L29-L76)
- [engine.py:27-130](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L27-L130)
- [effects.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L1-L60)
- [base.py:1-142](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L1-L142)
- [region_effects.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L1-L60)
- [contract_purchase.py:1-63](file://tools/plugin-sdk/examples/contract_purchase.py#L1-L63)

**小节来源**
- [loader.py:29-76](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L29-L76)
- [engine.py:1-30](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1-L30)

## 核心组件

### Effect 数据契约

`Effect` 是可冻结的数据类，代表一次字段变动的完整描述。它的 `ADD / SUB / SET` 来自 `plugins_runtime.ops`，并提供 `add()`、`sub()`、`set()` 三个构造方法简化写法。实例化后若 `op` 不是运行时常量中的合法操作符，会在 `__post_init__` 阶段立即抛错，而不是等到落账才失败。

| 属性 | 含义 | 约束或默认值 |
|---|---|---|
| `company` | 参与方角色名或公司名 | 执行时解析为 Company；匹配不到则抛错 |
| `field` | 公司字段键或区域字段键 | 必须由产业模型或区域模型定义 |
| `op` | 算子 | `ADD`、`SUB`、`SET`，否则构造阶段报错 |
| `value` | 算术值或集合覆盖值 | `SET None` 表示清空 |
| `region` | 非空时表示区域字段效果 | 为空时表示公司字段效果 |

### 数字字段强校验

`ensure_numeric_effect` 用于 `NUMBER` 字段写入前的安全检查。它在以下情况跳过校验：字段类型不是 `NUMBER`。对 `NUMBER` 字段，它先允许 `SET None`，随后拒绝布尔值和容器类型，再尝试用 `Decimal` 把值转成数字，最后要求该数字必须是有限值。字段标签优先使用产业字段的 `name`，未命中时用 `field_label` 或 `'该字段'` 兜底，因此错误消息既能指向字段名，也能退化为原始字段键。

### 区域效果回调

`apply_region_effect` 负责把带 `region` 字段的 `Effect` 落到区域字段上。它的处理顺序严格遵循“解析公司 → 解析区域 → 查找区域字段 → 不允许公式字段 → 数值校验 → 所属区域校验 → 读基线 → 应用算子 → 写区域值 → 写效果记录 → 写字段日志”。区域标识既可以是整数 ID，也可以是字符串名称；二者都无法定位时会抛出“效果指向未知区域”。

**小节来源**
- [api.py:1-60](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L60)
- [values.py:1-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L42)
- [region_effects.py:19-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L19-L60)

## 架构总览

合同系统在生效阶段按如下方式落地 effect：

1. 引擎通过 `party_company_map` 批量解析参与方角色到公司，并复用 `_definitions_lookup` 缓存的行业字段定义。
2. 锁定涉及公司的全部字段行，使并发落账与回滚串行化。
3. 对 `region` 非空的 effect，交给 `apply_region_effect`。
4. 对公司 effect 调用 `resolve_effect_company` 和 `ensure_numeric_effect`，并从基线值计算 after。
5. 补录时先在内存 `overrides` 中叠加；标记为财年定时器实体字段的不回写当前值，只记审计。
6. 无论是否补录，都会创建不可变的 `ContractFieldEffect` 并同步 `write_field_log`。
7. 最后由 `recompute_contract_companies` 重算公式字段，并由 `_notify_companies_changed` 广播公司变化；区域 effect 还额外广播区域更新。

```mermaid
flowchart TD
    Start["开始 apply_effects"] --> MapCompanies["party_company_map 解析参与方角色"]
    MapCompanies --> LockRows["_lock_company_field_rows 加行锁"]
    LockRows --> ForEach["逐个处理 effect"]
    ForEach --> HasRegion{"effect.region 是否为区域字段？"}
    HasRegion -->|是| RegionFlow["apply_region_effect"]
    HasRegion -->|否| ResolveCompany["resolve_effect_company"]
    ResolveCompany --> LookupField["_definitions_lookup 查行业字段"]
    LookupField --> TypeCheck["ensure_numeric_effect 强校验"]
    TypeCheck --> ReadBefore["读取 before 基线值"]
    ReadBefore --> CalcAfter["effect_after 计算 after"]
    CalcAfter --> WriteValue["_upsert_field_value_row 写字段值"]
    WriteValue --> Audit["写 ContractFieldEffect 与字段日志"]
    RegionFlow --> CollectChange["收集变更通知"]
    Audit --> CollectChange
    CollectChange --> Recalc["recompute_contract_companies 重算公式"]
    Recalc --> Notify["_notify_companies_changed 广播"]
    Notify --> End["结束"]
```

**图表来源**
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)
- [base.py:41-142](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L41-L142)
- [region_effects.py:31-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L31-L60)
- [values.py:1-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L42)

## 关键组件分析

### values.py：数值与影响计算基础

#### resolve_effect_company 的角色与公司名双重解析

该方法接受一个 `Effect.company` 和已解析好的 `{参与方角色: 公司对象}` 映射。其优先级如下：

1. 若 `effect.company` 本身就是参与方角色键，则返回对应公司。
2. 否则遍历 `companies` 的值，找到 `name` 同名的公司。
3. 两者都不匹配时抛出 `ContractError`，错误文案包含原始目标字符串。

```mermaid
flowchart TD
    Input["传入 effect.company 和 companies 映射"] --> RoleMatch{"effect.company 是参与方角色键？"}
    RoleMatch -->|是| ReturnRole["返回对应公司"]
    RoleMatch -->|否| NameLoop["遍历 companies 值"]
    NameLoop --> NameMatch{"存在同名字段？"}
    NameMatch -->|是| ReturnName["返回公司对象"]
    NameMatch -->|否| Raise["抛出 ContractError<br/>效果指向未知公司/角色"]
```

**图表来源**
- [values.py:11-19](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L11-L19)

#### ensure_numeric_effect 的 NUMBER 强校验规则

该函数的核心意图是避免“非法值被 Python 转成 `0` 然后安静入账”。它对每个输入都做以下判断：

| 输入场景 | 行为 |
|---|---|
| 字段类型不是 `NUMBER` | 直接放行，不做数字校验 |
| `value` 是 `None` 且 `op` 为 `SET` | 视为清空，允许通过 |
| `value` 是 `bool` | 抛出 `ContractError`，提示不能写入该类型 |
| `value` 是 `dict`、`list`、`tuple`、`set` | 抛出 `ContractError` |
| 转为 `Decimal` 失败 | 抛出 `ContractError`，提示值不是数字 |
| 结果是无穷或 `NaN` | 抛出 `ContractError`，提示必须是有限数字 |

这条路径在主链公司字段落账前由 `effects.apply_effects` 调用，并在区域 effect 路径中按 `RegionField.field_type` 再次调用，从而同时覆盖公司字段和区域字段。字段标签优先使用 `definition.name`，只在字段定义缺失时退化为 `effect.field`。

```mermaid
flowchart TD
    Start["enter ensure_numeric_effect"] --> IsNumber{"字段类型为 NUMBER？"}
    IsNumber -->|否| Pass["直接放行"]
    IsNumber -->|是| IsSetNone{"value 是 None 且 op 为 SET？"}
    IsSetNone -->|是| Allow["允许清空，继续"]
    IsSetNone -->|否| IsForbidden{"是 bool 或容器？"}
    IsForbidden -->|是| ErrorType["抛出类型不合法错误"]
    IsForbidden -->|否| TryDecimal["尝试 Decimal 转换"]
    TryDecimal --> ConvertOk{"转换成功？"}
    ConvertOk -->|否| ErrorNotNumber["抛出非数字错误"]
    ConvertOk -->|是| FiniteCheck{"是否有限数字？"}
    FiniteCheck -->|否| ErrorInfinity["抛出非有限数字错误"]
    FiniteCheck -->|是| Done["校验通过"]
```

**图表来源**
- [values.py:21-34](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L21-L34)
- [region_effects.py:31-46](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L31-L46)

#### effect_after 的统一算子入口

`effect_after(before, op, value)` 本身只做参数委托，把实际运算交给 `plugins_runtime.ops.apply`。插件侧看到的语义包括：

| 算子 | 标量语义 | 字典语义 | 列表语义 |
|---|---|---|---|
| `ADD` | 相加 | 同名键数值相加，新键新增 | 并集去重追加 |
| `SUB` | 相减 | 逐键减去给定值 | 移除指定值 |
| `SET` | 覆盖为 value | 按键级覆盖 | 整列替换 |

**小节来源**
- [values.py:11-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L11-L42)

### effects.py：落盘与回滚的唯一落点

`effects.apply_effects` 是当前唯一的合同 effect 落盘入口。它把 engine 原文件中重复的循环逻辑、锁行、审计与广播移到这里，并把字段值写入交给 `base._upsert_field_value_row`；引擎现在主要做参数组装、事务组织和兼容层 re-export。

关键流程如下：

| 步骤 | 责任 |
|---|---|
| 解析参与方 | `party_company_map` 生成 `{role: Company}` 映射 |
| 加行锁 | `_lock_company_field_rows` 对所有受影响公司字段取 `select_for_update` |
| 分发区域 effect | 非空 `region` 直接交给 `apply_region_effect` |
| 公司 effect | 解析公司、查字段定义、`ensure_numeric_effect`、读 before、`effect_after` |
| 补录合并 | `overrides[key] = after`，并对定时器实体字段跳过当前值回写 |
| 落值 | 调用 `_write_value` → `_upsert_field_value_row` |
| 审计 | 写 `ContractFieldEffect` 和 `write_field_log` |
| 通知 | 有普通 effect 时 `_notify_companies_changed`，有区域 effect 时广播区域 |

```mermaid
sequenceDiagram
    participant Caller as "调用方（engine）"
    participant Apply as "effects.apply_effects"
    participant Mapper as "party_company_map"
    participant Region as "apply_region_effect"
    participant Value as "values.ensure_numeric_effect / effect_after"
    participant Upsert as "base._upsert_field_value_row"
    participant Audit as "ContractFieldEffect / FieldLog"
    participant Notify as "_notify_companies_changed"

    Caller->>Apply: 传入 contract、effects、source、operator、basis
    Apply->>Mapper: 批量解析参与方角色
    Mapper-->>Apply: {role: company}
    Apply->>Apply: _lock_company_field_rows
    loop 对每个 effect
        alt region 非空
            Apply->>Region: apply_region_effect(contract, effect, companies)
            Region->>Audit: 写区域 effect 与字段日志
        else 公司字段
            Apply->>Value: resolve_effect_company + ensure_numeric_effect
            Value-->>Apply: 通过或抛错
            Apply->>Value: effect_after(before, op, value)
            Apply->>Upsert: _write_value(company, field, after, fiscal_year)
            Upsert-->>Apply: 已存在行则 version+1
            Apply->>Audit: 写 ContractFieldEffect 与字段日志
        end
    end
    Apply->>Notify: 根据 effect 类型广播公司或区域变化
    Notify-->>Caller: 完成
```

**图表来源**
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)
- [base.py:113-128](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L113-L128)

#### _write_value 与 base._upsert_field_value_row 的配合

`_write_value` 承担“财报字段按财年写、实体字段走无财年口径”的规则：

1. 通过 `company_industry_field_map` 取得 `IndustryField` 定义。
2. 若定义属于 `FINANCE`，则按传入的 `fiscal_year` 确定目标财年；无财年时使用最新已存在的财年行。
3. 其余 `data_table` 一律使用 `target_fy = None`。
4. 最终统一调用 `_upsert_field_value_row(company, field_key, target_fy, value)`。

`_upsert_field_value_row` 使用 `get_or_create` 建行；已存在时把 `value` 置为新值、`version += 1`，并显式保存 `value`、`version`、`updated_at`。这样前端 CAS 可以通过版本号检测外部覆盖，而合同落账不会被旧连接读到中间状态。

**小节来源**
- [effects.py:28-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L28-L60)
- [base.py:113-128](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L113-L128)

### base.py：落账后的重算与通知

`base.py` 作为低层共享基元，承担了从 `engine.py` 迁移来的两项重要副作用：

- **`_upsert_field_value_row`**：通用字段值行写入，`effects._write_value` 为其上游，`industry_services` 也间接依赖这一不变语义。
- **`recompute_contract_companies`**：统计本轮 effect 涉及的公司在 `isnull=True` 区域下的所有公司字段效应，逐家公司调用 `recompute_company_fields`，并把 `changed_fields` 回传给调用者；只有在公式确实发生变化时才调用 `_notify_companies_changed(..., reason='recompute')`，从而避免每次提交都广播。
- **`_notify_companies_changed`**：比赛上下文中通过 `emit_resource_changed_after_commit` 广播 `companies.updated`，原因参数由调用方区分 `contract`、`recompute`、`contract-rollback`。

`party_company_map` 保证返回值顺序与 `contract.parties` 一致，这是 `resolve_effect_company` 能按 role key 精确匹配的前提。`_assert_backfill_backup` 则在补录前先校验财年末备份是否存在、是否包含本次所有参与公司，缺失时直接抛出 `ContractError`。

**小节来源**
- [base.py:41-142](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L41-L142)

### 区域效果扩展：apply_region_effect 与 region 作用域

区域字段是公司字段之外的另一条作用轴。一个带 `region` 字段的 `Effect` 会被识别为区域效果，不再走公司字段路径。

| 步骤 | 行为 |
|---|---|
| 解析公司 | 使用与主链相同的 `resolve_effect_company` |
| 解析区域 | 支持区域 ID 或区域名；无法定位时抛出 `ContractError` |
| 查找字段 | 必须存在对应 `RegionField`，否则报错 |
| 公式保护 | 如果区域字段带有 non-empty `formula`，禁止通过合同修改 |
| 数值校验 | 按 `RegionField.field_type` 执行 `ensure_numeric_effect` |
| 所属区域校验 | 公司所在区域集合必须包含目标区域，否则报错 |
| 读取基线 | 按合同财年读取区域值 |
| 计算 after | 调用 `effect_after` |
| 写入 | 写区域值、写 `ContractFieldEffect`、写 `write_field_log` |

```mermaid
sequenceDiagram
    participant Engine as "effects.apply_effects"
    participant RegionHandler as "apply_region_effect"
    participant Resolver as "resolve_effect_company"
    participant RegionModel as "Region、RegionField"
    participant RegionSvc as "read/write_region_value"
    participant Audit as "审计与日志"

    Engine->>RegionHandler: contract、effect、companies、source、operator
    RegionHandler->>Resolver: 解析 effect.company
    Resolver-->>RegionHandler: acting_company
    RegionHandler->>RegionModel: resolve_region(effect.region)
    RegionModel-->>RegionHandler: region
    RegionHandler->>RegionModel: RegionField.objects.filter(field_key=...)
    RegionModel-->>RegionHandler: field 或未定义
    RegionHandler->>RegionHandler: 检查 formula 是否非空
    RegionHandler->>RegionSvc: company_belongs_to_region(acting_company, region)
    RegionSvc-->>RegionHandler: 通过或未通过
    RegionHandler->>RegionSvc: read_region_value(region.id, field.field_key, fiscal_year)
    RegionSvc-->>RegionHandler: before
    RegionHandler->>Engine: effect_after(before, op, value)
    Engine-->>RegionHandler: after
    RegionHandler->>RegionSvc: write_region_value(region.id, field.field_key, after)
    RegionHandler->>Audit: 写 ContractFieldEffect 与 write_field_log
```

**图表来源**
- [region_effects.py:19-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L19-L60)
- [values.py:11-19](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L11-L19)

**小节来源**
- [region_effects.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L1-L60)

### check 与 apply 的两段式约定

插件接口采用两段式设计：

| 阶段 | 职责 | 返回值 |
|---|---|---|
| `check(ctx)` | 只做验证与提示，不改变任何数据 | 问题字符串列表 |
| `apply(ctx)` | 收集需要落账的效果 | `Effect` 列表 |

这个约定的好处是：

1. 用户可以在提交前看到检查失败原因。
2. 实际落账发生在 `effects.apply_effects` 内部，避免插件绕过审计逻辑。
3. 引擎可以统一收集 effect 列表，做行锁、事务性写库、统一回滚和统一审计。

`loader.validate_contract_plugin` 会检查 `check` 和 `apply` 必须是可调用对象，并且签名恰好只接收一个 `ctx` 参数。此外，`load_plugin` 会在导入后将 `Effect`、`ContractContext`、`IndustryContext` 注入到插件模块命名空间中，使插件可以用顶层名称而无需 import。

```mermaid
sequenceDiagram
    participant User as "提交合同"
    participant View as "视图层"
    participant Loader as "load_plugin / validate_contract_plugin"
    participant Check as "check(ctx)"
    participant Apply as "apply(ctx)"
    participant Effects as "effects.apply_effects"
    participant Audit as "ContractFieldEffect 与字段日志"

    User->>Loader: 加载插件
    Loader->>Loader: AST 守卫扫描
    Loader->>Loader: 注入 Effect 与 Context
    View->>Check: 先执行检查
    Check-->>View: 返回问题列表
    View->>Apply: 通过后执行 apply
    Apply-->>View: 返回 Effect 列表
    View->>Effects: apply_effects(contract, effects, source, operator, basis)
    Effects->>Effects: 解析公司、校验数值、计算 before/after
    Effects->>Audit: 落库审计记录
    Audit-->>Effects: 完成
    Effects-->>View: 落账完成
```

**图表来源**
- [loader.py:29-76](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L29-L76)
- [loader.py:78-114](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L78-L114)
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)
- [contract_purchase.py:40-63](file://tools/plugin-sdk/examples/contract_purchase.py#L40-L63)

**小节来源**
- [loader.py:29-76](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L29-L76)
- [loader.py:78-114](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L78-L114)

### Effect 不可变审计契约

契约的核心约束是：**插件不得直接写库**。引擎通过以下机制保障这一契约：

1. 插件只能拿到 `ContractContext`，没有直接 ORM 写入通道。
2. `apply` 的返回值被当作待落账清单。
3. 只有 `effects.apply_effects` 与 `rollback_round` 会创建 `ContractFieldEffect`，保存 `op`、`value_raw`、`before_raw`、`after_raw`。
4. 字段日志同步记录来源、公司、区域、字段、前后值、轮次和操作者。
5. `rollback_round` 按时间逆序读取这些记录，并调用 `ops.inverse_apply` 计算回滚后的值与回退算子。

```mermaid
stateDiagram-v2
    [*] --> 检查通过
    检查通过 --> 收集效果 : apply 返回 Effect 列表
    收集效果 --> 公司字段校验 : 非区域 effect
    收集效果 --> 区域字段校验 : 含 region 的 effect
    公司字段校验 --> 计算 after
    区域字段校验 --> 计算 after
    计算 after --> 写效果记录 : ContractFieldEffect
    写效果记录 --> 写字段日志 : write_field_log
    写字段日志 --> 落账完成
    落账完成 --> 可回滚 : 记录保留 before/after/op/value_raw
```

**图表来源**
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)
- [effects.py:148-240](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L148-L240)

**小节来源**
- [effects.py:61-240](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L240)

### engine.py 到 effects.py 与 base.py 的职责迁移

`engine.py` 目前主要负责状态机、提交确认、编号分配、事务组织、冻结检查和面向外部的函数导出；`apply_effects` 与 `rollback_round` 由 `engine` 重新导出，使其既有引用路径仍然可用。

| 概念 | 当前实现位置 | 作用 |
|---|---|---|
| Effect 落盘主循环 | `effects.py::apply_effects` | 行锁、解析、校验、读基线、计算、写值、审计、通知 |
| 字段值写入 | `effects.py::_write_value` + `base.py::_upsert_field_value_row` | 财报字段按财年、实体字段按无财年 |
| 回滚 | `effects.py::rollback_round` | 逆序读审计、`ops.inverse_apply`、补录快照刷新 |
| 公式重算 | `base.py::recompute_contract_companies` | 按 effect 中的公司统计并调用 `recompute_company_fields` |
| 变更广播 | `base.py::_notify_companies_changed` | 统一 `emit_resource_changed_after_commit` |
| 兼容导出 | `engine.py` | `from .effects import ...` 重新导出，保持旧测试与上层引用 |

迁移的目标是“行为语义不变”，因此上述路径变更不应影响外部 API：`apply_effects` 仍接收 `contract、effects、source、operator、basis`，`rollback_round` 仍按合同、操作者和轮次逆序回滚。

**小节来源**
- [engine.py:27-130](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L27-L130)
- [effects.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L1-L60)
- [base.py:41-142](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L41-L142)

## 依赖关系分析

Effect 体系的关键依赖关系如下：

- `plugins_runtime.api.Effect` 依赖 `plugins_runtime.ops` 提供 `ADD / SUB / SET / is_valid / apply / inverse_apply`。
- `plugins_runtime.loader.load_plugin` 依赖 `ast_guard` 做静态扫描，并在导入后向模块注入 `Effect` 和 `ContractContext`。
- `contracts.effects.apply_effects` 依赖 `base.pary_company_map`、`base._definitions_lookup`、`base._upsert_field_value_row`、`base.recompute_contract_companies`、`base._notify_companies_changed`、`values.resolve_effect_company`、`values.ensure_numeric_effect`、`values.effect_after`、`region_effects.apply_region_effect`。
- `contracts.region_effects.apply_region_effect` 依赖 `contracts.values` 中的公司解析、数字校验与算子计算，同时依赖 `apps.competition.regions.models.Region`、`RegionField` 及 `apps.competition.regions.services`。
- 示例插件只依赖 `bcm_plugin_sdk` 中的输入定义与 `Effect`，并不直接写库。

```mermaid
graph LR
    Api["plugins_runtime.api.Effect"] --> Ops["plugins_runtime.ops"]
    Loader["plugins_runtime.loader"] --> Api
    Loader --> Guard["ast_guard"]
    Engine["contracts.engine"] --> EffectsM["contracts.effects"]
    Engine --> BaseM["contracts.base"]
    Engine --> ValuesM["contracts.values"]
    Engine --> RegionM["contracts.region_effects"]
    EffectsM --> BaseM
    EffectsM --> ValuesM
    EffectsM --> RegionM
    RegionM --> ValuesM
    RegionM --> RegionServices["apps.competition.regions.services"]
    Purchase["examples.contract_purchase"] --> Api
    InventoryCheck["examples.contract_inventory_check"] --> Api
```

**图表来源**
- [api.py:1-60](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L60)
- [loader.py:29-76](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L29-L76)
- [engine.py:27-130](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L27-L130)
- [effects.py:1-35](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L1-L35)
- [base.py:1-35](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L1-L35)
- [contract_purchase.py:1-63](file://tools/plugin-sdk/examples/contract_purchase.py#L1-L63)

**小节来源**
- [loader.py:1-30](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L1-L30)

## 性能与审计特征

- **批量解析**：引擎先调用 `party_company_map` 一次性把参与方角色映射为公司对象，并使用 `_definitions_lookup` 按公司缓存 `company_industry_field_map`。
- **并发保护**：`_lock_company_field_rows` 对涉及公司字段行取 `select_for_update`；在非原子事务中直接跳过，由唯一约束兜底。
- **补录内存叠加**：同一个合同内多个 effect 在 `basis` 模式下先在 `overrides` 中合并，减少重复历史读取。
- **定时器字段保护**：财年定时实体字段在落账和回滚两处都跳过当前值回写，只记录审计。
- **单向变更广播**：根据是否存在普通 effect 或区域 effect，分别发送公司字段变更或区域更新；公式重算仅在 `changed > 0` 时广播。
- **逆序回滚**：`rollback_round` 按 `created_at` 降序、`id` 降序读取 `ContractFieldEffect`，并用 `ops.inverse_apply` 还原 before/after。

[本节为通用行为说明，未直接分析特定源码片段]

## 故障排查指南

### Effect 未真正落库

常见原因是插件 `apply` 返回的是空列表、effect 被过滤掉，或目标公司/区域无法解析。排查路径：

1. 确认 `apply` 确实返回 `list[Effect]`，而不是只打印或赋值到局部变量。
2. 若 `company` 传了参与方角色，请确认该 role 存在于 `PARTY_ROLES` 中，并被 `party_company_map` 加入公司映射。
3. 若传的是公司名，请确认该公司存在于 `contract.parties` 的公司 ID 列表中。
4. 对于区域字段，还要检查 `effect.region` 是否为非空字符串或数字，且 `Region.objects.filter(name=...)` 能定位到区域。
5. 若 `definition` 为空，`ensure_numeric_effect` 会以 `effect.field` 作为 label 报出字段定义缺失导致的诊断信息。
6. 检查 `apply_effects` 是否被调用；若 `check` 先失败，就不会进入 apply。

相关报错通常来自：

- `resolve_effect_company` 找不到公司/角色。
- `apply_region_effect.resolve_region` 找不到区域。
- 区域字段不存在、带有 `formula`，或 `company_belongs_to_region` 返回 False。

**小节来源**
- [values.py:11-19](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L11-L19)
- [region_effects.py:19-58](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L19-L58)
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)

### TYPE 不合法却“静默按 0 入账”

这是 `ensure_numeric_effect` 要防止的场景。如果你发现非法值变成 `0`，请检查：

| 可能原因 | 判断方式 |
|---|---|
| 字段类型不是 `NUMBER` | 校验函数会在第一个条件就 `return`，`TEXT`、`DICT` 等不会进入数字校验 |
| 传入布尔值或容器 | 数字校验会直接抛 `ContractError` |
| 传入无法转成 `Decimal` 的字符串 | 数字校验会抛 `ContractError`，文案中包含 value |
| 传入无穷或 NaN | 数字校验会抛 `ContractError`，文案中包含 value |
| 实际写入走了其他路径 | 检查是否有非 `apply_effects` 的直接写库或旧兼容逻辑 |

建议核对字段定义的 `type` 是否确实是 `NUMBER`，以及在 `apply` 中是否把输入值做了无约束转换。注意 `ensure_numeric_effect` 是在 `_write_value` 之前执行的，因此一旦抛错，`_upsert_field_value_row` 不会被调用。

**小节来源**
- [values.py:21-34](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L21-L34)
- [effects.py:88-100](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L88-L100)

### CHECK 通过但 APPLY 行为不符

请确认两段式约定没有被破坏：

1. `check` 只做断言，不要在其中构造并存储 effect。
2. `apply` 应只聚合 effect 并返回。
3. 不要依赖隐式全局状态作为“已经做过某事”的判断依据。
4. 如需跨 effect 共享结果，应在 `apply` 内部临时计算后再生成 effect。
5. 不要在 `check` 里读取可能变化的实时行，因为它不落在同一业务事务中。

**小节来源**
- [loader.py:78-114](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L78-L114)
- [contract_purchase.py:40-63](file://tools/plugin-sdk/examples/contract_purchase.py#L40-L63)

### 区域效果报“未知区域”或“公司不在该区域”

区域效果的错误更贴近业务规则，而不是单纯的数据类型错误：

- 缺少区域：`effect.region` 为空字符串或既不能按 `int(raw)` 定位、也不能按 `name` 定位。
- 区域字段未定义：比赛包中没有为该 `field_key` 创建 `RegionField`。
- 公式保护生效：区域字段 `formula` 非空，不允许通过合同修改。
- 所属区域不满足：公司的主区域或多值所在区域集合不包含目标区域名。
- 数值不合法：区域 effect 中对 `NUMBER` 字段同样会执行 `ensure_numeric_effect`。

**小节来源**
- [region_effects.py:19-58](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py#L19-L58)

### 回滚或补录导致数值不一致

回滚路径依赖审计记录中的 `value_raw`、`before_raw`、`after_raw` 以及 `ops.inverse_apply`。排查时优先查看：

1. 对应 `round_no` 的 `ContractFieldEffect` 是否存在，且 `round_no` 与 `rollback_round` 的目标一致。
2. 补录合同时 `basis` 是否携带正确财年快照；`_assert_backfill_backup` 会在参与公司缺失时报错。
3. 定时器实体字段是否因 `timer_enabled` 而在落账和回滚两侧都跳过当前值回写。
4. 回滚结束后，`recompute_contract_companies` 是否使用了相同的 `round_no`，因为它是通过 `ContractFieldEffect.objects.filter(round_no=...)` 收集公司的。
5. 回滚成功后仍会按相同逻辑广播 `contract-rollback` 的公司和区域通知，若前端未刷新，请检查广播通道而非仅看数据库。

**小节来源**
- [effects.py:148-240](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L148-L240)
- [base.py:69-112](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L69-L112)

### 字段值版本号未按预期递增

`_upsert_field_value_row` 只在行已存在时 `row.version += 1`；新建行的初始版本为 1。如果看到版本号没有变化，请检查：

- 查询是否在同一个事务中使用了对齐的连接和字段键；
- 是否通过 `target_fy=None` 与当前写路径一致，否则会读到不同财年或无财年行；
- 是否在其他路径直接更新了 `CompanyFieldValue.value` 而绕过了 `_upsert_field_value_row`。

**小节来源**
- [base.py:113-128](file://BusinessCompetitionManagerWeb/apps/competition/contracts/base.py#L113-L128)
- [effects.py:28-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L28-L60)

## 结论

Effect 体系把“业务想要改什么”和“如何安全地改”拆成了两条清晰路径：插件只声明 `Effect`，`effects.apply_effects` 负责角色解析、行锁、字段定义查找、数值强校验、基线读取、算子计算、字段值写入、审计记录、公式重算、广播与回滚；`region_effects.apply_region_effect` 在其基础上增加“域归属 + 公式保护”；`base.py` 承接 `_upsert_field_value_row`、`recompute_contract_companies`、`_notify_companies_changed` 等共享副作用，避免反向依赖 `engine.py`。

引擎对外的 `apply_effects`、`rollback_round` 语义保持不变，只是实现入口从 `engine.py` 移动到 `effects.py`；`_upsert_field_value_row` 与 `recompute_contract_companies` 语义也保持一致，只是从 `engine.py` 移动到了 `base.py`。`ensure_numeric_effect` 仍是防止静默 `0` 落账的关键屏障，`resolve_effect_company` 保证了 effect 的目标始终能映射到真实公司或参与方角色，`effect_after` 则让 `ADD`、`SUB`、`SET` 的计算语义集中在运行时的 `plugins_runtime.ops` 中。

对插件开发者而言，最简实践是：在 `check` 中报告问题，在 `apply` 中返回 `Effect` 列表；不要把副作用放到其他地方；不要假设引擎一定会写出某个 effect——只要未命中 `apply_effects` 的落账路径，它就会像从未发生一样消失。

## 附录：插件使用参考

### 推荐写法

采购示例展示了标准模式：`check` 计算金额、检查买方资金与原料引用；`apply` 只返回卖方收款、买方付款的两个 `Effect`。库存校验示例则展示了字典型 `raw_stock` 的用法：`check` 逐项核对库存，`apply` 使用 `Effect.sub` 按 key 逐项扣减，未出现的 key 保留原值。

```mermaid
flowchart TD
    Check["check 只返回问题列表"] --> Problems{"是否还有问题？"}
    Problems -->|是| Block["拒绝提交"]
    Problems -->|否| Apply["apply 聚合 Effect 列表"]
    Apply --> Effects["effects.apply_effects 落盘"]
    Effects --> Validate["解析公司、校验数值、计算 after"]
    Validate --> Commit["写字段值与 ContractFieldEffect"]
    Commit --> Recalc["recompute_contract_companies"]
    Recalc --> Notify["_notify_companies_changed"]
```

**图表来源**
- [contract_purchase.py:40-63](file://tools/plugin-sdk/examples/contract_purchase.py#L40-L63)
- [contract_inventory_check.py:30-54](file://tools/plugin-sdk/examples/contract_inventory_check.py#L30-L54)
- [effects.py:61-147](file://BusinessCompetitionManagerWeb/apps/competition/contracts/effects.py#L61-L147)

### 常用输入与上下文读取

`ContractContext` 提供 `party`、`parties`、`company_field`、`company_fields`、`input`、`input_list`、`input_number`、`item`、`regions`、`region_field`、`node_region`、`price` 等方法。它们的设计目标是让插件能够读取参与方、公司、区域、输入项、基础数据和价格，但写入必须通过 `Effect`。

**小节来源**
- [api.py:60-200](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L60-L200)

### 典型测试输入形式

用例 JSON 展示了如何用 `parties` 声明参与方、`fields` 声明初始值、`inputs` 声明表单输入，并通过 `field_types` 声明 `cash` 是 `NUMBER`、`raw_stock` 是 `DICT`。这类结构可直接服务于单元测试或试运行，帮助在插件上线前验证 check 与 apply 的一致性。

**小节来源**
- [case_inventory_check.json:1-22](file://tools/plugin-sdk/examples/case_inventory_check.json#L1-L22)
- [contract_inventory_check.py:1-54](file://tools/plugin-sdk/examples/contract_inventory_check.py#L1-L54)