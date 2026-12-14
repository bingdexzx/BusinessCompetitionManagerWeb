# BCM 比赛包工坊

Python/Tkinter 图形化制作比赛包，独立于 BCM 主系统：不连数据库，不依赖浏览器或后端服务。

- 界面：Tkinter 原生窗口；
- 工作区：直接读写本机比赛包目录，支持导入/导出 zip；
- 校验/打包：复用 `tools/package-tools`；
- 本地试跑：复用 `tools/plugin-sdk` 的 runner，不写数据库；
- 依赖：uv 管理（`pyproject.toml` + `uv.lock`）。

## 启动

双击 `start.bat`（Windows），或：

```bash
cd tools/package-studio
uv sync
uv run python app.py
```

直接运行 `uv run python app.py` 时，如果不是管理员，或进程完整性级别不够（被沙箱/受限终端拉起），
程序会自己弹 UAC 重新拉起；提权不成时窗口里也有「提权重启」按钮。

工坊会记住**上次打开的比赛包**（存在 `%APPDATA%\BCMPackageStudio\settings.json`），
下次启动自动打开；那个目录被删掉/不再是比赛包时就不自动打开，只提示选择目录。
用 `uv run python app.py --workspace <目录>` 可以覆盖这一行为。

`start.bat` 会：

1. 检查管理员权限，不是管理员时直接弹 UAC；
2. 检查完整性级别，低完整性（如从 DSH 沙箱启动）直接报错退出，提示改从资源管理器双击；
3. `uv sync`；
4. 启动原生窗口，不再打开浏览器、不需要 npm。

Linux/macOS：

```bash
uv sync
uv run python app.py
```

## 界面功能

| 标签页 | 能力 |
|---|---|
| 包信息 | manifest 表单、插件清单、哈希状态 |
| 插件 | 左侧插件列表，右侧 Python 编辑器；**可视化新建/编辑合同·产业插件**（填表生成代码）；保存/删除 |
| 测试 | **可视化新建/编辑测试用例并本地试跑**；字段初值按参与方填写，输入项按 `INPUT_SCHEMA` 生成；可只跑当前用例或整包运行 |
| 产业表 | 选 `industries.xlsx`（industries 与 fields 两个工作表），双击单元格编辑、增删行列；新建包不含 `contracts.xlsx` |
| 仪表盘 | **可视化**：页签（通用 + 产业）→ 组件列表 → 属性表单 → 预览；另有 JSON 源码子页签 |
| 区域字段 | **可视化**：字段列表 + 属性/条件表单 + 预览；另有 JSON 源码子页签 |
| 校验 / 打包 | 一键校验，`打包并另存为…` 生成 zip |

目录、zip 导入、打包保存都使用系统原生文件选择框。新建比赛包时先选上级目录、再输入文件夹名，
由工坊自己创建文件夹（不依赖系统对话框的「新建文件夹」）。

状态栏会显示「管理员 · 中完整性（可写用户目录）」这类权限信息：

| 状态栏 | 含义 | 能否新建文件夹 |
|---|---|---|
| 管理员 · 高完整性（管理员） | 完整提权 | 可以 |
| 管理员 · 中完整性（可写用户目录） | 正常情况 | 可以（受保护目录除外） |
| 管理员 · 低完整性（不能新建文件夹） | 进程被降权 | 不可以 |

> 只看「是否管理员」会误判：UAC 关闭时低完整性进程的 `IsUserAnAdmin()` 仍返回 True，
> 但创建文件夹会得到 `WinError 5 拒绝访问`。工坊现在同时检查完整性级别，
> 顶部「提权重启」按钮会重新以管理员身份拉起自己并打开当前比赛包。

### 低完整性的根因与修复

Windows 会按「可执行文件的完整性标签」压低进程级别。如果仓库目录被打上 Low 标签
（`S:AI(ML;OICI;NW;;;LW)`，例如被沙箱/受限终端设置过），目录里所有 exe 都会以低完整性启动，
这时**双击 start.bat 也一样是低完整性**。可在管理员 PowerShell 里修复：

