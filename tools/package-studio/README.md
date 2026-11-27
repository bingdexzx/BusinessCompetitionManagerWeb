# BCM 比赛包工坊

本地图形化制作比赛包，独立于 BCM 主系统：不连主系统数据库，不写主系统数据。

- 后端：FastAPI，复用 `tools/package-tools` 的校验与打包逻辑；
- 前端：Vue 3 + Element Plus + CodeMirror 6；
- 工作区：直接读写本机选中的比赛包目录，可导入/导出 zip；目录与保存位置使用系统选择框，不需要手输路径；
- 默认只监听 `127.0.0.1:8765`，不要暴露到公网。

## 启动

首次：

```powershell
cd tools/package-studio
uv sync
cd web
npm install
npm run build
cd ..
uv run python server.py
```

> `start.bat` 会先检查管理员权限，不是管理员时直接弹出 UAC；拒绝提权则无法写入受保护目录。

或直接双击 `start.bat`（Windows）/ 执行 `bash start.sh`：会 `uv sync`，前端未构建时自动
`npm install && npm run build`，然后打开 http://127.0.0.1:8765。

> 目录/文件选择框由本机服务弹出（tkinter），所以浏览器和服务必须在同一台机器。
>
> Python 依赖用 **uv** 管理：`pyproject.toml` + `uv.lock`，不要用 pip/requirements。
> 前端依赖仍由 npm 管理（`web/package-lock.json`）。

## 功能

- **包信息**：manifest 表单、插件清单、哈希一致性显示；
- **插件**：新建合同/产业插件、CodeMirror Python 编辑器、保存/删除；
- **产业 / 合同表**：可视化编辑 `sheets/industries.xlsx`、`sheets/contracts.xlsx`；
- **基础数据**：10 类数据表（fuels/warehouses/...）的创建与网格编辑；
- **仪表盘**：`dashboard.json` JSON 编辑器；
- **区域字段**：`region-fields.json` JSON 编辑器；
- **校验 / 打包**：复用 package-tools 校验，通过后下载 zip；
- **导入 zip**：解压到新目录后反向编辑。

## 目录

```
tools/package-studio/
├── server.py            # FastAPI 服务 + 静态前端
├── pyproject.toml       # uv 依赖
├── uv.lock
├── start.bat / start.sh
└── web/                 # Vue 3 前端
    ├── src/
    └── dist/            # 构建产物（start 脚本自动生成）
```

## 开发模式

```powershell
# 终端 1：后端
cd tools/package-studio
uv run python server.py --reload

# 终端 2：前端（Vite 5174，代理 /api 到 8765）
cd tools/package-studio/web
npm run dev
```

访问 http://127.0.0.1:5174 。

## 校验/打包说明

- 校验会执行 `tools/package-tools` 的检查：manifest 结构、sha256、插件 AST/常量、
  表头与交叉引用、dashboard、region-fields；
- 打包会重新计算 manifest 里的 sha256，生成 zip 并直接下载；
- 工作区里的 manifest 会被更新（这是预期行为，便于下次继续编辑）。

## 限制

- 表格是轻量网格，不提供 Excel 公式计算；公式请写在产业插件 `FIELDS.formula`；
- 仪表盘/区域字段目前是 JSON 编辑器，不是拖拽设计器；
- 仅本机使用：服务绑定 127.0.0.1，选择的工作区路径拥有本机文件读写权限；
- 插件运行仍由 BCM 引擎注入 `ctx`/`Effect`，本工具只负责静态校验与打包。
