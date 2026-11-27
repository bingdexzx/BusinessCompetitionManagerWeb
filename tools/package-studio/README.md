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
| 插件 | 左侧插件列表，右侧 Python 编辑器；新建合同/产业插件、保存/删除 |
| 产业 / 合同表 | 选择 `industries.xlsx` / `contracts.xlsx`，双击单元格编辑，增删行列 |
| 基础数据 | 10 类基础表创建与网格编辑 |
| 仪表盘 | `dashboard.json` 编辑器 + 示例 |
| 区域字段 | `region-fields.json` 编辑器 + 示例 |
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
├── app.py            # Tkinter 界面
├── core.py           # 工作区/插件/表格/校验/打包逻辑
├── pyproject.toml    # uv 依赖
├── uv.lock
├── start.bat
└── start.sh
```

## 说明

- 表格是轻量网格，不计算 Excel 公式；公式写在产业插件 `FIELDS.formula`；
- 仪表盘/区域字段目前是 JSON 编辑器，不是拖拽设计器；
- 打包会重新计算 manifest 里的 sha256，并更新工作区的 manifest；
- 插件运行仍由 BCM 引擎注入 `ctx/Effect`，本工具只负责静态校验与打包；
- 若写入受保护目录失败，请用 `start.bat` 提权启动。
