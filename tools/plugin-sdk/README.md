# bcm-plugin-sdk —— 比赛包插件开发工具包

给**合同插件 / 产业插件**用的类型提示与开发辅助：`ctx` 补全、参数说明、`INPUT_SCHEMA` /
`PARTY_ROLES` / `FIELDS` 构造函数、插件源码静态校验。

> 只影响编辑器和开发期校验；插件运行时仍由引擎注入 `ctx` / `Effect`。

## 安装

```powershell
# 与后端同一个 Python 环境（部署脚本也会自动装）
uv pip install --python .venv\Scripts\python.exe -e tools/plugin-sdk
```

仓库根目录已带 `.vscode/settings.json` / `pyrightconfig.json`（`extraPaths` 指向
`tools/plugin-sdk`），VS Code 重新加载窗口即可识别。

## 1. 用构造函数写常量（推荐）

```python
from __future__ import annotations
from typing import TYPE_CHECKING

from bcm_plugin_sdk import (
    InputSchema, PartyRoles, number_field, list_field, party_role,
)

if TYPE_CHECKING:
    from bcm_plugin_sdk import ContractContext, Effect

CONTRACT_KEY = "purchase"
CONTRACT_NAME = "采购合同"

PARTY_ROLES: PartyRoles = [
    party_role("buyer", "买方"),
    party_role("seller", "卖方"),
    party_role("bank", "银行", optional=True),
]

INPUT_SCHEMA: InputSchema = [
    number_field("quantity", "数量", min=1),
    number_field("unitPrice", "单价", min=0),
    list_field(
        "materials", "原料清单", table="materials", item_label="原料", optional=True,
    ),
]


def check(ctx: ContractContext) -> list[str]:
    problems: list[str] = []
    total = ctx.input_number("quantity") * ctx.input_number("unitPrice")
    if ctx.company_field("buyer", "cash", 0) < total:
        problems.append("买方资金不足")
    return problems


def apply(ctx: ContractContext) -> list[Effect]:
    total = ctx.input_number("quantity") * ctx.input_number("unitPrice")
    return [
        Effect.sub("buyer", "cash", total),
        Effect.add("seller", "cash", total),
    ]
```

### 构造函数一览

| 函数 | 用途 | 关键参数 |
| --- | --- | --- |
| `number_field(key, label, min=None, max=None, optional=False)` | 数值输入（NUMBER） | `min/max` |
| `text_field(key, label, optional=False)` | 文本输入（TEXT） | — |
| `bool_field(key, label, optional=False)` | 开关（BOOLEAN） | — |
| `ref_field(key, label, table, optional=False)` | 单选下拉（REF:\<表\>） | 合同存 `{id, name}`；插件收到 `{id, name, data}` |
| `list_field(key, label, table, item_label, optional=False)` | 多选（LIST:\<表\>，每行固定带数量） | 插件收到有序的 `{id, name, quantity, data}` 行列表 |
| `party_role(role, label, optional=False)` | 参与方角色 | `role` 是 `ctx.party()` / `Effect` 的键 |
| `industry_number_field(key, name, table='entity', default=0, group='', timer_enabled=False, timer_trigger='FY_START', timer_op='', timer_value=None, timer_value_field='')` | **产业**数值字段 | 写 `FIELDS` 用，等价 `industry_field(..., 'NUMBER', ...)` |
| `industry_text_field(key, name, table='entity', default='', …)` | **产业**文本字段 | 写 `FIELDS` 用 |
| `industry_bool_field(key, name, table='entity', default=False, …)` | **产业**开关字段 | 写 `FIELDS` 用 |
| `industry_dict_field(key, name, table='entity', default=None, …)` | **产业**字典字段（DICT） | 值是 JSON 对象；效果 ADD 同名键数值相加、SUB 逐键减数值 |
| `industry_list_field(key, name, table='entity', default=None, …)` | **产业**列表字段（LIST） | 值是 JSON 数组；效果 ADD 并集去重、SUB 移除值 |
| `industry_field(key, name, type='NUMBER', table='entity', default=None, formula='', group='', timer_enabled=False, timer_trigger='FY_START', timer_op='', timer_value=None, timer_value_field='')` | 产业字段（通用） | 参数均可按顺序位置传；`formula` 非空即由引擎实时重算 |