```powershell
icacls "C:\Users\32394\Desktop\BusinessCompetitionManagerWeb" /setintegritylevel Medium /T /C
```

修复后重新打开工坊，状态栏应变成「中完整性」或「高完整性」。

如果写入目录仍被拒绝，点顶部「修复权限…」：会授予当前用户对该目录的完全控制，
并尝试把当前 python.exe 加入 Windows 受控文件夹访问允许列表。

## 目录

```
tools/package-studio/
├── app.py             # Tkinter 界面（主窗口 + 各页签）
├── core.py            # 工作区/插件/表格/校验/打包逻辑
├── editors.py         # 仪表盘 / 区域字段 可视化编辑器
├── test_ui.py         # 测试用例可视化编辑与本地试跑
├── plugin_builder.py  # 合同 / 产业插件 可视化创建器
├── pyproject.toml
├── uv.lock
├── start.bat
└── start.sh
```

## 可视化编辑器与创建器

### 仪表盘 / 区域字段

两个页签都是「可视化 + JSON 源码」双页签，日常用可视化：

**仪表盘 `dashboard.json`**

1. 顶部选页面：「通用」或某个产业页（可用 `新增产业页…` 添加，key 对应产业插件 `INDUSTRY_KEY`）；
2. 左侧组件列表：`新增 / 复制 / 删除 / 上移 / 下移`；
3. 右侧属性表单：组件 id、标题、类型（`number/gauge/table/text`）、区域（`top/bottom`）、
   数据表（`entity/finance`）、字段键、聚合（`sum/latest/average`）、gauge 上限、后缀、说明、文本内容；
   表单随类型自动显示/隐藏字段；
4. 底部预览按 `top/bottom` 分区画卡片（数值/仪表/表格/文本），改表单即时重画；
5. `保存 dashboard.json` 前会按比赛包规范检查：id 唯一、标题非空、类型合法、
   非文本组件必须绑定 `bind.table/fieldKey/aggregate`。

**区域字段 `region-fields.json`**

1. 左侧字段列表，`新增 / 删除 / 上移 / 下移`；
2. 右侧表单：字段 key、名称、类型（`NUMBER/TEXT/BOOL/DATE`）、默认值、公式（`可视化编辑…`）、
   「在区域总览展示」勾选（取消勾选写入 `"visible": false`，不写即展示）；
3. 下方预览用中文列出「名称（key）类型 默认值 公式」，隐藏字段标注「隐藏」；保存前检查 key 合法且不重复、名称非空、
   类型合法、公式可解析且不成环。

需要直接改 JSON 时切到「JSON 源码」子页签；可视化保存后源码页签会同步更新。

### 测试用例

「测试」页签用于可视化创建合同测试用例并在本机试跑，不连后端、不写数据库，也不需要启动 Django。

1. 左侧用例列表：`新增用例`、`复制用例`、`删除用例`；
2. 右侧顶部填用例名称、选择合同插件（来自 manifest 里的 CONTRACT 插件）；
3. 「参与方模拟数据」页签：左边列出插件 `PARTY_ROLES` 的角色，选中后填公司名，再逐条添加字段初值。
   字段 key 下拉会列出插件里 `ctx.company_field(...)` 直接读取的字段和产业字段；类型可选
   `NUMBER/TEXT/BOOL/DATE/DICT/LIST`，DICT/LIST 的值写 JSON；
4. 「输入项」页签：按选中合同的 `INPUT_SCHEMA` 自动生成表单，`LIST:*` 输入项用行编辑对话框逐行添加；
   可选输入项可留空，必填输入项在保存/运行前会检查；
5. 「高级 JSON」页签：编辑 `parties/inputs/field_types` 以外的字段，例如 `items`、`basedata`、
   `material_prices`、`node_regions`、`node_cities`、`region_fields`；
6. 工具栏：`保存测试`、`运行当前用例`、`运行全部用例`、`重新读取`；
7. 结果区显示与命令行相同的试跑输出：每个参与方的字段初值和终值、`check` 问题、`apply` 效果、
   落账前后预览、警告和错误。

