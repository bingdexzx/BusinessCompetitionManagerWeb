# BCM 比赛包工坊

Python/Tkinter 图形化制作比赛包，独立于 BCM 主系统：不连数据库，不依赖浏览器或后端服务。

- 界面：Tkinter 原生窗口；
- 工作区：直接读写本机比赛包目录，支持导入/导出 zip；
- 校验/打包：复用 `tools/package-tools`；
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
| 插件 | 左侧插件列表，右侧 Python 编辑器；**可视化新建合同/产业插件**（填表生成代码）；保存/删除 |
| 产业 / 合同表 | 选择 `industries.xlsx` / `contracts.xlsx`，双击单元格编辑，增删行列 |
| 基础数据 | 10 类基础表创建与网格编辑 |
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
2. 右侧表单：字段 key、名称、类型（`NUMBER/TEXT/BOOL/DATE`）、默认值；
3. 「生效条件」：勾选启用后填来源（`COMPANY` 公司字段 / `REGION` 区域字段）、字段、比较符、值；
4. 下方预览用中文列出「名称（key）类型 默认值 条件」，保存前检查 key 合法且不重复、名称非空、类型合法。

需要直接改 JSON 时切到「JSON 源码」子页签；可视化保存后源码页签会同步更新。

### 合同 / 产业插件

「插件」页签左上角：**新建合同插件…** / **新建产业插件…** 打开创建器（右侧实时预览生成的代码）。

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
2. 「产业字段 FIELDS」列表：`新增字段`，填 key、名称、类型（数值/文本/开关）、
   数据表（entity/finance）、默认值、可选公式、分组；
3. 生成 `FIELDS` 与 `timer_check(ctx)` 骨架。

保存时：写入 `plugins/contract_<key>.py` 或 `plugins/industry_<key>.py`，
自动登记 `manifest.yaml`（file/kind/key/name/version/sha256），并先用 plugin-sdk 做静态校验
（禁止的 import/调用、字段类型、角色/输入项重复等），不通过就不落盘；
key 与已有插件（含另一类）重复会直接拒绝。

## 说明

- **插件版本可改**：「包信息」页签里选插件 → `修改插件版本…`；manifest 的 version 决定重导入时是否作为新版本
  （`key+version+sha256` 唯一，旧版本保留、已导入合同锁定旧版本）。
- **基础数据**：`fuelCode`（→fuels）、`regionCode`/`adjacentCodes`（→maps）、`prerequisiteCodes`（→tech_tree）
  双击是下拉；保存前校验 code/name 必填、code 唯一、引用必须存在、`inputs/outputs` 必须是合法 JSON。
- **最近打开**：工具栏「最近打开」列出最近 6 个比赛包，点一下直接打开。
- **合同实例页签**只作查看/兜底：合同实例由系统在比赛期产生，通常留空。
- **包信息只随包记录**：`competition` 段（名称/封面/主席团）导入时系统不读取，名称请在系统里维护。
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
  - 产业/合同表：`industryKey`（显示产业名）/ `contractTypeKey`（显示合同名）/ `pluginFile` / `fieldKey`（显示字段名）/
    `type` / `table` / `isCalculated` / `timerEnabled` / `timerTrigger` 列双击后是下拉；
  - 包信息：仪表盘文件、区域字段文件（包内 `*.json`）；
  - 插件创建器：类型、数据表、分组、开关字段的默认值。
- **显示名 → 字段键自动生成**：插件创建器里输入「显示名/名称」时，key 自动按它生成
  （空格和标点换成下划线，中英文都保留，如「产能利用率」→ `产能利用率`）；
  手动改过 key 之后就只保留你的写法，不会再被覆盖。
- 表格是轻量网格，不计算 Excel 公式；公式写在产业插件 `FIELDS.formula`；
- 手动改表格时，若列没变就**就地改单元格**（保留原格式/列宽）；只有列变了才重建工作表；
- 关闭窗口时如果插件编辑区有未保存修改会先确认；
- `uv sync` 失败（比如离线）会打警告继续用现有 venv 启动，不会直接退出；
- 插件运行仍由 BCM 引擎注入 `ctx/Effect`，本工具只负责静态校验与打包；
- 若写入受保护目录失败，请用 `start.bat` 提权启动。