> 财年定时器字段：`timer_trigger` 取 `FY_START` / `FY_END`，`timer_op` 取 `SET` / `ADD` / `SUB`，
> `timer_value` 是固定值（类型须与字段一致；`ADD` / `SUB` 还支持 `DICT` / `LIST` 的合并/移除语义）。
> `timer_value_field` 可引用本产业插件 `FIELDS` 内的**其他公司字段** key（非空时优先于固定值，类型须一致）；
> timer 操作只在财年开始或结束时执行；`formula` 字段实时重算，不能同时配置定时器。
> 只提供 `timer_op` / `timer_value` / `timer_value_field` 会自动启用定时器；旧的仅 `timer_enabled` 配置不会重算，校验会提示。
> 同一财年边界内所有定时器读取执行前的值快照；被引用财务字段 `FY_START` 读上一财年、`FY_END` 读当前财年。

> **别混用两套构造器**：
> - 合同的 `number_field/text_field/bool_field/ref_field/list_field` 返回 `InputField`，只能放 `INPUT_SCHEMA`；
> - 产业的 `industry_*_field` / `industry_field` 返回 `IndustryFieldSpec`，只能放 `FIELDS`；
> - 把 `bool_field(...)` 塞进 `FIELDS`，Pylance 会报
>   `list[IndustryFieldSpec | InputField] 不可分配给 list[IndustryFieldSpec]`。

### 数据模型输入（REF/LIST）

- `REF:<表>`：单选、不带数量。合同保存 `{id, name}`；插件里 `ctx.input(key)` 得到
  `{id, name, data}`（`data` 是当前条目的原始字段）。
- `LIST:<表>`：多选、每行固定带数量。合同按录入顺序保存 `[{id, name, quantity}]`；
  插件里 `ctx.input_list(key)` 按同一顺序得到 `{id, name, quantity, data}` 列表，自行遍历聚合。
  不再有行内自定义字段，也没有自动汇总常量。
- 表键可以是数据建模中的任意动态类型，或内置数据源（`cities` / `companies` / `regions` / `map_nodes`）。
  其中 `regions` 仅用于 REF/LIST 输入项（`ctx.item('regions')` / `ctx.items('regions')` 不支持）。
  数据不随合同保存，每次 check/apply 按当前数据模型补齐 `data`。

> 旧版的 `fields` / `list_sub_field` / 名称字符串输入形状已移除，不保留兼容层；旧合同数据需按新结构重新提交。

### 区域字段定义（`region-fields.json`）

```python
from bcm_plugin_sdk import (
    region_field, region_fields_document,
)

doc = region_fields_document([
    region_field("market_capacity", "市场容量", "NUMBER", default=100,
                 timer_enabled=True, timer_trigger="FY_START", timer_op="SET", timer_value=100),
    region_field("level", "等级", "TEXT", default="二线"),
    region_field("copied_capacity", "复制容量", "NUMBER", timer_enabled=True,
                 timer_trigger="FY_START", timer_op="SET",
                 timer_value_field="market_capacity"),
    region_field("double_capacity", "双倍容量", "NUMBER", formula="market_capacity * 2"),
    region_field("secret_index", "内部指标", "NUMBER", default=5, visible=False),
])
# json.dump(doc, open("region-fields.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
```

- `type` 只能是 `NUMBER | TEXT | BOOL | DATE`；
- `formula`（可选，仅 `NUMBER`）：由引擎按同区域其它区域字段重算，引用写字段 key；
- `visible=False` 写 `"visible": false`（不在区域总览「区域数据」展示），默认不写 = 展示；
- `timer_enabled` / `timer_trigger` / `timer_op` / `timer_value`（可选）：财年定时器；区域字段值按区域×财年存储，
  开新财年时先带入上一财年（首个财年取无财年历史行）的值并重算公式，再执行 `FY_START` 定时器（写新财年行）；
  `FY_END` 写入当前财年行。`SET` 支持所有类型，`ADD`/`SUB` 仅支持 `NUMBER`；
  公式字段不能同时配置定时器；只提供 `timer_op` / `timer_value` / `timer_value_field` 会自动启用定时器；
  旧的仅 `timer_enabled` 配置不会执行，导入/校验会提示。
- `timer_value_field`（可选）：引用同区域其他区域字段 key，非空时优先于 `timer_value`，字段类型须一致且不能引用自身；
  同一财年边界内读取执行前的区域值快照。
- 合同修改该区域字段时校验公司归属该区域（`Company.region` 外键 ∪ `location` 多值），且目标字段不能是公式字段；
  效果里 `region` 可传区域名或区域 ID。

`table` 可以使用默认类型键，也可以使用「数据建模」中创建的任意动态类型键
（小写字母/数字/下划线，如 `materials`、`parts` 或 `custom_ore`）：