测试文件保存在工作区的 `tests/cases.json`，格式与 `package-tools test --case` / SDK runner 一致；
可在「JSON 源码」子页签直接编辑。`tests/` 是本地测试目录，**不会打进比赛包 zip**。
命令行仍可复跑：

```bash
python tools/package-tools/package_tools.py test my_package --case tests/cases.json
```

### 合同 / 产业插件

「插件」页签左上角：**新建合同插件…** / **新建产业插件…** 打开创建器（右侧实时预览生成的代码）；
选中已有插件后点 **可视化编辑…**（或双击列表）用同一个界面回填修改，保存时**覆盖原文件**（key 保持不变）。
保存只替换插件里的定义块（`CONTRACT_KEY/NAME`、`PARTY_ROLES`、`INPUT_SCHEMA` / `INDUSTRY_KEY/NAME`、`FIELDS`、
`initial_values`、生成版 `input_outputs`），**作者手写的 import、常量、check/apply 等代码原样保留**。

**合同插件**

1. 填 `CONTRACT_KEY`、合同名称；
2. 「参与方角色」列表：`新增角色` / `删除角色`，每个角色填 `role`（代码里 `ctx.party(role)` 的键）、
   显示名、是否可选；
3. 「输入项 INPUT_SCHEMA」列表：`新增输入项`，选类型——
   `数值 / 文本 / 开关 / 下拉引用 REF:<表> / 清单 LIST:<表>`；
   数值可填上下限，`REF/LIST` 选基础表，`LIST` 还要填「清单条目名」并加行内字段（仅数值）；
4. 生成 `check(ctx)` / `apply(ctx)` 骨架，落账逻辑在「插件」页签里继续写。

**产业插件**

1. 填 `INDUSTRY_KEY`、产业名称；
2. 「产业字段 FIELDS」列表：`新增字段`，填 key、名称、类型（数值/文本/开关/字典/列表）、
   数据表（entity/finance）、默认值（字典/列表填 JSON，如 `{"A": 1}` / `[1, 2]`）、可选公式、分组；
3. 可勾选「生成 initial_values()」（公司成立时的初始值；每个字段还能单独填「成立初始值」，
   留空就退回默认值）；保存后可用 **可视化编辑…** 随时回来改。

保存时：写入 `plugins/contract_<key>.py` 或 `plugins/industry_<key>.py`，
自动登记 `manifest.yaml`（file/kind/key/name/version/sha256），并先用 plugin-sdk 做静态校验
（禁止的 import/调用、字段类型、角色/输入项重复等），不通过就不落盘；
key 与已有插件（含另一类）重复会直接拒绝。

**省事的功能**

- **参与方字段片段**：合同创建器底部「参与方字段」选参与方 + 字段，自动生成
  `ctx.company_field('role', 'key', 0)`（「复制数值版」是 `ctx.number(...)`），点按钮复制到剪贴板，
  粘到 `check(ctx)` / `apply(ctx)` 里即可。只能读本合同的参与方；取值优先级是
  合同所属财年 → 最新财年 → 无财年行 → 默认值。
