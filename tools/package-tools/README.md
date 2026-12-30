# 比赛包工程工具

用于**创建、校验、打包**比赛包工程。不需要启动 Django，装好 `pyyaml` 即可
（项目 `.venv` 里已有）；`test` 整包试跑还会自动使用仓库里的 `tools/plugin-sdk`
（或已安装的 `bcm-plugin-sdk`）。

```bash
# 1) 创建工程脚手架（manifest + 示例合同/产业插件 + 示例 JSON 配置）
python tools/package-tools/package_tools.py init my_package

cd my_package
# 2) 校验（目录；直接传路径等价于 check）
python ../package-tools/package_tools.py check .
python ../package-tools/package_tools.py .

# 3) 重算 sha256 并打包 zip
python ../package-tools/package_tools.py build . --out ../my_package.zip

# 4) 校验最终 zip（含 zip-slip 检查）
python ../package-tools/package_tools.py check ../my_package.zip

# 5) 整包试跑：结构校验 + 按用例执行全部合同插件 check/apply（不写库）
python ../package-tools/package_tools.py test . --case cases.json
```

## init 生成的结构

```
my_package/
├── manifest.yaml
├── plugins/
│   ├── contract_example.py     # 合同插件模板（可复制多份改 key）
│   └── industry_example.py     # 产业插件模板
├── dashboard.json              # 仪表盘布局（可选，init 会生成示例）
├── region-fields.json          # 区域字段定义（可选，init 会生成示例）
├── .vscode/settings.json        # 让编辑器解析 bcm_plugin_sdk（不进 zip）
├── pyrightconfig.json           # pyright/Pylance 配置（不进 zip）
└── README.md
```

模板使用 [tools/plugin-sdk](../plugin-sdk/README.md) 的构造函数
（`number_field` / `party_role` / `industry_field` 等）写 `INPUT_SCHEMA`、`PARTY_ROLES`、`FIELDS`；部署脚本会把它装进服务器 venv，因此插件运行时也能 import。

写完后可用 SDK 单独校验插件源码：

```bash
python -m bcm_plugin_sdk check --all plugins/
```

## check 校验什么

**manifest**

- `packageVersion` 存在；
- `plugins` 每项含 `file/kind/key/sha256`，`kind ∈ CONTRACT/INDUSTRY`，`key` 不重复；
- `file` / `dashboard` / `regionFields` 必须是包内相对路径，绝对路径或 `../` 越界会被拒绝；
- 未列入 manifest 的 `plugins/*.py` 给出警告（导入不会生效）。

**插件源码**

- AST 扫描：运行时 import 只允许安全模块白名单（`__future__/typing/json/math/random/datetime/decimal/itertools/functools/collections/re/hashlib/bisect/heapq/array/numbers/abc/bcm_plugin_sdk`）；
  `typing` 仅允许 from 导入白名单类型，`bcm_plugin_sdk` 禁止导入 runner/validate 等开发接口；
  禁止调用 `eval/exec/open/getattr/__import__…`；禁止 `__dunder__` 属性访问；
- 合同插件必须有 `CONTRACT_KEY / CONTRACT_NAME / PARTY_ROLES / INPUT_SCHEMA /
  check(ctx) / apply(ctx)`；
- 产业插件必须有 `INDUSTRY_KEY / INDUSTRY_NAME / FIELDS`；
- 产业字段财年定时器：启用时必须有合法 `timerTrigger/timerOp` 及 `timerValue` 或 `timerValueField`；
  引用字段必须在本插件 `FIELDS` 内、类型一致且不能引用自身，不能与公式同字段；
- 常量里的 key 必须与 manifest 一致；
- 参与方角色不重复；输入项 key 不重复、`type` 合法（`NUMBER/TEXT/BOOLEAN/REF:* /LIST:*`）、
  REF/LIST 表键格式合法；LIST 不再有自定义行字段。

**已移除的表格**

- 包内不再生成或校验 `industries.xlsx`、`contracts.xlsx`；旧包带回这些文件时导入器不读取；
- 可选 `dashboard.json` / `region-fields.json` 必须是合法 JSON。

**dashboard.json（可选）**

- `components[]`：`type ∈ number/gauge/table/text`，`title` 非空；
- 非 text 组件必须有 `bind.table(entity|finance)`、`bind.fieldKey`。按公司读取最新值，`bind.aggregate` 缺省为 `latest`，兼容旧包的 `sum` 和 `average`；
- `industries.<产业key>.components` 的 key 必须对应 INDUSTRY 插件。

**region-fields.json（可选）**