```
materials parts products map_nodes cities vehicles companies regions
fuels tech_nodes infrastructures warehouses production_lines
```

动态类型键由比赛的数据建模定义决定，静态校验只检查格式，运行时按当前比赛校验。

## 2. 静态校验插件源码

不用起 Django、不用导入插件：

```powershell
python -m bcm_plugin_sdk check plugins/contract_purchase.py
python -m bcm_plugin_sdk check --all plugins/
```

会检查：

- 语法、运行时 import 白名单（仅允许 `__future__`、`typing`（只能用 from 导入白名单类型）、`json`、`math`、`random`、`datetime`、`decimal`、`itertools`、`functools`、`collections`、`re`、`hashlib`、`bisect`、`heapq`、`array`、`numbers`、`abc`、`bcm_plugin_sdk`（禁止导入 `runner`/`validate` 等开发接口））；禁止 `eval/exec/open/getattr/__dunder__`
  等调用/属性访问；
- 合同插件必须有的常量/函数：`CONTRACT_KEY/NAME/PARTY_ROLES/INPUT_SCHEMA` + `check(ctx)/apply(ctx)`；
- 产业插件必须有的 `INDUSTRY_KEY/NAME/FIELDS`；
- 角色重复、输入项 key 重复、`type` 是否合法、REF/LIST 数据表键格式是否合法；
- 产业 `FIELDS`：字段 key 重复、`name`/`table`/`type` 合法性（`NUMBER/TEXT/BOOL/REF/DATE/DICT/LIST`）、仅 `NUMBER` 可写 `formula`、财年定时器的操作/值类型/引用字段一致性校验；
- `check/apply` 必须只有一个 `ctx` 参数。

也可以在代码里调用：

```python
from bcm_plugin_sdk.validate import validate_source, validate_file
problems = validate_file(Path("plugins/contract_x.py"))
```

`validate`、`runner`、`__main__` 是开发工具模块，不属于插件运行时 API；不要写进比赛包插件。

### 本地试跑合同插件（`run`，不需要后端/数据库）

静态校验只能查写法；要验证 `check(ctx)` 的拦截结果、`apply(ctx)` 产出的效果以及**落账后字段会变成什么**，用本地试跑：

```powershell
python -m bcm_plugin_sdk run plugins/contract_x.py --case case.json
python -m bcm_plugin_sdk run plugins/contract_x.py --case case.json --json
python -m bcm_plugin_sdk run plugins/contract_x.py --strict
```

用例 JSON（单个对象，或 `{"cases": [...]}` 批量）：

```json
{
  "name": "库存充足",
  "parties": {
    "buyer": {"company": "买方公司", "fields": {"cash": 1000}},
    "seller": {"company": "卖方公司", "fields": {"原料库存": {"铁": 10}}}
  },
  "inputs": {
    "原料清单": [{"id": 1, "name": "铁", "quantity": 5}],
    "地点": {"id": 2, "name": "松平"}
  },
  "field_types": {"原料库存": "DICT", "cash": "NUMBER"},
  "industries": {"seller": "manufacturer"},
  "items": {"materials": {"铁": {"price": 10}}},
  "links": {"parts": {"齿轮": [{"relation": "parts.materials", "direction": "out",
    "attrs": {"ratio": 2}, "type": "materials", "name": "铁",
    "data": {"price": 10}}]}}
}
```

- 每个参与方在 `parties.<role>.fields` 里给模拟数据初值；也可写 `parties` 数组 `[{role, company, fields}]`；兼容顶层 `fields`，同名字段顶层覆盖参与方内值；
- 输出按参与方列出字段初值和字段终值，再列 `check` 问题、`apply` 效果与 `before → after`；会按 `field_types` 校验效果值与目标字段类型：
  `NUMBER` 字段按服务端口径校验写入类型，`DICT`/`LIST` 字段的 `ADD`/`SUB` 增减值必须分别是对象/数组，
  其他标量字段不允许 `ADD`/`SUB`；没有声明字段类型的 `ADD`/`SUB` 会给出警告；
- REF/LIST 输入使用合同保存形状；本地没有比赛数据库，插件读到的 `data` 可由输入显式提供，
  也可由 `items[表键][name]` 自动补入（都没有时为空字典）；
- 试跑前会做「提交前校验」：参与方角色/公司、必填输入项、数值上下限、REF/LIST 输入结构
  （id/quantity 等）；与正式提交一样，缺必选参与方或必填输入会报错；
