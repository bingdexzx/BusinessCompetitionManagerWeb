# 插件工坊（Package Studio）

<cite>
**本文档引用的文件**
- [app.py](file://tools/package-studio/app.py)
- [core.py](file://tools/package-studio/core.py)
- [test_ui.py](file://tools/package-studio/test_ui.py)
- [plugin_builder.py](file://tools/package-studio/plugin_builder.py)
- [editors.py](file://tools/package-studio/editors.py)
- [README.md](file://tools/package-studio/README.md)
- [start.bat](file://tools/package-studio/start.bat)
- [start.sh](file://tools/package-studio/start.sh)
- [pyproject.toml](file://tools/package-studio/pyproject.toml)
</cite>

## 目录

1. [简介](#简介)
2. [启动方式与依赖](#启动方式与依赖)
3. [项目结构](#项目结构)
4. [核心组件](#核心组件)
5. [架构总览](#架构总览)
6. [各标签页详解](#各标签页详解)
7. [Windows 提权与完整性级别](#windows-提权与完整性级别)
8. [工作区与会话模型](#工作区与会话模型)
9. [导出与打包流程](#导出与打包流程)
10. [常见问题排查](#常见问题排查)
11. [从零到导出的完整操作步骤](#从零到导出的完整操作步骤)
12. [结论](#结论)

## 简介

插件工坊（Package Studio）是一个 Python / Tkinter 图形化桌面工具，用于创建和编辑「BCM 比赛包」。它直接读写本地比赛包目录，**不连接数据库、不依赖浏览器或 Django 后端服务**：校验/打包复用 `tools/package-tools`，本地试跑复用 `tools/plugin-sdk` 的 runner。

它的核心价值是降低写比赛包的成本：可视化表单生成插件代码、自动生成 manifest 登记项、可视化编辑仪表盘与区域字段、以及在不接触真实数据的前提下本地试跑测试用例。

**章节来源**
- [README.md:1-10](file://tools/package-studio/README.md#L1-L10)

## 启动方式与依赖

### 命令行启动

在工作区根目录下执行：

```bash
uv run python app.py
```

也可以通过 `--workspace` 参数指定要打开的比赛包目录：

```bash
uv run python app.py --workspace "C:\path\to\package"
```

### Windows 双击启动

`start.bat` 承担了启动前的安全检查与环境准备：设置 UTF-8 编码、检测低完整性级别、检查 `uv` 是否安装并执行 `uv sync`，最后调用 `uv run --project . python app.py`。如果脚本检测到当前处于**低完整性级别**（例如被沙箱/受限终端拉起），会直接报错退出并提示改从资源管理器双击。

Linux/macOS 使用 `start.sh`：先 `uv sync` 再 `exec uv run --project . python app.py "$@"`，把后续参数透传给 `app.py`。

### Python 与图形环境

- Python ≥ 3.11（由 `pyproject.toml` 的 `requires-python` 约束）。
- 需要系统支持 Tk 字体与原生窗口；在 Windows 上默认主题为 `vista`（如果可用），否则退回到默认主题。
- 没有浏览器或 npm 依赖——界面是 Tkinter 原生控件。

### 依赖声明

`pyproject.toml` 中声明了运行时依赖：`pyyaml>=6.0`（读取/写入 manifest.yaml）、`bcm-plugin-sdk`（插件静态校验、runner 集成）、`pypinyin>=0.55.0`。SDK 通过 `[tool.uv.sources]` 以 `editable = true` 形式指向同级目录 `../plugin-sdk`，因此对 SDK 的修改可即时反映到工坊。所有依赖版本锁定在 `uv.lock`。

**章节来源**
- [pyproject.toml:1-16](file://tools/package-studio/pyproject.toml#L1-L16)
- [start.bat:1-40](file://tools/package-studio/start.bat#L1-L40)
- [start.sh:1-6](file://tools/package-studio/start.sh#L1-L6)
- [app.py:1-20](file://tools/package-studio/app.py#L1-L20)

## 项目结构

`tools/package-studio/` 下的文件职责如下：

| 文件 | 职责 |
|---|---|
| [app.py](file://tools/package-studio/app.py) | 主窗口、顶部工具栏、Notebook 标签页注册、工作区加载/刷新、提权重启与错误上报 |
| [core.py](file://tools/package-studio/core.py) | 工作区与会话模型、manifest 读写、路径安全校验、插件编目与注册、测试用例 I/O、权限修复、校验与打包封装 |
| [test_ui.py](file://tools/package-studio/test_ui.py) | 测试用例可视化编辑器与本地试跑逻辑 |
| [plugin_builder.py](file://tools/package-studio/plugin_builder.py) | 合同/产业插件可视化创建器（填表 → 生成源码骨架） |
| [editors.py](file://tools/package-studio/editors.py) | 仪表盘/区域字段可视化编辑器（双页签：可视化 + JSON 源码） |
| [start.bat](file://tools/package-studio/start.bat) | Windows 启动入口与低完整性保护 |
| [start.sh](file://tools/package-studio/start.sh) | Linux/macOS 启动入口 |

```mermaid
graph TB
    subgraph "用户界面层（Tkinter）"
        APP["App 主窗口<br/>工具栏 + Notebook"]
        TAB_MANIFEST["ManifestTab<br/>包信息 + 插件清单"]
        TAB_PLUGIN["PluginTab<br/>左侧列表 + 右侧编辑器"]
        TAB_TEST["TestTab<br/>测试用例可视化"]
        TAB_DASHBOARD["DashboardTab<br/>仪表盘可视化"]
        TAB_REGIONS["RegionsTab<br/>区域字段可视化"]
        TAB_BUILD["BuildTab<br/>校验 + 打包"]
    end

    subgraph "核心逻辑层"
        CORE["core.py<br/>workpace / manifest / plugin / test / build"]
        EDITORS["editors.py<br/>仪表盘与区域字段"]
        TESTUI["test_ui.py<br/>测试用例 UI 与试跑"]
        BUILDER["plugin_builder.py<br/>插件创建器"]
    end

    subgraph "外部工具与 SDK"
        PKGTOOLS["package_tools<br/>check_directory / cmd_test / cmd_build"]
        PLUGIN_SDK["bcm_plugin_sdk<br/>validate / runner"]
    end

    APP --> TAB_MANIFEST
    APP --> TAB_PLUGIN
    APP --> TAB_TEST
    APP --> TAB_DASHBOARD
    APP --> TAB_REGIONS
    APP --> TAB_BUILD

    TAB_PLUGIN --> CORE
    TAB_MANIFEST --> CORE
    TAB_TEST --> TESTUI
    TAB_TEST --> CORE
    TAB_DASHBOARD --> EDITORS
    TAB_REGIONS --> EDITORS
    TAB_BUILD --> CORE
    CORE --> PKGTOOLS
    CORE --> PLUGIN_SDK
    TESTUI --> PLUGIN_SDK
```

**图表来源**
- [app.py:600-790](file://tools/package-studio/app.py#L600-L790)
- [core.py:1-30](file://tools/package-studio/core.py#L1-L30)

**章节来源**
- [README.md:180-200](file://tools/package-studio/README.md#L180-L200)

## 核心组件

### 主应用 App

[app.py](file://tools/package-studio/app.py) 中的 `App` 类是整个 GUI 的装配中心。它负责：

- 构建顶部工具栏：工作区路径只读输入框、「打开目录…」「新建…」「导入 zip…」「最近打开」「提权重启」「修复权限…」按钮。
- 注册 6 个 Notebook 标签页：`包信息`、`插件`、`测试`、`仪表盘`、`区域字段`、`校验 / 打包`。
- 维护底部状态栏，显示 `角色 · 完整性 · 共 N 个插件`。
- 提供 `refresh(parts=None)`：重新读取工作区并仅刷新指定的页签，避免覆盖其它页签里的未保存内容。
- 提供 `_confirm_discard(action)`：切换/关闭前检查是否有未保存页签并弹窗确认。
- `main()` 函数解析 `--workspace`，在低完整性进程中弹出警告对话框，并在加载失败时展示建议。

**章节来源**
- [app.py:600-790](file://tools/package-studio/app.py#L600-L790)

### ManifestTab（包信息标签页）

[app.py](file://tools/package-studio/app.py) 中的 `ManifestTab` 承担两个职责：

1. **表单**：`packageVersion`、`name`（比赛名称）、`coverImage`（封面图 URL）、`staffingInfo`（人员配置信息）、`dashboard`（仪表盘文件）、`regionFields`（区域字段文件）。其中 `dashboard` / `regionFields` 使用下拉 Combobox，自动列出包内已有的 json 文件名，避免手打。
2. **插件清单 Treeview**：列名 `kind / key / name / version / file / sha`。sha 列根据实际文件与 manifest 中的值对比显示「一致」/「待构建」/「缺失」。
   - 「修改插件版本…」弹出输入框，调用 `core.set_plugin_version` 修改 manifest 中的 `version`。
   - 「保存 manifest」会把表单值写回 manifest 并刷新页签。
   - 界面上有一行说明文字：`比赛信息只随包记录，导入时系统不读取（名称等请在系统里维护）`。

**章节来源**
- [app.py:62-170](file://tools/package-studio/app.py#L62-L170)
- [app.py:170-220](file://tools/package-studio/app.py#L170-L220)

### BuildTab（校验 / 打包标签页）

`BuildTab` 只有两个按钮和一个禁用态文本域：

- `校验比赛包` → `core.validate(path)`，返回布尔与日志输出。
- `打包并另存为…` → 打开系统保存对话框，调用 `core.build(summary['path'], destination)`，成功后刷新 `('manifest',)` 以重算 manifest 内的 sha256。

注意：`validate` 使用的是 `package_tools.check_directory`，而 `build` 使用的是 `package_tools.cmd_build`，二者是不同路径。

**章节来源**
- [app.py:340-420](file://tools/package-studio/app.py#L340-L420)
- [core.py:780-820](file://tools/package-studio/core.py#L780-L820)

## 架构总览

整个工具遵循「界面层 — 核心逻辑层 — 外部工具层」三层结构。UI 只做展示与交互，所有文件系统操作集中在 `core.py`，并由 `package_tools`（校验/打包）和 `bcm_plugin_sdk`（静态校验/runner）提供支持。

```mermaid
graph LR
    USER["用户"]
    TK["Tkinter 窗口"]
    APP["App 主程序"]
    CORE["core.py 核心"]
    PT["package_tools 校验/打包"]
    SDK["bcm_plugin_sdk 校验/runner"]

    USER --> TK
    TK --> APP
    APP --> CORE
    CORE --> PT
    CORE --> SDK
    APP --> SDK
    TK --> APP
```

**图表来源**
- [app.py:1-20](file://tools/package-studio/app.py#L1-L20)
- [core.py:1-30](file://tools/package-studio/core.py#L1-L30)

## 各标签页详解

### 包信息（ManifestTab）

包信息页签的核心是**表单 + 插件清单**。表单字段经 `copy.deepcopy(summary['manifest'])` 后写出，`save` 最终调用 `core.save_manifest(path, manifest)`，其中又依次执行 `validate_manifest_paths` 与 `_write_manifest`。

`load` 时会对每个插件做哈希对比：`actualSha256` 通过 `_sha` 实时计算，若等于 manifest 中的 `sha256` 则显示「一致」，否则「待构建」，文件不存在则为「缺失」。

插件版本修改走的是 `core.set_plugin_version(path, file, new)`，它会用正则 `r'^\d+(\.\d+){0,2}$'` 校验格式，然后只更新该文件的 `version` 字段并重写 manifest。

**章节来源**
- [app.py:62-170](file://tools/package-studio/app.py#L62-L170)
- [core.py:200-260](file://tools/package-studio/core.py#L200-L260)
- [core.py:910-930](file://tools/package-studio/core.py#L910-L930)

### 插件（PluginTab）

`PluginTab` 是左右分栏布局：

- **左侧**：`Listbox` 列出 `list_plugins` 的结果（相对于包的相对路径，去掉 `plugins/` 前缀），提供「新建合同插件…」「新建产业插件…」按钮。
- **右侧**：工具栏含「保存当前文件」「删除当前文件」「可视化编辑…」以及「未保存修改」脏标记；正文是支持撤销的 `tk.Text`，绑定 `<Control-s>` 触发保存。

关键行为：

- `is_dirty()` 比较当前内容与 `original` 快照。
- 切换文件时会弹窗询问是否需要丢弃未保存修改。
- `create(kind)` 打开 `plugin_builder.ContractBuilder` 或 `IndustryBuilder`。
- `edit_visual()` 按 `kind` 或文件名前缀推断类型，并以 `source_file=plugin['file']` 打开可视化构建器进行回填式编辑。
- `delete()` 调用 `core.delete_plugin`，从 manifest 剔除对应条目。

**章节来源**
- [app.py:220-340](file://tools/package-studio/app.py#L220-L340)

### 测试用例（TestTab，基于 test_ui.py）

测试页签是可视化编辑 + 本地试跑的核心入口，文件为 [test_ui.py](file://tools/package-studio/test_ui.py)。主要特性：

- 用例文件固定为工作区的 `tests/cases.json`，格式与 `package-tools test --case` 及 SDK runner 完全一致。
- 左侧用例列表：新增 / 复制 / 删除。
- 右侧顶部：用例名称 + 合同插件选择（来自 manifest 中 `kind == CONTRACT` 的插件）。
- 「参与方模拟数据」页签：左侧列出插件 `PARTY_ROLES` 的角色，选中后填写公司名，逐条添加字段初值。字段 key 下拉会列出插件中 `ctx.company_field(...)` 字面量引用到的字段和产业字段。
- 「输入项」页签：按选中合同的 `INPUT_SCHEMA` 自动生成表单；`REF:*` / `LIST:*` 输入使用 JSON 编辑器，单选格式 `{id,name,data}`，多选格式 `[{id,name,quantity,data}]`。
- 「高级 JSON」页签：直接编辑 `parties` / `inputs` / `field_types` 以外的字段，如 `items`、`basedata`、`material_prices`、`node_regions`、`node_cities`、`region_fields`。
- 运行前做「提交前校验」：参与方角色/公司、必填输入项、数值上下限、`REF`/`LIST` 结构校验。
- 试跑结果与命令行输出一致，包含 `precheck` 问题、`check` 结果、`apply` 效果与落账前后预览。

本地试跑通过 `core.test_contract_case`（单个用例）与 `core.test_package`（整包）实现，最终都落到 `bcm_plugin_sdk.runner`。

**章节来源**
- [test_ui.py:1-100](file://tools/package-studio/test_ui.py#L1-L100)
- [core.py:800-880](file://tools/package-studio/core.py#L800-L880)

### 插件生成器（plugin_builder.py）

`plugin_builder` 提供 `ContractBuilder` 与 `IndustryBuilder` 两类可视化创建器：

- **合同插件**：填写 `CONTRACT_KEY`、合同名称、`PARTY_ROLES`（角色/显示名/是否可选）、`INPUT_SCHEMA`（数值/文本/开关/单选引用 REF/多选 LIST 及其上下限与基础表），生成 `check(ctx)` / `apply(ctx)` 骨架。
- **产业插件**：填写 `INDUSTRY_KEY`、产业名称、`FIELDS`（key/名称/类型/数据表/默认值/公式/分组/定时器），可选生成 `initial_values()`。

保存时：写入 `plugins/contract_<key>.py` 或 `plugins/industry_<key>.py`，自动登记 manifest（`file/kind/key/name/version/sha256`），并调用 `core._validate_plugin_source` 先用 SDK 做静态校验，不通过不落地。

**章节来源**
- [plugin_builder.py](file://tools/package-studio/plugin_builder.py)
- [README.md:200-259](file://tools/package-studio/README.md#L200-L259)

### 仪表盘与区域字段（editors.py）

`editors.DashboardTab` 与 `editors.RegionsTab` 均提供「可视化 + JSON 源码」双页签：

- 仪表盘：顶部选页面（通用 + 产业页），左侧组件列表（新增/复制/删除/上移/下移），右侧属性表单（id、标题、类型 number/gauge/table/text、top/bottom、数据表 entity/finance、字段键、聚合 sum/latest/average、gauge 上限、后缀、说明），底部按 top/bottom 分区画卡片预览。
- 区域字段：左侧字段列表，右侧表单（key/名称/类型 NUMBER/TEXT/BOOL/DATE/默认值/公式/可见性/财年定时器），下方中文预览隐藏标注。

两者均在 `save` 前做额外校验（id 唯一、类型合法、非文本组件必须绑定 `bind.table/fieldKey/aggregate` 等）。

**章节来源**
- [editors.py](file://tools/package-studio/editors.py)
- [README.md:120-180](file://tools/package-studio/README.md#L120-L180)

## Windows 提权与完整性级别

这是工坊最容易踩坑的地方，也是本次文档的重点之一。

### 核心概念

- **管理员身份**：通过 `ctypes.windll.shell32.IsUserAnAdmin()` 判断，非 Windows 平台恒返回 True。
- **完整性级别**：通过 Win32 令牌查询进程 token 的 `TokenIntegrityLevel`，回退方案是用 `whoami /groups` 解析 SID `S-1-16-<level>`。可能的返回值：`low` / `medium` / `high` / `system` / `unknown`。
- **`needs_elevation()`**：返回 True 的条件是「非 Windows 除外 + （不是管理员 或 完整性不足）」。注意注释特别指出：**UAC 关闭时 `IsUserAnAdmin()` 对低完整性进程可能返回 True**，所以只看管理员位会误判为「已提权」。
- **`relaunch_as_admin(workspace)`**：通过 `ShellExecuteW("runas", ...)` 拉起自己，并带上 `--workspace` 保留当前包。返回码 > 32 视为已成功拉起。

### 低完整性提示 LOW_INTEGRITY_HINT

`app.py` 模块级常量 `LOW_INTEGRITY_HINT` 是一段多行提示字符串，说明：工坊以低完整性级别运行 → 无法在桌面/文档等目录创建文件夹 → 常见原因（DSH/沙箱/受限终端/计划任务）→ 解决办法（双击 start.bat、或用顶部「提权重启」）→ 仍可打开已有包查看，但新建/保存可能被拒绝。

### 受保护目录下的表现

- 启动时若检测到低完整性，`main()` 会先 `root.withdraw()` 弹警告，随后 `deiconify()` 显示窗口。
- 任何路径写入异常（`PermissionError` / `WinError 5` / `拒绝访问` / `不可写` / `无法创建文件夹`）都会进入 `report_error`。若同时处于低完整性，会提示是否尝试提权重启。
- `create_package_folder` 与 `create_workspace` 捕获 `OSError` 并拼接 `privilege_summary()`，引导用户换目录或提权。
- `repair_permissions(path)` 只在 Windows 上生效：授予当前用户对目标目录的完全控制（`icacls` + `takeown`），并写入 `.bcm_studio_write_test` 探测成功与否。注意它只对包含 `manifest.yaml` 的比赛包目录生效，不会修改系统级 Defender 配置。
- README 还给出了用 PowerShell 恢复目录完整性级别的命令示例（`icacls "...BusinessCompetitionManagerWeb" /setintegritylevel Medium /T /C`）。

```mermaid
flowchart TD
    Start(["进程启动"]) --> CheckNT{"是 Windows ?"}
    CheckNT -->|否| AdminTrue["is_admin() = True"]
    CheckNT -->|是| IsAdmin{"IsUserAnAdmin() ?"}
    IsAdmin -->|否| ElevateNeeded["needs_elevation = True"]
    IsAdmin -->|是| Integrity["查询完整性级别"]
    Integrity --> Low{"== low ?"}
    Low -->|是| ElevateNeeded
    Low -->|否| NoElevate["无需提权"]

    ElevateNeeded --> Relaunch["ShellExecuteW runas 重启自身"]
    Relaunch --> Success{"> 32 ?"}
    Success -->|是| Destroy["销毁旧窗口"]
    Success -->|否| Hint["弹窗 LOW_INTEGRITY_HINT"]

    NoElevate --> RunMain["正常加载 workspace"]
    RunMain --> Error{"写入报 PermissionError ?"}
    Error -->|是| ReportErr["report_error 弹框"]
    ReportErr --> Repair{"修复权限 ?"}
    Repair -->|是| IcAccals["icacls/takeown 赋权"]
    Repair -->|否| ShowErr["显示错误"]
```

**图表来源**
- [app.py:25-60](file://tools/package-studio/app.py#L25-L60)
- [core.py:80-160](file://tools/package-studio/core.py#L80-L160)
- [core.py:680-760](file://tools/package-studio/core.py#L680-L760)

**章节来源**
- [app.py:25-60](file://tools/package-studio/app.py#L25-L60)
- [app.py:530-700](file://tools/package-studio/app.py#L530-L700)
- [core.py:80-170](file://tools/package-studio/core.py#L80-L170)
- [core.py:680-760](file://tools/package-studio/core.py#L680-L760)
- [start.bat:10-15](file://tools/package-studio/start.bat#L10-L15)

## 工作区与会话模型

工坊没有「会话」对象，而是用一个**汇总字典（summary）**贯穿整个 GUI 生命周期。

### 数据结构

`core.summary(root)` 返回：

| 字段 | 含义 |
|---|---|
| `path` | 包根绝对路径 |
| `manifest` | manifest.yaml 解析后的 dict |
| `plugins` | 每个插件的扩展项（合并 `exists` / `actualSha256`） |
| `hasDashboard` | dashboard.json 是否存在 |
| `hasRegionFields` | region-fields.json 是否存在 |

插件清单每一项来自 manifest 的 `plugins` 数组，追加：

| 字段 | 含义 |
|---|---|
| `exists` | 插件文件是否存在 |
| `actualSha256` | 插件文件 SHA-256，不存在为空串 |

Treeview 展示列：`kind`（类型）、`key`（键）、`name`（名称）、`version`（版本）、`file`（文件）、`sha`（哈希或「一致」/「待构建」/「缺失」）。

### 工作区生命周期

- `open_workspace(path)` → 校验目录存在 → `summary`。
- `create_workspace(path)` → 创建空目录、写测试探针 → 调用 `package_tools.cmd_init` 初始化 → 返回 `summary`。
- `import_zip(zip_path, target)` → 解压（限制 5000 文件 / 500MB、禁止符号链接与越界路径）→ 要求根目录有 `manifest.yaml` → 返回 `summary`。
- `last_workspace()` 从 `%APPDATA%\BCMPackageStudio\settings.json` 读取上次目录，仅当仍有 `manifest.yaml` 才认为有效。
- `remember_workspace(path)` 维护 `lastWorkspace` 与最近列表（最多 6 个）。
- `refresh(parts)` 支持按需刷新某个页签集合，`apply_summary(data)` 则全部刷新。

```mermaid
stateDiagram-v2
    [*] --> 未选择
    未选择 --> 已加载 : "打开目录/新建/导入zip"
    已加载 --> 已加载 : "刷新 manifests/plugins/tests"
    已加载 --> 已加载 : "保存/删除/编辑插件"
    已加载 --> 已加载 : "打包/校验"
    已加载 --> 未选择 : "退出/打开其他包(有未保存则确认)"
```

**图表来源**
- [core.py:200-260](file://tools/package-studio/core.py#L200-L260)
- [app.py:530-620](file://tools/package-studio/app.py#L530-L620)

### 插件注册与编目

- `write_plugin_source(...)`：校验 kind 必须为 `CONTRACT` 或 `INDUSTRY`，key 做文件名合法性检查（≤64 字符、不含 `\/:*?"<>|\x00-\x1f`、不能是 `.` `..`），确保目标在 `plugins/` 下，`overwrite=False` 时拒绝同名。写入后用 SDK 校验静态结构，通过后 `_register_plugin` 或 `_update_plugin_registration` 维护 manifest。
- `list_plugins(path)`：扫描 `plugins/*.py`，用 AST 取常量，补齐 `content` / `sha256` / `manifest` 元数据。
- `_scan_plugin_files` / `sync_plugins`：把磁盘上的 `plugins/*.py` 与 manifest 对齐——补登记、改 key/name、按 key 重命名、清理失效登记与清单外登记，并打印每条变更日志。
- `plugin_catalog(path)`：汇总包内插件暴露的 FIELDS / PARTY_ROLES / INPUT_SCHEMA，供可视化编辑器填充下拉框。

**章节来源**
- [core.py:260-400](file://tools/package-studio/core.py#L260-L400)
- [core.py:400-500](file://tools/package-studio/core.py#L400-L500)
- [core.py:501-560](file://tools/package-studio/core.py#L501-L560)
- [core.py:560-700](file://tools/package-studio/core.py#L560-L700)

## 导出与打包流程

打包由 `BuildTab.build()` 触发，核心链路：

1. 从 summary 的 `competition.name` 取包名作为初始 zip 文件名。
2. 调用系统保存对话框让用户选定目标。
3. 调用 `core.build(summary['path'], destination)`：
   - 先递归扫描包根，遇到符号链接直接抛出错误（禁止打包含符号链接的包）。
   - 若目标是目录，则放入该目录下的 `package.zip`。
   - 在临时目录 `tempfile.mkdtemp(prefix='bcm_studio_')` 中执行 `package_tools.cmd_build`，并把标准输出/错误重定向到日志。
   - 若返回码非 0 或产出文件不存在，抛错并提示「校验未通过，未打包」。
   - 成功后把临时 zip 拷贝到用户指定位置，并删除临时目录。
4. 打包成功后调用 `self.app.refresh(('manifest',))`，因为打包过程会重写 manifest 里的 `sha256`，需要刷新包信息页签。

需要注意的差异点：

- `BuildTab.validate()` 用的是 `core.validate()` → `package_tools.check_directory`（只做检查不产包）。
- `core.test_package()` 用的是 `package_tools.cmd_test`（运行测试）。
- `core.build()` 用的是 `package_tools.cmd_build`（打包）。
- 三者的用途完全不同，不要混用。

此外，`import_zip` 还有安全边界：最多 5000 个文件、解压缩后不超过 500MB、拒绝符号链接（external_attr 高 16 位匹配 `0o120000`）、拒绝路径越界。

```mermaid
flowchart TD
    Click(["点击 打包并另存为"]) --> Dialog["系统保存对话框"]
    Dialog --> Pick{"已选路径?"}
    Pick -->|否| End(["取消"])
    Pick -->|是| Scan["扫描根目录查符号链接"]
    Scan --> Symlink{"有符号链接?"}
    Symlink -->|是| Err(["报错 禁止打包"])
    Symlink -->|否| Tmp["mkdtemp bcm_studio_*"]
    Tmp --> Cmd["package_tools.cmd_build"]
    Cmd --> Code{"code == 0 且 产物存在?"}
    Code -->|否| BuildErr(["报错 校验未通过"])
    Code -->|是| Copy["拷贝到用户目标路径"]
    Copy --> Refresh["refresh(manifest) 重算 sha256"]
    Refresh --> Done(["打包成功"])
```

**图表来源**
- [app.py:340-420](file://tools/package-studio/app.py#L340-L420)
- [core.py:820-880](file://tools/package-studio/core.py#L820-L880)

**章节来源**
- [core.py:240-340](file://tools/package-studio/core.py#L240-L340)
- [core.py:820-880](file://tools/package-studio/core.py#L820-L880)

## 常见问题排查

### 无法写入目录

现象：创建包、保存插件、导入 zip 时报 `PermissionError` / `WinError 5` / `拒绝访问`。

根因通常有两种：

1. **低完整性级别**：进程以 `low` 完整性运行，即使有管理员令牌也无法在桌面/文档等目录创建文件夹。见上文「Windows 提权与完整性级别」一节，解决方案是双击 `start.bat` 正常拉起，或用顶部「提权重启」。
2. **目录被他人持有或被系统保护**：点击顶部「修复权限…」，工坊会用 `icacls <dir> /grant <user>:(OI)(CI)F /T /C` 加 `takeown` 赋予当前用户完全控制。注意该功能只接受包含 `manifest.yaml` 的比赛包目录。

另外，`create_package_folder` 本身会做前置校验：空名、非法字符、`.` `..`、同名非空目录、同名普通文件都会抛 `StudioError` 并阻止创建。

**章节来源**
- [core.py:160-200](file://tools/package-studio/core.py#L160-L200)
- [core.py:680-760](file://tools/package-studio/core.py#L680-L760)
- [app.py:530-700](file://tools/package-studio/app.py#L530-L700)

### Tk 字体与 DPI

工坊使用的编辑器字体常量是 `EDITOR_FONT = ('Consolas', 10)`，测试模块里是 `FONT_MONO = ('Consolas', 10)`。如果系统中缺少 Consolas 或 DPI 缩放导致文字重叠/截断，可在系统 DPI 设置或编辑器字体设置调整。窗口默认大小是 `1200x820`，最小尺寸 `980x680`；主题优先使用 `vista`（若系统提供）。

**章节来源**
- [app.py:18-20](file://tools/package-studio/app.py#L18-L20)
- [app.py:600-620](file://tools/package-studio/app.py#L600-L620)
- [test_ui.py:12-20](file://tools/package-studio/test_ui.py#L12-L20)

### 插件 SHA 变化导致需要重建版本

`ManifestTab.load` 会把每个插件的 `actualSha256` 与 manifest 中的 `sha256` 对比，显示「待构建」表示不一致。这意味着：只要插件文件内容变了、或者你在编辑器里做了未保存修改、或者你改过版本号，hash 就会变。

此时应重新生成/重新保存 manifest，或在打包阶段由 `cmd_build` 统一重算。如果你在 `ManifestTab` 里看到「待构建」却仍希望包内 hash 生效，需要对对应文件做一次保存或重新打包。

**章节来源**
- [app.py:140-170](file://tools/package-studio/app.py#L140-L170)
- [core.py:230-260](file://tools/package-studio/core.py#L230-L260)

### `uv.lock` 依赖管理

工坊的所有依赖由 `uv` 管理：`pyproject.toml` 声明依赖与 `python_requires`，`uv.lock` 固化版本，`pyproject.toml` 中 `[tool.uv]` 设置 `package = false`（本目录不作为独立包发布），`[tool.uv.sources]` 以 `editable = true` 映射 `bcm-plugin-sdk` 到同级目录。

典型命令：

- `uv sync` —— 同步依赖
- `uv run python app.py` —— 使用已安装的虚拟环境运行
- `uv run --project . python app.py` —— 显式指定项目根

`start.bat` / `start.sh` 内部已自动调 `uv sync`。若 `uv sync` 失败，脚本会以 warn 继续尝试用现有 `.venv` 启动（离线模式下已装依赖即可）。

**章节来源**
- [pyproject.toml:1-16](file://tools/package-studio/pyproject.toml#L1-L16)
- [start.bat:20-40](file://tools/package-studio/start.bat#L20-L40)

### 本地试跑被拒绝

README 明确说明：**本地试跑会在工坊进程内执行插件中的 Python 代码**，因此首次运行会列出将执行的插件文件并等待确认。如果工坊是以管理员/高完整性启动的，测试页签会**拒绝试跑**，需要用普通权限重新启动。这与「管理员身份」的判断正好相反——测试模块在收到高完整性时会主动阻止。

**章节来源**
- [README.md:10-20](file://tools/package-studio/README.md#L10-L20)
- [test_ui.py:1-20](file://tools/package-studio/test_ui.py#L1-L20)

## 从零到导出的完整操作步骤

下面给出一个端到端流程：**新建包 → 编写插件 → 本地校验 → 导出**。

```mermaid
sequenceDiagram
    participant U as "用户"
    participant A as "App 主窗口"
    participant C as "core.py"
    participant P as "package_tools"
    participant S as "bcm_plugin_sdk"

    U->>A: 点击 新建...
    A->>A: askdirectory 选上级目录 + askstring 输入文件夹名
    A->>C: create_package_folder(parent, name)
    C->>C: mkdir 并写入 .bcm_studio_write_test 探测
    C->>P: cmd_init(directory)
    P-->>C: 返回码 0
    C-->>A: summary(path)

    U->>A: 切换到 插件 标签页
    U->>A: 点击 新建合同插件...
    A->>S: 可视化构建器生成 check/apply 骨架
    A->>C: write_plugin_source(kind, key, name, source)
    C->>S: validate_source(source, name)
    C->>C: _register_plugin 写 manifest
    C-->>A: 返回 rel

    U->>A: 保存到 plugins/contract_xxx.py
    A->>C: save_plugin(path, file, content)
    C->>C: 写插件文件 + 更新 manifest sha256

    U->>A: 切换到 测试 标签页
    U->>A: 填写参与方 + 输入项 -> 保存 tests/cases.json
    A->>C: test_contract_case / test_package
    C->>S: runner.load_plugin_local + runner.run_contract_case
    S-->>C: result (errors/precheck/problems)
    C-->>A: 显示试跑输出

    U->>A: 切换到 校验 / 打包 标签页
    U->>A: 校验比赛包
    A->>C: validate(path)
    C->>P: check_directory(root)
    P-->>C: code + 输出

    U->>A: 打包并另存为...
    A->>C: build(path, destination)
    C->>P: cmd_build(directory, out)
    P-->>C: package.zip
    C-->>A: 刷新 manifest sha256
    A-->>U: 提示 打包成功
```

**图表来源**
- [app.py:520-570](file://tools/package-studio/app.py#L520-L570)
- [core.py:160-200](file://tools/package-studio/core.py#L160-L200)
- [core.py:500-560](file://tools/package-studio/core.py#L500-L560)
- [core.py:800-880](file://tools/package-studio/core.py#L800-L880)

步骤拆解：

1. **新建包**：点击顶部「新建…」→ 选上级目录 → 输入包文件夹名 → `core.create_package_folder` 创建目录并探测写权限 → 调用 `package_tools.cmd_init` 初始化出 baseline 文件。
2. **编写插件**：进入「插件」标签页，点击「新建合同插件…」或「新建产业插件…」，在可视化构建器填写契约/产业定义，生成 `check` / `apply` 骨架；如需手写逻辑则在右侧编辑器继续编写。
3. **本地校验**：先切到「测试」标签页，填写参与方与输入项，点击「运行当前用例」或「运行全部用例」查看 `check`/`apply`/预检输出；也可以去「校验 / 打包」标签页点「校验比赛包」做一次全量静态检查。
4. **导出**：在「校验 / 打包」标签页点「打包并另存为…」，系统保存对话框确认后，工坊内部调用 `package_tools.cmd_build`，完成后自动刷新 manifest 的 sha256 并提示成功。生成的 zip 即对外分发的「比赛包」。

**章节来源**
- [app.py:520-570](file://tools/package-studio/app.py#L520-L570)
- [core.py:160-200](file://tools/package-studio/core.py#L160-L200)
- [core.py:820-880](file://tools/package-studio/core.py#L820-L880)

## 结论

插件工坊是一个围绕「比赛包」展开的纯本地 GUI 工具：

- **轻量**：仅依赖 Python ≥ 3.11、`pyyaml`、`bcm-plugin-sdk`、`pypinyin`，无浏览器与后端。
- **透明**：所有 manifest、插件源、测试用例都是明文文件，可直接用 git 管理。
- **安全**：导入 zip 有文件数/体积/符号链接/路径越界限制；打包禁止含符号链接；写入受保护目录时会提示低完整性并给出一条清晰的修复路径。
- **一致**：manifest 的 `kind/key/name/version/file/sha` 五条信息与 UI 一一对应；SHA 变更会直观地以「待构建」提醒。
- **可恢复**：`sync_plugins` 可把磁盘上的 `plugins/*.py` 反向对齐回 manifest，避免两者脱节。

对于日常使用，记住三条关键点即可顺利上手：**用 `uv run python app.py`（Windows 双击 `start.bat`）**、**在「插件」标签页用可视化创建器生成骨架、手写校验逻辑**、**在「测试」标签页做本地试跑后再打包导出**。如果遇到写入失败，优先考虑「低完整性级别」这一最常见根因，并优先尝试「提权重启」或「修复权限」。