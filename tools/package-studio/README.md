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

直接运行 `uv run python app.py` 时，如果不是管理员，程序本身也会弹 UAC 重新拉起自己。

`start.bat` 会：

1. 检查管理员权限，不是管理员时直接弹 UAC；
2. `uv sync`；
3. 启动原生窗口，不再打开浏览器、不需要 npm。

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

目录、zip 导入、打包保存都使用系统原生文件选择框。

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
