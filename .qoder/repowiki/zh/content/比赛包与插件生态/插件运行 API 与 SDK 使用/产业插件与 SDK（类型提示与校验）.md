# 产业插件与 SDK（类型提示与校验）

<cite>
**本文档引用的文件**
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py)
- [tools/plugin-sdk/bcm_plugin_sdk/schema.py](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py)
- [tools/plugin-sdk/bcm_plugin_sdk/regions.py](file://tools/plugin-sdk/bcm_plugin_sdk/regions.py)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py)
- [tools/plugin-sdk/bcm_plugin_sdk/__main__.py](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py)
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py)
- [tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py)
- [tools/plugin-sdk/templates/industry_template.py](file://tools/plugin-sdk/templates/industry_template.py)
- [tools/plugin-sdk/examples/industry_manufacture.py](file://tools/plugin-sdk/examples/industry_manufacture.py)
- [tools/plugin-sdk/examples/contract_purchase.py](file://tools/plugin-sdk/examples/contract_purchase.py)
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json)
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json)
</cite>

## 目录

1. [介绍](#介绍)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与运行期边界](#性能与运行期边界)
8. [故障排查](#故障排查)
9. [结论](#结论)

## 介绍

本仓库的 `bcm-plugin-sdk` 提供两类能力：

- **开发期类型提示与静态校验**：在编辑器或命令行中帮助检查插件常量、字段定义、引用与语法，不需要 Django 和数据库。
- **运行时上下文类型声明**：让 `ContractContext`、`IndustryContext`、`Effect`、字段构造函数具备参数名补全与返回类型提示，同时保证插件运行期不引入内部验证模块。

产业插件的核心契约是三个顶层常量：`INDUSTRY_KEY`、`INDUSTRY_NAME`、`FIELDS`；区域字段契约位于独立的 `region-fields.json` 文档中；表单契约则由合同插件中的 `INPUT_SCHEMA`、`PARTY_ROLES` 表达。SDK 提供 `IndustryFieldSpec`、`industry_*_field`、`RegionFieldSpec`、`region_field`、`input_schema` 相关构造函数，以及 `validate_source` / `validate_file` 两个只读校验接口。

## 项目结构

```mermaid
graph TB
    A["插件文件<br/>contract_*.py / industry_*.py"] --> B["sdk.__init__<br/>公开构造函数与类型"]
    B --> C["schema.py<br/>InputSchema / IndustryFieldSpec / 字段构造器"]
    B --> D["regions.py<br/>RegionFieldsDocument / region_field"]
    B --> E["_runtime/api.py<br/>ContractContext / IndustryContext / Effect"]
    B -.开发工具链.-> F["validate.py<br/>validate_source / validate_file"]
    B -.开发工具链.-> G["runner.py<br/>本地试跑"]
    H["__main__.py<br/>check / run"] --> F
    H --> G
    I["schemas/*.json<br/>JSON Schema"] --> F
    I --> J["包清单 input-schema / manifest"]
```

**图表来源**
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py:38-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L38-L97)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:20-135](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L20-L135)
- [tools/plugin-sdk/bcm_plugin_sdk/__main__.py:7-18](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L7-L18)
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json:1-41](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json#L1-L41)
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json:1-52](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json#L1-L52)

### 插件运行期 API

插件文件实际运行时只能使用 `__init__.py` 暴露的名称，例如：

- 上下文类型：`ContractContext`、`IndustryContext`、`Effect`
- 输入类型：`TableName`、`FieldType`、`InputField`、`InputSchema`、`PartyRole`、`PartyRoles`
- 产业字段类型：`IndustryFieldSpec`、`IndustryFieldType`
- 输入构造器：`number_field`、`text_field`、`bool_field`、`ref_field`、`list_field`、`party_role`
- 产业字段构造器：`industry_number_field`、`industry_text_field`、`industry_bool_field`、`industry_dict_field`、`industry_list_field`、`industry_field`
- 区域字段类型：`RegionFieldSpec`、`RegionFieldType`、`RegionFieldsDocument`、`region_field`、`region_fields_document`

包初始化时会删除 `_runtime`、`regions`、`schema`、`validate` 子模块属性，避免把实现细节挂到包命名空间上。但 `validate_source` 与 `validate_file` 仍显式放入 `__all__`，供开发脚本或命令行动态调用。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py:7-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L7-L97)

### 开发工具链边界

以下模块仅属于开发工具链，不应被插件作为运行期 API 直接使用：

| 模块 | 职责 | 典型位置 |
|---|---|---|
| `schema.py` | 字段 TypedDict 定义与字典构造器，服务于类型提示与 JSON 形状 | 类型提示层 |
| `regions.py` | 区域字段 TypedDict 与 `region-fields.json` 构造方式 | 领域约定层 |
| `validate.py` | 源码 AST 扫描、导入白名单、字段重复、label 缺失、定时器格式校验 | 开发工具层 |
| `runner.py` | 加载插件、模拟 `ctx` 数据、执行 `check` / `apply` | 本地试跑工具 |
| `__main__.py` | 路由到 `check` 与 `run` 子命令 | 命令行入口 |
| `_runtime/api.py` | `Effect`、`ContractContext`、`IndustryContext` 的实际实现 | 受控运行时 API |

## 核心组件

### 产业插件接口契约

产业插件是一个 Python 模块，至少包含：

- `INDUSTRY_KEY`：合法 Python 标识符，用于唯一标识产业类型。
- `INDUSTRY_NAME`：中文显示名。
- `FIELDS`：非空字段列表，每一项是 `IndustryFieldSpec` 对象。

SDK 中的约束如下：

| 字段 | 含义 | 约束 |
|---|---|---|
| `key` | 字段键 | 必须是非空字符串 |
| `name` | 中文名称 | 不能为空 |
| `type` | 字段类型 | 取值为 `NUMBER` / `TEXT` / `BOOL` / `BOOLEAN` / `REF` / `DATE` / `DICT` / `LIST` |
| `table` | 所在数据面 | 必须是 `entity` 或 `finance` |
| `default` | 默认值 | 可选 |
| `formula` | 公式表达式 | 只有 `NUMBER` 字段可以写公式 |
| `group` | 分组 | 可选文本 |
| `timerEnabled` | 是否启用财年定时器 | 与 `timerTrigger`、`timerOp`、`timerValue`、`timerValueField` 配合 |
| `timerTrigger` | 触发时机 | 由 SDK 规范化为 `FY_START` 或 `FY_END` |
| `timerOp` | 操作 | 由 SDK 规范化为 `SET` / `ADD` / `SUB` |
| `timerValue` | 固定定时值 | 按字段类型校验 |
| `timerValueField` | 引用其他区域字段 | 不能引用自身，且引用字段类型需一致 |

`IndustryFieldType` 的类型字面量包含 `NUMBER`、`TEXT`、`BOOL`、`REF`、`DATE`、`DICT`、`LIST`；运行时代码也接受 `BOOLEAN`，因为它会把布尔类类型统一归一化。

重复 key 与缺少 label 的错误来自 `validate_source` 对 `FIELDS` 的遍历：

- 同一个 `FIELDS` 中出现两次相同 `key`，报错为「字段 key 重复」。
- 字段 `name` 为空时，报错提示该字段缺少 name。
- `table` 不是 `entity` 或 `finance`，会报表名非法。
- `type` 不在允许集合中，会列出可用类型。
- 非 `NUMBER` 字段写了 `formula`，会提示只有数值字段支持公式。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/schema.py:52-96](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py#L52-L96)
- [tools/plugin-sdk/bcm_plugin_sdk/schema.py:201-220](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py#L201-L220)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:316-386](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L316-L386)

### REGION 字段声明方式

区域字段用于“每个区域一个当前值”，并可在财年开始或结束时对每个区域值执行定时器操作。它的最小声明方式是 `RegionFieldsDocument`，顶层必须有 `fields`：

| 类型或函数 | 作用 |
|---|---|
| `RegionFieldSpec` | 单条区域字段定义 |
| `RegionFieldType` | 取值为 `NUMBER` / `TEXT` / `BOOL` / `DATE` |
| `RegionFieldsDocument` | 对应 `region-fields.json` 顶层结构 |
| `region_field(...)` | 构造单个区域字段，自动填充定时器开关和大小写 |
| `region_fields_document(fields)` | 把字段列表包装成文档 |

`region_field` 的行为要点：

- `visible=False` 才写入可见性为 false；默认可见。
- 只要配置了 `timer_enabled`、`timer_op`、`timer_value` 或 `timer_value_field`，就会启用 `timerEnabled`。
- `timer_trigger` 会被转换为大写；`timer_op` 也会被转换为大写。
- `formula` 由开发者显式传入；编译器只负责拼装字典，不做解析。

最小用法是生成一个带 `fields` 的文档对象，其中每条区域字段至少提供 key、name、type。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/regions.py:10-74](file://tools/plugin-sdk/bcm_plugin_sdk/regions.py#L10-L74)

### SDK 提供的类型辅助

SDK 把类型别名、类型注解和构造器放在同一模块里，以便编辑器既有完整提示，又能在静态层面发现错误。

| 名称 | 签名语义 | 返回值 |
|---|---|---|
| `TableName` | 可自由命名的字符串 | 表键，运行时由业务数据模型校验 |
| `FieldType` | 任意字符串 | 用于类型提示 |
| `InputField` | TypedDict，含 key、label、type 及可选限制 | 普通输入项 |
| `InputSchema` | `list[InputField]` | 输入项列表 |
| `PartyRole` | TypedDict，含 role、label 及可选 optional | 参与方角色 |
| `PartyRoles` | `list[PartyRole]` | 参与方角色列表 |
| `IndustryFieldSpec` | TypedDict，含 key、name、type、table 等 | 产业字段项 |
| `IndustryFieldType` | 字面量类型 | 产业字段类型提示 |
| `number_field` | 取 key、label 和数值范围 | 数值输入项 |
| `text_field` | 取 key、label | 文本输入项 |
| `bool_field` | 取 key、label | 布尔输入项 |
| `ref_field` | 取 key、label、表名 | `REF:<表>` 输入项 |
| `list_field` | 取 key、label、表名、item_label | `LIST:<表>` 输入项 |
| `party_role` | 取 role、label 和可选 optional | 角色项 |
| `industry_number_field` | 封装 `NUMBER` 产业字段 | 数值产业字段 |
| `industry_text_field` | 封装 `TEXT` 产业字段 | 文本产业字段 |
| `industry_bool_field` | 封装 `BOOL` 产业字段 | 布尔产业字段 |
| `industry_dict_field` | 封装 `DICT` 产业字段 | 字典产业字段 |
| `industry_list_field` | 封装 `LIST` 产业字段 | 列表产业字段 |
| `industry_field` | 通用产业字段构造器 | 所有产业字段项 |

注意 `IndustryFieldSpec.table` 的类型签名限制为 `entity` 或 `finance`，但模板示例使用的是 `'entity'` / `'finance'` 字面量，因此 IDE 应直接通过字符串字面量满足该约束。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/schema.py:25-96](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py#L25-L96)
- [tools/plugin-sdk/bcm_plugin_sdk/schema.py:98-200](file://tools/plugin-sdk/bcm_plugin_sdk/schema.py#L98-L200)

### `validate_source` 与 `validate_file`

两个接口都返回错误字符串列表；空列表表示校验通过。

| 接口 | 参数 | 返回值 | 用途 |
|---|---|---|---|
| `validate_source(source, filename)` | 源码字符串和文件名 | 问题列表 | 已在内存中持有源码时使用 |
| `validate_file(path)` | `pathlib.Path` | 问题列表 | 直接读取文件后交给 `validate_source` |

命令行入口默认行为是进入 `check` 模式：先移除第一个位置参数中的 `check`，再处理剩余目标；如果首个目标为 `--all`，则递归收集目录下 `.py` 文件逐个校验。未提供文件或全部文件通过时退出码分别为失败和成功。

`main` 的输出规则为：

- 出错文件打印 `✗ <路径>`，并在每行以缩进前缀打印问题。
- 通过文件打印 `✓ <路径>`。
- 至少一个文件失败时返回 1，否则返回 0。

典型用法包括：

- `python -m bcm_plugin_sdk check plugins/contract_x.py`
- `python -m bcm_plugin_sdk check --all plugins/`
- `python -m bcm_plugin_sdk run plugins/contract_x.py`

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:388-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L388-L425)
- [tools/plugin-sdk/bcm_plugin_sdk/__main__.py:7-18](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L7-L18)

### 开发约定：`TYPE_CHECKING` 导入

模板明确演示推荐写法：

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bcm_plugin_sdk import IndustryFieldSpec
```

这样做的原因是：

1. **避免运行期依赖**：插件被放进比赛包运行时环境；如果把 SDK 实现全部带入运行期，可能携带不必要代码。
2. **类型提示只在编辑器生效**：AST 校验关注的是导入了哪些模块，而不是运行时是否真实存在 SDK。
3. **防止把开发接口引入插件**：`validate.py` 的 `FORBIDDEN_SDK_IMPORTS` 禁止从 `bcm_plugin_sdk` 直接导入 `runner`、`validate`、`schema`、`regions`、`_runtime`、`validate_source`、`validate_file`、`load_plugin_local`、`run_case_file`、`run_contract_case`、`main`。
4. **保持 SDK 包的整洁性**：`__init__.py` 会主动删除这些内部子模块属性，使插件无法通过 `bcm_plugin_sdk.validate` 之类的路径访问内部实现。

注意事项：

- 仅在 `if TYPE_CHECKING:` 块内导入类型名即可，业务逻辑不要把它当作运行时变量使用。
- 如果确实要在运行期使用上下文类型做赋值提示，应当用字符串形式或在注解上下文中处理，而不是在模块顶部无条件导入。
- 即使使用 `TYPE_CHECKING`，也不应通过相对导入或 `import *` 引入 SDK 内部模块。

**本节来源**
- [tools/plugin-sdk/templates/industry_template.py:1-33](file://tools/plugin-sdk/templates/industry_template.py#L1-L33)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:25-77](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L25-L77)
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py:86-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L86-L97)

### 完整的最小产业插件

最小有效产业插件必须提供：

- `INDUSTRY_KEY`
- `INDUSTRY_NAME`
- `FIELDS`
- `FIELDS` 中至少一项 `IndustryFieldSpec`

示例展示了数字字段、表格型字段、公式字段、定时器字段的组合方式。模板则展示如何在 `entity` 与 `finance` 之间分布字段，以及如何书写注释化的公式说明。

最小结构可理解为：

```python
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bcm_plugin_sdk import IndustryFieldSpec

INDUSTRY_KEY = "your_key"
INDUSTRY_NAME = "你的产业"

FIELDS: list[IndustryFieldSpec] = [
    {
        "key": "field_key",
        "name": "中文名",
        "type": "NUMBER",
        "table": "entity",
    },
]
```

如果改用构造器，可以把 `FIELDS` 写成 SDK 构造函数的返回值列表。示例与模板均可作为起点；修改时应确保 `key` 在同一 `FIELDS` 中唯一，且 `table` 是 `entity` 或 `finance`。

**本节来源**
- [tools/plugin-sdk/templates/industry_template.py:16-33](file://tools/plugin-sdk/templates/industry_template.py#L16-L33)
- [tools/plugin-sdk/examples/industry_manufacture.py:1-18](file://tools/plugin-sdk/examples/industry_manufacture.py#L1-L18)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:340-386](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L340-L386)

### `manifest.schema.json` 与 `input-schema.schema.json` 的角色

这两个 JSON Schema 描述的是包清单与合同输入结构，而不是插件源代码本身。

`manifest.schema.json` 的主要职责：

- 要求 `packageVersion` 必须以 `1.` 开头。
- 要求 `plugins` 数组。
- 每个插件必须包含 `file`、`kind`、`key`、`version`、`sha256`。
- `kind` 只能是 `CONTRACT` 或 `INDUSTRY`。
- `key` 匹配小写字母、数字和下划线正则。
- `sha256` 必须是长度为 64 的小写十六进制字符串。

这意味着它不验证 `INDUSTRY_KEY`、`INDUSTRY_NAME`、`FIELDS` 等 Python 常量，而是验证包清单元数据是否正确。

`input-schema.schema.json` 的主要职责：

- 顶层类型为数组。
- 每项必须含 `key`、`label`、`type`。
- `type` 匹配 `NUMBER` / `TEXT` / `BOOLEAN` / `BOOL` / `REF:<表>` / `LIST:<表>`。
- 可选参数包括 `optional`、`itemLabel`、`minItems`、`min`、`max`。

需要注意的是，Python 层的 `InputField` 还额外支持 `minItems`，而 schema 中对 `minItems` 的定义没有强制下限，这与 JSON Schema 的通用整数约束一致。静态校验还会提示 LIST 字段建议填写 `itemLabel`，但这只是提示信息，不是致命错误。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json:1-52](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/manifest.schema.json#L1-L52)
- [tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json:1-41](file://tools/plugin-sdk/bcm_plugin_sdk/schemas/input-schema.schema.json#L1-L41)

## 架构总览

```mermaid
sequenceDiagram
    participant Dev as "开发者"
    participant CLI as "__main__.py"
    participant Validate as "validate.py"
    participant Run as "runner.py"
    participant Runtime as "_runtime/api.py"
    participant Plugin as "plugin.py"

    Dev->>CLI: "python -m bcm_plugin_sdk check plugin.py"
    CLI->>Validate: main()
    Validate->>Validate: AST 解析
    Validate->>Validate: 导入白名单与常量校验
    Validate-->>Dev: 输出 ✓ 或 ✗

    Dev->>CLI: "python -m bcm_plugin_sdk run contract.py"
    CLI->>Run: main()
    Run->>Validate: validate_file()
    Run->>Plugin: 加载模块
    Run->>Runtime: 注入 ContractContext / IndustryContext / Effect
    Run->>Plugin: check(ctx)
    Run->>Plugin: apply(ctx)
    Plugin-->>Run: Effect 列表
    Run-->>Dev: 输出校验结果与模拟落账值
```

**图表来源**
- [tools/plugin-sdk/bcm_plugin_sdk/__main__.py:7-18](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L7-L18)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:230-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L230-L425)
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py:72-122](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L72-L122)
- [tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py:1-45](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L1-L45)

## 详细组件分析

### 字段校验流程

```mermaid
flowchart TD
    Start(["校验开始"]) --> Parse["解析插件源码"]
    Parse --> Syntax{"语法正确?"}
    Syntax -->|"否"| SyntaxError["报告语法错误"]
    Syntax -->|"是"| Scan["扫描导入、常量、函数"]
    Scan --> Kind{"检测到 CONTRACT_KEY 或 INDUSTRY_KEY"}
    Kind -->|都没有| Missing["既不是合同插件也不是产业插件"]
    Kind -->|合同| ContractCheck["校验合同常量、角色、输入项"]
    Kind -->|产业| IndustryCheck["校验产业常量、FIELDS"]
    ContractCheck --> Errors["汇总问题列表"]
    IndustryCheck --> FieldTypes["建立字段键到类型的映射"]
    FieldTypes --> IndustryErrors["校验 name、table、type、formula"]
    IndustryErrors --> TimerCheck["校验财年定时器"]
    TimerCheck --> Errors
    Errors --> Exit(["返回错误列表"])
```

**图表来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:230-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L230-L425)

### 时序校验

`validate_source` 的典型调用链：

1. 使用 AST 解析源码。
2. 按语句节点扫描导入。
3. 按名称扫描 forbidden call、forbidden attribute、forbidden sdk import。
4. 提取顶层常量映射。
5. 根据是否存在 `CONTRACT_KEY` 或 `INDUSTRY_KEY` 分支。
6. 对 `INDUSTRY_KEY` 分支构建 key → type 映射。
7. 依次校验 key、name、table、type、formula。
8. 对每个字段调用定时器问题判定函数。
9. 返回聚合后的问题列表。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:230-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L230-L425)

### 合同插件示例对比

采购合同示例演示了以下模式：

- `CONTRACT_KEY` 和 `CONTRACT_NAME`。
- `PARTY_ROLES` 中使用 `party_role`，其中一个角色标记为 optional。
- `INPUT_SCHEMA` 中使用 `number_field`、`list_field`、`ref_field`。
- `check(ctx)` 用 `ctx.input_number`、`ctx.company_field`、`ctx.input_list`、`ctx.item` 做前置校验。
- `apply(ctx)` 返回 `Effect.sub` 和 `Effect.add`，体现落账效果分离。

这组示例可作为产业插件的参照：产业插件不返回 Effect，而是在引擎公式或定时器阶段计算字段值；它仍需保证 `INDUSTRY_KEY`、`INDUSTRY_NAME`、`FIELDS` 齐全。

**本节来源**
- [tools/plugin-sdk/examples/contract_purchase.py:1-63](file://tools/plugin-sdk/examples/contract_purchase.py#L1-L63)
- [tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py:47-150](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L47-L150)

### 区域字段与城市节点的关系

区域字段的值按区域存储。当公司记录的“所在区域”包含某个区域名时，合同可通过修改操作影响该区域字段的当前值。SDK 中的注释说明了区域字段的字段结构：`key`、`name`、`type`、`default`、`formula`、`visible` 以及一组定时器字段。

QGIS 城市节点本身不直接出现在 `RegionFieldSpec` 中；映射发生在导入和数据建模阶段。区域字段的 SDK 职责是把“城市→区域值”的数据流抽象为可按区域计量的数值、文本、布尔或日期字段，并把定时器行为统一到 `timerEnabled`、`timerTrigger`、`timerOp`、`timerValue`、`timerValueField`。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/regions.py:1-27](file://tools/plugin-sdk/bcm_plugin_sdk/regions.py#L1-L27)

## 依赖关系分析

```mermaid
graph LR
    Init["bcm_plugin_sdk/__init__.py"] --> Schema["schema.py"]
    Init --> Regions["regions.py"]
    Init --> RuntimeAPI["_runtime/api.py"]
    Init --> Validate["validate.py"]
    Main["__main__.py"] --> Validate
    Main --> Runner["runner.py"]
    Runner --> RuntimeAPI
    Runner --> Validate
    Templates["industry_template.py"] --> Init
    Examples["examples/*.py"] --> Init
    Schemas["schemas/*.json"] --> CLI["命令行校验输入结构"]
```

**图表来源**
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py:38-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L38-L97)
- [tools/plugin-sdk/bcm_plugin_sdk/__main__.py:7-18](file://tools/plugin-sdk/bcm_plugin_sdk/__main__.py#L7-L18)
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py:36-45](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L36-L45)
- [tools/plugin-sdk/templates/industry_template.py:8-15](file://tools/plugin-sdk/templates/industry_template.py#L8-L15)
- [tools/plugin-sdk/examples/contract_purchase.py:7-27](file://tools/plugin-sdk/examples/contract_purchase.py#L7-L27)

关键耦合点：

- `schema.py` 不被 `validate.py` 直接调用导出函数，而是通过 `_BUILDERS` 动态取得同名构造器进行 AST 求值，从而避免把 SDK 运行时能力当作普通 import 绑定。
- `runner.py` 先调用 `validate_file`，失败后立即抛出本地试跑异常，不再执行插件逻辑。
- `_runtime/api.py` 暴露 `Effect`、`ContractContext`、`IndustryContext`，是插件在引擎中可使用的最小上下文边界。
- `schemas/*.json` 是 JSON Schema 描述文件，主要面向包清单和输入结构的校验工具链，不是 Python AST 校验逻辑。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:82-100](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L82-L100)
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py:100-122](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L100-L122)
- [tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py:1-20](file://tools/plugin-sdk/bcm_plugin_sdk/_runtime/api.py#L1-L20)

## 性能与运行期边界

### 静态校验的性能特点

`validate_source` 是一次性 AST 遍历，不涉及数据库和网络请求。主要开销集中在：

- 源码解析。
- 树节点遍历。
- 常量求值。
- 字段键去重与类型映射构建。

对于典型插件文件，这个成本很低，适合放进编辑器校验、CI 检查和批量 `check --all`。

### 运行期边界

SDK 的设计目标是：

- 插件拿到类型提示，但不依赖 `schema.py`、`regions.py`、`validate.py`、`runner.py` 的内部路径。
- 运行期只接受 `__init__.py` 中显式导出的名字。
- `Effect`、`ContractContext`、`IndustryContext` 由 `_runtime/api.py` 实现。
- 表单类型由 `InputSchema`、`PartyRoles` 及对应的构造函数生成普通 Python 数据结构。

此外，`validator` 使用导入白名单和 forbidden 名称集合来降低任意代码执行风险。它不是完整沙箱，但可以避免把危险模块、内置替换方法、内部调试函数引入插件。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:25-77](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L25-L77)
- [tools/plugin-sdk/bcm_plugin_sdk/__init__.py:86-97](file://tools/plugin-sdk/bcm_plugin_sdk/__init__.py#L86-L97)

## 故障排查

### 字段 key 冲突

- 现象：报错形如「字段 key 重复」。
- 定位位置：产业插件 `FIELDS` 遍历中维护的 `keys` 集合。
- 处理方法：找出同一条 `FIELDS` 中重复的 `key`，改为更明确的业务名称。
- 关联规则：这是针对 `FIELDS` 的独立检查；`INPUT_SCHEMA` 中重复 key 会报「输入项 key 重复」。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:356-380](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L356-L380)

### type 未注册

- 现象：`FORMULA`、`STRING`、`OBJECT` 等不在允许集合内的类型报错。
- 合同输入字段允许：`NUMBER`、`TEXT`、`BOOLEAN`、`BOOL`，以及 `REF:<表>`、`LIST:<表>`。
- 产业字段允许：`NUMBER`、`TEXT`、`BOOL`、`BOOLEAN`、`REF`、`DATE`、`DICT`、`LIST`。
- 处理方法：把非法 type 改为 SDK 支持的字符串；`REF` / `LIST` 需要写成 `REF:<合法表名>` 或 `LIST:<合法表名>`。
- 注意：`FieldName` 的表名正则要求表键以字母开头，只能包含小写字母、数字和下划线。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:60-75](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L60-L75)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:173-197](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L173-L197)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:368-374](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L368-L374)

### label 缺失

- 现象：提示 `INPUT_SCHEMA[*].label 不能为空` 或 `FIELD` 标签缺失。
- 定位位置：`_check_field` 与产业字段 name 检查。
- 处理方法：给 `key` 补齐中文 `label` 或 `name`。
- 区分说明：合同输入字段检查的是 `label`，产业字段检查的是 `name`；二者都要有中文名，但字段名不同。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:173-197](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L173-L197)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:360-370](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L360-L370)

### formula 引用非法字段

- 现象：出现定时器引用未定义字段、引用自身、或引用字段类型不一致。
- 原因：
  - 字段未在全局 `FIELDS` 键映射中注册。
  - `timerValueField` 等于目标字段 key。
  - `timerValueField` 类型与目标字段类型不一致。
  - ADD / SUB 只适用于 NUMBER、DICT、LIST。
  - 定时器同时配置了 `formula`。
- 处理方法：
  1. 确认 `timerValueField` 指向真实存在的 `FIELDS` 项。
  2. 不要让定时器字段引用自己。
  3. 对齐引用字段和目标字段类型。
  4. 如果是 NUMBER、DICT、LIST 以外的字段，不能使用 ADD/SUB。
  5. 不要在启用定时器时写 `formula`。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:201-231](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L201-L231)
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:376-386](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L376-L386)

### `python -m bcm_plugin_sdk check` 输出示例

典型通过输出：

```text
✓ plugins/industry_manufacture.py
```

典型失败输出：

```text
✗ plugins/industry_bad.py
    - FIELDS[1] 只有 NUMBER 字段可以写 formula
    - 启用了财年定时器但未配置 timerOp
    - 财年定时器引用了未定义的字段：missing_key
```

失败时退出码为 1；全部通过时退出码为 0。若未传任何位置参数或传入 `-h` / `--help`，命令会打印使用方法并退出。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/validate.py:388-425](file://tools/plugin-sdk/bcm_plugin_sdk/validate.py#L388-L425)

### runner 与 check 的差异

| 场景 | check | run |
|---|---|---|
| 主要目的 | 静态校验 | 本地试跑 |
| 是否执行插件函数 | 否 | 执行 `check` 和 `apply` |
| 是否需要 Django | 否 | 否，使用本地模拟 |
| 是否读文件系统 | 否，除非 `validate_file` | 是，读取插件和用例 |
| 是否输出 Effect 模拟结果 | 否 | 是 |
| 推荐首次调试方式 | 改字段定义 | 加案例 JSON 后运行 |

如果 `run` 失败，应先回退到 `check` 看静态问题；如果 `check` 通过但 `run` 失败，通常要检查 `check` / `apply` 签名、参与方、输入值和 mock data。

**本节来源**
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py:1-36](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L1-L36)
- [tools/plugin-sdk/bcm_plugin_sdk/runner.py:100-122](file://tools/plugin-sdk/bcm_plugin_sdk/runner.py#L100-L122)

## 结论

编写产业插件时，最稳妥的方式是：

1. 用 `INDUSTRY_KEY`、`INDUSTRY_NAME`、`FIELDS` 声明最小产业类型。
2. 字段 `table` 限定为 `entity` 或 `finance`。
3. 字段 `key` 全局唯一，`name` 不为空。
4. 只有 `NUMBER` 字段写 `formula`。
5. 使用 `industry_*_field` 或 `industry_field` 获得更可靠的构造器和类型提示。
6. 区域字段通过 `RegionFieldSpec` 与 `region_field`、`region_fields_document` 组装成 `region-fields.json`。
7. 先用 `python -m bcm_plugin_sdk check` 排除静态问题。
8. 用 `TYPE_CHECKING` 导入 SDK 类型，避免把开发工具链带上运行期。
9. 用 `manifest.schema.json` 校验包清单，用 `input-schema.schema.json` 校验合同输入项结构。

这样可以在编辑期、打包期和运行期分别获得清晰的反馈，减少字段冲突、类型非法和定时器配置错误带来的调试成本。