- 依赖基础数据的 `REF`/`LIST` 引用存在性本地无法校验，结果里会用「说明」标出，正式提交时仍会检查；
- `items` / `links` / `basedata` / `material_prices` / `node_regions` / `node_cities` / `region_fields` 分别对应 `ctx.item(s)`、`ctx.links`、`ctx.basedata`、`ctx.price`、`ctx.node_region`、`ctx.node_city` 和区域字段效果；
- 落账模拟不写库、不跑公式；
- 试跑会执行插件里的 Python 代码，请只对可信插件运行；`--strict`：check 未通过或出现警告时返回非 0，插件执行错误/提交前校验失败始终返回非 0；不传 `--case` 时按 `INPUT_SCHEMA` 自动造占位输入，只适合冒烟；
- 产业插件仍是静态校验（`check`）；本地跑只支持合同插件的 `check/apply`。

要**作用于整个比赛包**（结构校验 + 全部合同插件按用例试跑），用 package-tools 的 `test`：

```powershell
python tools/package-tools/package_tools.py test my_package --case cases.json
```

用例项多一个 `"contract": "<合同插件 key>"` 字段；详见
[tools/package-tools/README.md](../package-tools/README.md) 的「test：整包本地试跑」。

## 3. 示例

| 文件 | 内容 |
| --- | --- |
| [examples/contract_purchase.py](examples/contract_purchase.py) | 清单 + 价格 + Effect 完整合同 |
| [examples/case_contract_purchase.json](examples/case_contract_purchase.json) | 上面采购合同对应的本地试跑用例 |
| [examples/contract_inventory_check.py](examples/contract_inventory_check.py) | 字典库存校验 + 扣减示例（check 报告不足，apply 扣减 `raw_stock` 字典） |
| [examples/case_inventory_check.json](examples/case_inventory_check.json) | 库存充足 / 不足两个本地试跑用例 |
| [examples/industry_manufacture.py](examples/industry_manufacture.py) | 产业字段、公式、财年定时器配置 |

## 4. 类型/补全能力

- `ContractContext`：完整上下文 API；`IndustryContext`：当前产业字段读取（`field()`），均内置运行时副本与真实签名一致；
- `Effect`：构造参数 + `add / sub / set` 简写；
- `TableName` / `FieldType`：`str` 类型别名（表名/类型不再限定字面量，动态类型键由数据建模决定）；
- `InputField` / `PartyRole` / `IndustryFieldSpec`：required 键必填、可选键 `NotRequired`，写错键会报。

## 5. 运行时说明

- 构造函数（`number_field` 等）只返回 dict/list，**可以在插件运行时 import**；部署脚本会把
  `tools/plugin-sdk` 装进服务器 venv，因此插件可以使用这些构造函数和 ctx 类型；
  `validate` / `runner` 开发工具不会被运行时插件允许导入；
- `Effect` 仍由引擎注入，**不要**在运行时 import `Effect`（放在 `TYPE_CHECKING` 里即可）；
- `ctx` 参数注解写成 `ContractContext` / `IndustryContext` 才有补全。
- 模块白名单和 AST 扫描不是完整沙箱；插件仍以 BCM 进程权限执行，请只运行可信来源的插件。

## 6. 常见问题

| 现象 | 处理 |
| --- | --- |
| Pylance 报 `无法解析导入 "bcm_plugin_sdk"` | 重新加载窗口；确认解释器是 `.venv`；或 `uv pip install -e tools/plugin-sdk`；仓库已配 `extraPaths` |
| `ctx.` 没有补全 | 给 `check/apply` 的 `ctx` 加 `ContractContext` 注解；确认 `TYPE_CHECKING` 导入 |
| `python -m bcm_plugin_sdk check` 报找不到模块 | 用项目 `.venv` 的 python 执行，或先安装 SDK |
| 运行时 `ModuleNotFoundError: bcm_plugin_sdk` | 插件在运行时 import 了 SDK，但服务器没装；部署脚本会自动装，手动环境执行上面的安装命令 |
| 构造函数报参数错误 | 看编辑器提示；`table` 只能用合法表名，`min/max` 是数字 |

## 维护

运行时 `plugins_runtime/api.py` 变化后：

```powershell
python tools/plugin-sdk/sync_runtime.py
python tools/plugin-sdk/check_sync.py
```

`check_sync.py` 还会校验 SDK、package-tools、服务端三处的模块白名单/禁用名称/禁用属性是否一致。