- **输入项预设输出字段**（按旧引擎合同编辑器的输入节点做的）：合同创建器里选中一个输入项，
  下方会列出该类型的固定输出字段（旧引擎同名常量），并写进生成的插件代码：
  - 数值/文本/开关 → 本身的值；
  - 下拉 `REF:map_nodes` → 节点名、所在区域、所在城市；`REF:tech_nodes` → 名称、研究成本、前置科技；
    其它下拉 → 条目名 + `ctx.item()` 条目信息；
  - 清单 `materials/parts/products/fuels/vehicles/warehouses/production_lines/infrastructures/tech_nodes` →
    条目列表、数量合计（`MATERIAL_TOTAL_QTY` / `PART_TOTAL_QTY` / …）、以及能直接算的总价/容量/用工/研发成本；
  - **原料清单总价 `MATERIAL_PRICE`**：`Σ数量 × 区域单价`，区域来源按优先级：
    1. 构建器里「**原料清单总价 · 区域来源**」选的**参与方 + 字段**（生成代码里是
       `MATERIAL_REGION = {'party', 'field'}`）：`ctx.company_field(参与方, 字段)` 取该公司的字段值，
       值可以是区域名、城市节点名、列表或逗号分隔（取第一个），再用 `ctx.node_region()` 换成区域，
       空值/映射不到时自动退回全国均价；
    2. 没选参与方字段时，用合同里的地点输入项（`REF:map_nodes` / `REF:cities`，
       或名称带「地点/城市/交货/选址」的下拉、清单取第一行）；
    3. 都没有 → 全国均价（`ctx.price(原料)` = 各区域价算术平均）。
    价格数据来自数据管理的原料表「按地点价格」，没填价的原料按 0 算；
  - 旧引擎有、当前语义还没定的（如原料碳排 `MATERIAL_CARBON`、载具载货上限）先留 `# TODO` 注释；
  - 生成代码里带 `def input_outputs(ctx)`，`apply(ctx)` 里写 `outputs = input_outputs(ctx)` 即可用这些值。

- **插入模板**：合同创建器可插角色包（买卖双方 / 借贷三方 / 甲乙丙…）和输入项包（数量+单价、
  贷款条件、原料清单、地点…）；产业创建器可插字段模板包（基础财务 / 实体经营 / 制造业 / 零售 /
  农业 / 服务 / 金融 / 科技研发，自带公式与分组）。
- **从 Excel 粘贴**：从 Excel 复制多行（Tab 分隔）直接导入——产业字段列是
  名称/类型/数据表/公式/分组/默认值（字典/列表默认值填 JSON），合同输入项列是 名称/类型/基础表/下限/上限；
  公式里可以直接写中文显示名（如 `收入 - 成本`），会自动换成字段 key。
- **公式编辑器**：字段按分组显示、可搜索；「取整 / 四舍五入2位 / 不小于0 / 绝对值」一键包一层；
  保存前校验公式引用的字段是否存在、是否成环。

## 安全性 / 已知限制

- **工坊不执行插件代码**：插件/目录/表格都用 AST 解析（`ast.parse` + 字面量求值），不会 import 或运行
  `plugins/*.py`；插件真正执行只发生在比赛导入之后（那是插件机制本身）。
- **打开不可信包**：zip 解压前校验路径穿越（`../`、绝对路径一律拒绝），并限制 5000 个文件 / 解压后 500MB；
  xlsx 用 openpyxl 只读模式读取。
- **表格写入安全**：以 `=` 开头的文本按字符串写（不会被当成公式），Excel 非法控制字符会被剔除。
- **表格按值读取**：xlsx 用 `data_only=True` 读，含 Excel 公式且没有缓存值的单元格会显示为空，
  保存时按空值写回；比赛包表格建议只放数据（公式请写到插件 FIELDS.formula 里）。
- **可视化编辑限制**：`CONTRACT_KEY/INDUSTRY_KEY/PARTY_ROLES/INPUT_SCHEMA/FIELDS` 必须是字面量或 SDK 构造函数；
  其它模块级动态赋值（如 `TODAY = datetime.date.today()`）会被忽略，不影响可视化编辑。
- **权限**：写比赛包目录需要中/高完整性（低完整性时 start.bat 会拒绝启动；工坊可走 UAC 提权重启）。
- **插件即代码**：包里的 Python 插件导入后会在服务端执行，工坊只能做静态检查；请只导入可信来源的包，
  并在导入前跑「校验 / 打包」。

## 说明

- **插件版本可改**：「包信息」页签里选插件 → `修改插件版本…`；manifest 的 version 决定重导入时是否作为新版本
  （`key+version+sha256` 唯一，旧版本保留、已导入合同锁定旧版本）。