- `fields[]` 的 `key` 只能是字母/数字/下划线，`name` 非空，`type ∈ NUMBER/TEXT/BOOL/DATE`；
  可选 `visible`（布尔）控制是否在区域总览展示，`formula` 仅 `NUMBER` 可写，并校验公式语法、引用字段存在与循环引用；
  可选财年定时器 `timerEnabled/timerTrigger/timerOp/timerValue/timerValueField`（启用时必须有合法操作及固定值或引用字段，
  引用字段必须是同文件内其它字段且类型一致，不能与公式同字段；区域字段值按区域×财年存储，定时器写入触发所在财年行）；

> `check` 目前只校验 `manifest.yaml` 存在 `packageVersion`，未校验主版本为 1（导入器会校验）；以导入结果为准。

**zip**

- 解压前检查路径穿越（`../`、绝对路径）后再校验。

退出码：`0` 通过；`1` 有错误；`2` 缺少依赖。

## test：整包本地试跑

`test` 先跑一遍完整 `check`（manifest/插件/dashboard/region-fields/zip-slip），
通过后对 manifest 里的**全部合同插件**用本地 SDK 执行 `check(ctx)` / `apply(ctx)`，
并用落账算子模拟每个字段的 `before → after`（不写数据库、不跑公式）；产业插件只做静态校验。

```bash
python tools/package-tools/package_tools.py test my_package --case cases.json
python tools/package-tools/package_tools.py test my_package.zip --case cases.json --strict
```

用例文件格式（`--case`）：

```json
{
  "cases": [
    {
      "contract": "inventory_check_demo",
      "name": "库存充足",
      "parties": {
        "buyer": {"company": "买方公司", "fields": {"cash": 1000}},
        "seller": {"company": "卖方公司", "fields": {"原料库存": {"铁": 10}}}
      },
      "inputs": {"原料清单": [{"id": 1, "name": "铁", "quantity": 5}]},
      "field_types": {"原料库存": "DICT"}
    }
  ]
}
```

- `contract` = manifest 里合同插件的 `key`；也可以写成 `{"inventory_check_demo": [用例...]}` 的分组对象；
- 每个参与方在 `parties.<role>.fields` 里给模拟数据初值；也支持 `parties` 数组和顶层 `fields`；字段含义与 `python -m bcm_plugin_sdk run <plugin.py> --case ...` 相同；
  REF/LIST 输入的 `data` 可由输入显式提供，或由 `items[表键][name]` 自动补入；
- 输出按参与方列出字段初值与终值，并给出 `check`、`apply`、落账预览和各插件汇总；
- 试跑按 `field_types` 校验效果值与目标字段类型：`NUMBER` 字段禁止非数值写入，`DICT`/`LIST` 字段的
  `ADD`/`SUB` 值必须分别是对象/数组，其他标量字段不允许 `ADD`/`SUB`；未声明 `field_types` 的增减效果会给出警告；
- 每个用例先做「提交前校验」：参与方角色/公司、必填输入项、数值上下限、REF/LIST 输入结构；缺必选参与方或必填输入会直接失败；
  `REF`/`LIST` 的基础数据存在性本地无法校验，结果中会注明；
- 没有对应用例的合同插件会提示并跳过，`--strict` 下视为警告；
- 不传 `--case` 时只做结构/静态校验，不执行 check/apply；
- 退出码：结构错误、插件执行错误、用例指向未知插件、提交前校验未通过 → `1`；`--strict` 且存在 check 未通过/警告 → `1`。
- 试跑会执行插件里的 Python 代码，请只对可信来源的比赛包运行。

## build

1. 按当前文件重算 `manifest.yaml` 里的 `sha256`；
2. 跑一遍 `check`；
3. 通过后打包为 zip（含 manifest 与全部文件；`tests/` 本地测试用例和 `__pycache__` 不会打进 zip）。

> 导入系统会校验 sha256，所以**改完插件后必须重新 build**，否则导入会失败。

## 与插件 SDK 的关系

- 本工具负责**结构与格式**校验（不启动 Django）；
- [plugin-sdk](../plugin-sdk/README.md) 负责**编辑器类型提示**（`ctx` 方法、`Effect`、`INPUT_SCHEMA` 键补全）；
- 两者配合：写插件有补全，提交前用 `check` 卡住结构错误。
- 工坊「测试」页签生成的用例保存在 `tests/cases.json`，可直接用 `test my_package --case tests/cases.json` 复跑。

> 想用图形界面制作/编辑比赛包，见 [tools/package-studio](../package-studio/README.md)。
