# 商赛辅助办赛系统前端（BusinessCompetitionManagerWebFrontend）

BCM 商务竞争管理系统的 Web 前端：Vue 3 + TypeScript + Vite，负责登录鉴权、按比赛上下文的业务页面、
K 线与股票同步、工具箱与设计系统。后端说明见根目录 [README](../README.md)。

## 技术栈

- Vue 3.5 + Vite 8 + TypeScript 6
- Element Plus 2.14（组件与图标）+ Pinia 4 + Vue Router 5
- ECharts 6（行情图表）、Konva 10 / vue-konva 4（地图画布）
- 测试：Vitest 4（jsdom）+ Playwright

## 环境要求

- Node.js `^22.18.0 || >=24.12.0`（见 `package.json` 的 `engines`）
- npm（仓库使用 `package-lock.json`）
- 本地后端已按根目录 [docs/开发与运维.md](../docs/开发与运维.md) 启动：
  HTTP `127.0.0.1:8000`（waitress），WebSocket `127.0.0.1:8001`（daphne）

## 本地开发

```sh
npm ci
npm run dev          # http://localhost:5173
```

开发代理（`vite.config.ts`）：`/api` → `VITE_API_TARGET`（默认 `http://localhost:8000`），
`/ws` → `VITE_WS_TARGET`（默认 `ws://localhost:8001`，`ws: true`）。
需要覆盖时复制 `.env.example` 为 `.env` 修改。

## 脚本

| 命令 | 说明 |
| --- | --- |
| `npm run dev` | 开发服务器（5173） |
| `npm run build` | `run-p type-check build-only`（类型检查 + 生产构建到 `dist/`） |
| `npm run build-only` | 仅 Vite 构建 |
| `npm run preview` | 预览构建产物 |
| `npm run type-check` | `vue-tsc --build` |
| `npm run lint` | oxlint + ESLint（均带 `--fix`） |
| `npm run format` | Prettier（`src/`） |
| `npm run test:unit` | Vitest 单元测试（`src/**/__tests__/*.spec.ts`） |
| `npm run test:e2e` | 构建前端并通过 Django 独立测试库运行多角色办赛验收，首次使用见[环境准备](../docs/开发与运维.md#多角色办赛验收) |

## 目录结构

```
src/
  api/            # 接口封装（client.ts、index.ts、filesApi.ts 等）
  assets/styles/  # variables.scss（设计令牌）+ global.scss（原语与 Element Plus 覆盖）
  components/     # 通用组件（common/、layout/、competition/）与 PageHeader / MobileCards
  composables/    # useBreakpoint、useMotion、useNotifications、useStockSync、useCatalog 等
  router/         # 路由与页面标题
  stores/         # Pinia（auth）
  utils/          # 格式化、错误、K 线工具、deleteConfirm、chartTheme/themeColors 等
  views/          # 业务页面（含 data-management/、tools/）
  version.ts      # APP_VERSION（须与后端 settings.APP_VERSION 一致，否则 /api/version 版本守卫硬封锁）
e2e/              # Playwright 测试目录
```

## 设计规范与审查

- **设计契约**：[DESIGN.md](DESIGN.md)——令牌、组件矩阵、响应式与已知偏差；改设计前先改令牌与契约。
- **规范细节**：[docs/UI设计规范.md](../docs/UI设计规范.md)（信息展示、动效、布局与无障碍、文案细则）。
- 扫描配置：`design.qa.yaml`（前端截图/代码审计）；审查报告在 `.design-qa/`。