- **最近打开**：工具栏「最近打开」列出最近 6 个比赛包，点一下直接打开。
- **合同表（旧包兼容）**：新建的包不含 `contracts.xlsx`（合同实例由系统在比赛期产生）；打开含合同的旧包时仍可查看/编辑。
- **包信息只随包记录**：`competition` 段（名称/封面/人员配置）导入时系统不读取，名称请在系统里维护。
- **自动同步清单**：保存/删除插件、或点顶部「同步清单/表格」时，工坊会
  1) 把 `plugins/*.py` 与 `manifest.yaml` 对齐（补登记、按源码里的 KEY/NAME 更新、sha256 重算、
     key 变了且文件名是 `contract_<旧key>.py` 这种自动改名的才重命名，删掉的插件移除登记）；
  2) 按产业插件重写 `sheets/industries.xlsx` 的 `industries` 表（industryKey / name / pluginFile / 保留原描述）
     和 `fields` 对账表（直接取插件 `FIELDS`，永远对得上）；
  - 所以新建产业插件后不用再手动去表格加行，删插件也不会留下孤儿行。
- **key 全自动、全英文**：所有 key 输入框都去掉了，只填名称：
  - 插件 key：`钢铁产业` → `gangtiechanye`、`Steel Purchase` → `steel_purchase`；
  - 字段 key：`产能利用率` → `channengliyonglv`；参与方 role：`买方` → `maifang`；
  - 中文一律转拼音（不产生中文 key），重名自动加 `_2`、`_3`；
  - 公式请用字段 key：创建器里点「可视化编辑…」，在公式编辑器里点字段/运算符/函数拼出表达式，
    实时显示公式并校验（未知字段、函数语法错误都会提示），公式里用的是 key；
  - 区域字段：字段 key 也由「名称」自动生成（新字段；**已有字段改名不会换 key**，避免条件/引用失效），
    重名自动 `_2`；
  - 区域字段**支持公式**（2026-11）：右侧「公式」点「可视化编辑…」，用其它区域字段拼表达式；
    只有 `NUMBER` 能带公式，保存前检查引用与循环；这类字段由引擎按依赖重算，不能通过合同/手工改值；
    公式编辑器里内置「消费者需求（自动聚合）」= 该区域需求栏合计（`consumerDemand`），需求增删改后自动重算；
  - 仪表盘：新组件 id 由「标题」自动生成（重名 `_2`），已有组件保持原 id。
- **能选就不手打**：以下位置都是下拉框（值来自身份包里的插件定义），**列表显示名称、落盘仍是 key**：
  - 仪表盘：字段键（显示产业字段的「名称」，如「现金」；存 `cash`，选中自动带出 `entity/finance` 数据表）、数据表、聚合、类型、区域；
    插件改完点「刷新字段」重新读取；
  - 区域字段：类型、条件来源、条件字段（COMPANY→产业实体字段名；REGION→其它区域字段名）、比较符、
    默认值（BOOL 固定 `true/false`）；
  - 产业表（旧包的合同表同样支持）：`industryKey` / `contractTypeKey` / `pluginFile` / `fieldKey` / `type` / `table` / `isCalculated` / `timerEnabled` / `timerTrigger` 列双击后是下拉；
    `type` / `table` / `isCalculated` / `timerEnabled` / `timerTrigger` 列双击后是下拉；
  - 包信息：仪表盘文件、区域字段文件（包内 `*.json`）；
  - 插件创建器：类型、数据表、分组、开关字段的默认值。
  （空格和标点换成下划线，中英文都保留，如「产能利用率」→ `产能利用率`）；
  手动改过 key 之后就只保留你的写法，不会再被覆盖。
- 表格是轻量网格，不计算 Excel 公式；公式写在产业插件 `FIELDS.formula`；
- 手动改表格时，若列没变就**就地改单元格**（保留原格式/列宽）；只有列变了才重建工作表；
- 关闭窗口时如果插件编辑区有未保存修改会先确认；
- `uv sync` 失败（比如离线）会打警告继续用现有 venv 启动，不会直接退出；
- 插件运行仍由 BCM 引擎注入 `ctx/Effect`，本工具只负责静态校验与打包；
- 若写入受保护目录失败，请用 `start.bat` 提权启动。
