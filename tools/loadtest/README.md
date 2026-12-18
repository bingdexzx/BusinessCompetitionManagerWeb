# 独立压测工具（单文件 .bat + 图形界面）

**只需要 Windows 的 cmd + Python 3.10+**，不依赖 Django、不装任何第三方包，
放在任意目录、从任意位置运行都可以（报告写在 bat 旁边的 `reports\loadtest`）。

## 快速开始

1. 双击 **`loadtest.bat`** → 打开图形界面：填目标网址 / 超管账号 / 密码，选模式，
   点「开始压测」；界面有实时吞吐曲线、进度与日志，跑完可点「打开报告」；
2. 也可以带参数走命令行（适合脚本/CI）：

```bat
# 按时长（默认页面行为流：按真实页面/动作成组发请求 + 长尾思考时间）
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --users 20 --duration 60 --think 1 --timeout 30 --yes

# 强制走命令行交互向导（不用图形界面）
loadtest.bat --cli

# 按请求总数（闭环，测吞吐上限）
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode requests --users 50 --requests 20000 --think 0 --timeout 30 --yes

# 固定 RPS（开环）
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode rps --rps 100 --duration 60 --users 50 --timeout 30 --yes

# 自动容量探测：自动预热 → 逐档升压 → 二分细化 → 输出服务器性能上限（默认按 RPS 加压）
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode auto --auto-start 10 --auto-factor 2 --auto-max 300 --auto-step-seconds 15 ^
  --yes

# 自动容量探测（并发用户 + 真实页面行为流）：例如「能同时撑多少学生在线操作」
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode auto --auto-dimension users --auto-start 10 --auto-max 300 ^
  --think 1 --yes

# 多阶段压力曲线：渐增 20s（0→1）→ 稳态 60s → 突发 10s（×1.5）→ 回落 20s
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode duration --users 30 --phases "渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3" --yes

# 从真实网络日志学习流量画像（近 7 天浏览器 GET 请求）
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" ^
  --mode duration --users 30 --duration 60 --learn-logs 7 --yes

# 智能分析网络日志（独立运行，不发起压测）：慢接口/错误/热点/异常 + 报告
loadtest.bat --base-url http://127.0.0.1:8000 ^
  --username full_admin --password "***" --analyze-logs 7

# 按日志分析建议一键起压（自动填 mode=auto / 起始档 / 最高档 / P95 阈值；只填未显式指定的参数）
loadtest.bat --from-analysis reports\loadtest\logs_analysis_20261218_120629.json

# 压测端多进程发压（仅 rps / auto 模式；单进程打不满或提示「压测端瓶颈」时用 2~4）
loadtest.bat --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --mode auto --client-procs 4 --yes

# 多账号池（每个虚拟用户绑定独立账号/token，按首个账号权限探测接口；可测权限过滤与限流）
loadtest.bat --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --mode duration --users 30 --duration 60 --accounts accounts.json --yes

# 可选写路径（股票资金账户 创建→修改→删除，标记 [loadtest] 并自动清理）
loadtest.bat --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --mode duration --users 10 --duration 60 --writes --write-ratio 0.1 --yes

# WebSocket 长连接压测（默认按 base-url 同源推导 ws://；开发环境可 --ws-url 指定）
loadtest.bat --mode ws --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --users 50 --duration 60 --yes

# 直接重测上次参数；会逐项询问本次参数，回车沿用；完全沿用加 --yes
loadtest.bat --last --edit
loadtest.bat --last --yes

# 从固定配置文件读取 / 另存一份
loadtest.bat --config my-loadtest.json
loadtest.bat --save-config my-loadtest.json
```

> 只要系统有 `py` 启动器或 `python` 在 PATH 里即可；脚本会优先用 `py -3`，
> 避免命中 Microsoft Store 的 python 占位符。命令行模式下参数会自动保存到
> `%USERPROFILE%\.bcm_loadtest.json`（密码不保存），下次自动载入。

## 四种模式

| 模式 | 指标 | 适合 |
| --- | --- | --- |
| `duration` 固定时长（闭环） | 稳态 QPS、P50/P95/P99 | 模拟持续在线压力，可叠加阶段曲线 |
| `requests` 固定请求数（闭环） | 完成 N 个请求的总耗时、折算 QPS | 对比处理能力上限、版本前后回归 |
| `rps` 固定 RPS（开环） | 实际完成 RPS、从计划发出时间起算的延迟 | 验证限流/超时/过载，可叠加阶段曲线 |
| `auto` 自动容量探测（多阶段自动找上限） | 每档 QPS/P95/错误率 + 容量结论 | 一次运行自动测出「服务器性能上限」与建议安全水位 |

`requests` 模式建议：`--think 0`；请求数至少 `并发 × 接口数 × 3`；固定请求数扫并发看总耗时拐点。
开环模式（`rps` 与 `auto` 的 RPS 加压方式）按「计划发出时间」算延迟，排队会体现在 P95/P99 上。

## 页面行为流（默认，更贴近真实）

旧版是均匀轮询接口或按静态权重随机抽一个接口。v2 默认改成**页面/动作组合**：
每个虚拟用户先按权重选一个动作（如「股票看盘」「合同业务」「老师巡视」），
把该动作对应的接口连续发一遍（模拟浏览器同时发起页面请求），再按思考时间分布停顿：

| 动作/页面 | 默认权重 | 思考倍率 | 覆盖接口 |
| --- | ---: | ---: | --- |
| 进入比赛（仪表盘） | 9 | ×0.8 | 比赛详情/元信息/权限/仪表盘布局/公司列表 |
| 股票看盘 | 26 | ×0.7 | 行情/同步/市场/盘口/账户/委托/详情/K线 |
| 合同业务 | 20 | ×1.2 | 合同列表/类型/增量同步/公司列表/详情/效果/台账 |
| 公司经营 | 13 | ×1.0 | 公司列表/实体表/财务报表/产业字段/区域 |
| 区域市场 | 9 | ×1.0 | 区域列表/地图概览/字段定义/详情/总览卡片/消费者需求 |
| 基础数据 | 5 | ×1.0 | 产业列表/字段 + 10 类基础数据 |
| 消息通知 | 7 | ×1.0 | 收件箱/发件箱/通讯录/比赛消息 |
| 个人中心 | 4 | ×0.8 | 当前用户/获奖/票据/奖牌/设备 |
| 队伍与财年 | 4 | ×1.0 | 队伍列表/详情/定时器/财年列表/备份 |
| 老师巡视 | 8 | ×1.0 | 比赛详情/队伍/成员/邀请/作业/比赛包/定时器/财年 |
| 日志审计 | 5 | ×1.2 | 字段日志/公司选项/审计流水/网络日志/设备/用户 |
| 结算颁奖 | 3 | ×1.0 | 结算配置/候选/结果/获奖名单/发放/奖牌管理 |
| 入口与公告 | 2 | ×0.6 | 比赛列表/版本/更新日志/商社/插件/限流配置/记录 |

- 只使用探测可用的接口；未归入动作的接口自动归到「其他接口」（权重 1）；
  `健康检查` 是探活接口，默认不参与行为流；
- **思考时间分布** `--think-dist`：`lognormal`（默认，长尾，均值 = `--think`，变异系数 0.8）、
  `uniform`（旧版 ±30% 抖动）、`fixed`（固定值）；每个动作再乘上表的思考倍率；
- 因为一个动作会连续发多个接口、才思考一次，同样的并发与思考时间下默认 QPS 会比旧版高；
- 仍然兼容 `--weights`（旧接口权重 JSON，未列出接口默认权重 1）；
- 自定义页面动作 `--journeys my-journeys.json`：

```json
{
  "journeys": [
    {"label": "看盘", "weight": 30, "think": 0.7, "requests": ["股票行情", "股票同步", "股票市场"]},
    {"label": "合同", "weight": 20, "think": 1.2, "requests": ["合同列表", "合同类型", "公司列表"]}
  ]
}
```

## 多阶段压力曲线

`--phases "名称:秒数:起始倍率-结束倍率, ..."`（倍率可只写一个数；也可省略名称写 `秒数:倍率`）。
仅 `duration` / `rps` 模式生效；总时长 = 各阶段秒数之和（此时 `--duration` 不生效）。

- `duration` 模式：倍率相对基准并发 `--users`（`0-1` 在阶段内从 0 线性涨到 1，用户按顺序逐个激活）；
  总并发池 = `ceil(users × 最大倍率)`；
- `rps` 模式：倍率相对基准 `--rps`（阶段内目标 RPS = `rps × 当前倍率`）。

示例：`--phases "渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3"`
= 20 秒渐增到 100% → 60 秒稳态 → 10 秒 1.5 倍高峰（模拟开盘/财年切换全员刷新）→ 20 秒回落到 30%。

## 自动容量探测（智能多阶段找上限）

`--mode auto` 不需要手写阶段曲线，工具自己完成「预热 → 粗扫升压 → 临界细化 → 容量结论」：

1. **预热**：按起始档位跑 `--auto-warmup-seconds`（默认 2 秒，0=关闭），让连接/缓存进入稳态，不计入档位结果；
2. **粗扫**：从 `--auto-start`（默认 10）起，每档乘以 `--auto-factor`（默认 2.0），
   直到 `--auto-max`（默认 300），每档持续 `--auto-step-seconds`（默认 15 秒）；
3. **临界细化**：粗扫找到「最后通过档 → 第一档未通过」后，在区间内二分逼近 `--auto-refine` 次
   （默认 2 次；区间已缩小到 10% 以内或次数用完即停），让上限估计更准；
4. **容量结论**：输出服务器性能上限、临界档位与触发原因、瓶颈信号、建议安全水位（上限的 80%），
   写入控制台、Markdown/HTML（「容量探测结论」一节）和 JSON（`capacity` 字段）。

**SLO 阈值自动推导**：不填 `--slo-p95`（或填 0）时，自动用预热/基线采样（`--auto-warmup-seconds`，
为 0 时按 `--auto-baseline-seconds`，默认 2s）的基线 P95 推导阈值：
`P95 阈值 = max(200ms, 基线 P95 × 3)`，错误率阈值仍用 `--slo-error-rate`（默认 1%），日志会打印
`✓ SLO 自动推导：基线 P95 Xms ×3 → 停止阈值 P95 = Yms`；显式 `--slo-p95 N` 时固定使用 N。

**上限档复测确认**（默认开启，`--no-auto-confirm` 关闭）：粗扫/细化结束后，在最后通过档位
再跑一档（`kind=confirm`，结果表显示「复测」）：
- 复测通过 → 容量结论标记 `confirmed=true`，结论追加「上限档已复测确认通过」；
- 复测失败 → 认为上限不稳定：若有更低通过档则把上限下调到该档（`confirmed=false`），
  否则返回「上限档 X 复测未通过（原因）」；
- 已达最高档位仍未触顶时同样会在最高档位复测确认。

### 两种加压方式 `--auto-dimension`

| 取值 | 含义 | 单档指标 | 适合回答 |
| --- | --- | --- | --- |
| `rps`（默认） | 开环目标 RPS 阶梯，按页面行为流折算的接口占比派发请求；`--users` 为 worker 上限（默认 100） | 实际完成 QPS（从计划发出时间算延迟） | 「服务器能撑多少 QPS」 |
| `users` | 闭环并发用户阶梯，每个虚拟用户按真实页面行为流 + 思考时间运行 | 实际完成 QPS（普通请求延迟） | 「能同时撑多少学生在线操作」 |

`users` 方式下 `--think`（默认 1.0）与 `--think-dist` 生效；起始/最高档位即用户数。

### 未通过判定（每档结束）

- 错误率超过 `--slo-error-rate`（默认 1%）；P95 超过 `--slo-p95`（默认 1000ms）；
- `rps` 方式：实际吞吐低于目标 RPS 的 90%（系统饱和）；排空超时（队列积压）；
- `users` 方式：吞吐进入平台期（QPS 较上一档提升不足 10%，再加并发也不涨 → 吞吐到顶）；
- 429 占比 > 5%（触发限流）；连接排空超时只剩个别挂起请求时视为偶发丢包忽略并注明。

停止后报告给出「容量探测结论」表：
服务器性能上限（如「约 70 RPS（实测 68.5 QPS，P95 320ms）」或「约 40 并发用户」）、
临界档位与原因、瓶颈信号（延迟超出 SLO / 服务端错误增多 / 吞吐饱和 / 触发限流等）、
建议安全水位（约 80%）。若所有档位通过且触达 `--auto-max`，会提示调高 `--auto-max` 继续探；
若首档就未通过，会提示降低 `--auto-start` 重试。

### 客户端瓶颈识别与多进程发压 `--client-procs`

Python 线程受 GIL 限制，单进程在几百 RPS 以上可能先被压测端自身打满，把「压测端瓶颈」误判成服务器上限。工具会：

- **记录压测端 CPU**（含子进程，写入报告头部「发压方式 / 压测端 CPU 核·秒/秒」与 JSON 的
  `client_cpu_seconds` / `client_cpu_ratio`）：CPU 接近饱和（每进程 ≥ 0.85 核·秒/秒）且总请求 > 0 时，
  结论会提示「压测端 CPU 接近饱和，建议提高 --client-procs 或换独立压测机复测」；
- **慢/低载判定**：开环 RPS 档位实际吞吐 < 目标 90%、但 P95 ≤ 150ms 且无错误时，未通过原因标注
  「疑似压测端瓶颈」，容量结论的瓶颈信号显示「压测端瓶颈（客户端发压能力不足，可加 --client-procs）」；
- **多进程发压 `--client-procs N`**（默认 1，1~32；仅 `rps` / `auto` 模式生效，其他模式会提示并按 1 进程运行）：
  - `rps` 模式：目标 RPS 与 worker 均分到各子进程，父进程合并全部统计后出报告；
  - `auto` 模式：按档位分片——RPS 档每进程跑 `目标/N`，并发用户档按用户数拆分（自动按余数分配），
    各子进程完成一档后回传原始统计，父进程合并后再判断阈值/细化/容量结论，报告与单进程口径一致；
  - 报告「发压方式」会注明进程数；子进程每 0.25s 向父进程回传每秒计数增量，
    多进程压测时图形界面的实时吞吐曲线与进度数字也会连续刷新（不再等档位结束才汇总）。

## 从网络日志学习流量画像

`--learn-logs DAYS`：登录后用同一超管账号查询服务器网络日志（`/api/logs/network`），
采样最近 DAYS 天**真实浏览器发起的只读请求**，生成流量画像：
接口占比（按 `路径` 归一化：数字 ID→`{id}`、股票代码→`{code}`，去掉查询串）+ 角色占比。

- 采样上限 `--log-max-rows`（默认 3000，分页每页 200 条）；
- 只保留：`GET`、2xx/3xx、浏览器 UA（`Mozilla/`）、排除 `BCM-LoadTest` UA（本工具压测流量）、
  排除 `/api/health`、`/api/auth/*`、`/api/logs/network`；无 UA 的旧版工具 / 脚本以及
  curl、python-requests 等非浏览器请求也会被过滤；
- **服务端需包含 `hasUa` / `excludeUa` 两个日志查询参数**（旧服务端会忽略参数，改由客户端过滤，
  若最近压测日志很多可能采样不到足够真实请求）；
- 画像按日志接口占比重排内置页面动作的权重（共享接口在各动作间均摊，未被动作覆盖但有流量的接口
  单独成「（零散）」动作）；开环模式按接口占比直接派发；
- 同时打印并保存日志中的角色占比（参赛代表/管理员/超级管理员，仅展示参考，本工具仍只登录单账号）；
- 画像自动保存到报告目录 `profile_YYYYMMDD_HHMMSS.json`（可用 `--profile-out` 指定），
  下次可 `--profile 该文件` 直接复用；`--learn-logs` 与 `--profile`、`--weights` 互斥。

## 智能分析网络日志

`--analyze-logs DAYS`：独立运行（不发起压测）——用超管账号分页拉取最近 DAYS 天的网络日志
（默认最多 `--analyze-max-rows 10000` 条），自动做聚合分析并生成
`logs_analysis_YYYYMMDD_HHMMSS.md / .html / .json` 报告（HTML 含每小时请求数柱状图与 5xx 标红）。

统计口径：带浏览器 UA（`Mozilla/`）的 API 请求，已排除压测流量（`BCM-LoadTest`）与
`/api/logs/network` 查询自身；包含全部方法与状态码（不只是 2xx GET）。

报告内容：

- **关键发现**：自动异常/风险识别，按 `[高] / [中] / [提示]` 排序——
  5xx 服务端错误（整体占比或集中接口）、429 限流、401+403 鉴权/权限失败、
  404 集中、慢接口（P95 ≥ 500ms 且有一定量）、长尾明显（P99/P50 > 5 且 P99 > 200ms）、
  慢请求（>`--slow-threshold-ms`，默认 1000ms）占比 ≥ 1%、流量突发（峰值分钟 ≥ 3× 平均）、
  流量集中（单接口占比 ≥ 40%）；
- **概览**：总请求、平均 QPS、峰值分钟（时间/次数/QPS）、独立用户与匿名请求、独立接口/IP、
  写请求占比、状态分布、整体延迟 P50/P95/P99/Max、慢请求数、角色占比、比赛分布、浏览器分布；
- **慢接口 Top 10**（按 P95 降序）：P50/P95/P99/Max、慢请求数、5xx；
- **热点接口 Top 15**（按请求数降序）：占比、P95、平均、5xx、慢请求；
- **状态码分布** 与 **错误接口**（4xx/5xx/429、5xx 率，按方法+归一化路径聚合）；
- **高峰时段**（请求数最高的 8 个时段及 4xx/5xx/P95）与 **活跃用户 Top 5**；
- **建议**：优先排查/优化清单，按观测峰值自动给出容量探测命令建议
  （如按峰值 ~X QPS 推算的 `--mode auto --auto-dimension rps --auto-start/--auto-max/--slo-p95`），
  并提示可配合 `--learn-logs` 生成流量画像；采样被截断时提示调大 `--analyze-max-rows` 或缩短天数。

- **过滤与分析范围**：
  - `--analyze-path 关键字`：只看路径包含关键字的接口（如 `stock` / `contracts`）；
  - `--analyze-user 用户名|userId`：只看某个用户（用户名自动查 `/api/users` 解析成 userId，查不到时客户端按用户名模糊过滤）；
  - `--cid N`：日志也按比赛过滤（仅显式传 `--cid` 时生效，不传则分析全部比赛）；
  - `--analyze-from / --analyze-to`：ISO 时间窗口（替代按 `--analyze-logs DAYS` 回溯）；过滤条件会写进报告头部与 JSON config；
- **分时均匀抽样**（默认 `--analyze-sample uniform`）：把时间窗口切成最多 24 个分片、每片限额采样，
  避免只取最新 N 条导致老数据/早期高峰被忽略；`latest` 则只取最新；报告标记采样方式与分片数；
- **与压测结果对照** `--analyze-compare-loadtest loadtest_*.json`：把日志真实流量/延迟与某次压测报告对照，
  输出「压测覆盖了多少真实接口/流量」、真实流量高但压测覆盖不足的接口、压测偏重但真实几乎无流量的接口、
  延迟差异 Top（需要压测报告含接口路径映射 `config.endpoints`，新版本报告自动带上）；
- **联动与趋势**：
  - 分析同时把其中 2xx GET 浏览器请求打包为 `profile_YYYYMMDD_HHMMSS.json`（与 `--learn-logs` 同格式），
    可直接 `--profile 该文件` 让压测按真实接口占比发压（报告概览下方与 JSON `analysis.profile` 有路径）；
  - 自动与报告目录上一份 `logs_analysis_*.json` 对比（`--analyze-baseline 文件` 指定、`--no-compare` 关闭），
    报告/控制台输出「与上次对比」：平均 QPS、峰值分钟 QPS、P50/P95/P99、5xx 率、4xx 率、慢请求占比变化，
    参数差异与接口 P95/占比变化 Top 5；健康指标变差会列出提示；
  - `--from-analysis <logs_analysis_*.json>`：用分析观测到的峰值 QPS 与 P95 自动填充
    `mode=auto`、`--auto-start`（峰值/2）、`--auto-max`（峰值×2）、`--slo-p95`（日志 P95，且 ≥200ms）、
    目标地址/账号/比赛 ID（只填未显式指定的参数，命令行显式参数优先；GUI 对应「载入分析建议…」按钮）。
  - 报告匿名化：`--anonymize` 时隐藏登录账号（`***`）与日志分析中的用户名（`用户1/用户2…`、`userId` 置空），
    对压测报告（md/html/json）与日志分析报告都生效；控制台仍显示真实账号便于操作。

```bat
:: 分析最近 7 天（默认最多 1 万条），慢请求阈值 1000ms
loadtest.bat --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --analyze-logs 7

:: 分析最近 1 天、最多 5000 条、慢请求阈值 500ms
loadtest.bat --base-url http://127.0.0.1:8000 --username full_admin --password "***" ^
  --analyze-logs 1 --analyze-max-rows 5000 --slow-threshold-ms 500
```

> 日志列表按时间倒序分页；若数据量超过 `--analyze-max-rows`，分析的是最近 N 条（报告会标注
> 「已受采样上限截断」）。图形界面里点「分析网络日志」按钮即可运行，复用流量区的
> 近 N 天 / 最多 M 条与报告目录 / HTML 选项。

## 多账号池 `--accounts`

`--accounts accounts.json`（格式 `[{"username": "...", "password": "..."}, ...]` 或 `{"accounts": [...]}`）：

- 启动时逐个登录账号池，登录失败的账号告警并跳过；全部失败则终止；
- 虚拟用户（闭环 worker / RPS worker / 容量探测档位）按编号轮流绑定账号，各自持有独立 token，
  遇 401 用各自账号重新登录——模拟多会话、独立权限与真实 token 生命周期；
- 账号池非空时，**接口探测与样本发现改用账号池第一个账号的权限**（失败才回退管理员权限），
  因此默认页面行为流只包含该账号可访问的接口；混合不同权限账号时，低权限账号访问高权限接口会返回 403
  （计入 4xx 而非 error），建议同权限账号一起用或配合 `--journeys/--weights` 限定接口；
- 账号池还有助于触发服务端按角色/账号的**限流**（超管账号会绕过限流，单账号压测测不出 429 链路）；
- 报告头部显示账号池数量与用户名（不保存密码），JSON 只记录 `accounts_count / account_usernames`。

## 可选写路径 `--writes`

默认关闭；`--writes` 开启后在闭环流程中按概率执行一次**可自清理的写事务**：
`POST 股票资金账户创建 → PATCH 改名 → DELETE 删除`（每个虚拟用户一轮一次，名称带 `[loadtest]-随机串` 标记）：

- `--write-ratio 0.1`：每轮读完页面后有 10% 概率执行写周期（1.0=每轮都写）；
- 仅 `duration` / `requests` / `auto(users)` 模式生效（`rps`/`auto(rps)`/`ws` 会提示并忽略）；与 `--client-procs` 暂不并用（会按 1 进程跑）；
- 每条写请求单独统计（`写:资金账户创建/修改/删除`，创建期望 201、修改 200、删除 200）；
- 删除失败的账户记入待清理列表，压测结束后由管理员账号兜底再删一次并打印清理结果
  （`写路径清理：待清理 N 个，已清理 M 个`）；若中途进程被强杀仍可能残留 `[loadtest]` 前缀账户，可在后台按前缀清理；
- 为什么只做资金账户 CRUD：站内信发送接口在服务端已关闭（恒 403）、股票下单可能成交不可逆、合同草稿依赖具体插件输入，
  资金账户 CRUD 是唯一通用、可标记、可自动回滚的写事务路径；仍建议只在**专用测试比赛**开启。

## WebSocket 长连接 `--mode ws` 与静态资源 `--static-paths`

**WebSocket 压测**（纯标准库实现客户端握手/掩码帧/心跳）：

- `--mode ws --users 50 --duration 60`：并发建立 `users` 条 WebSocket 连接，默认地址按 `--base-url`
  同源推导（http→ws、https→wss），路径 `--ws-path /ws/notifications`，自动拼接 `?token=<管理员 token>`；
  开发环境 WS 在独立端口时用 `--ws-url ws://127.0.0.1:8001/ws/notifications` 覆盖；
- 每条连接握手后保持在线读帧：收到文本/二进制消息计数、收到 Ping 自动回 Pong、收到 Close/断链自动重连；
- 统计：握手次数/成功/失败、握手延迟 P50/P95/P99、最大同时在线、推送消息数、Ping/Pong 数、重连/关闭次数；
- 报告含「WebSocket 结果」表；结论会提示握手失败、重连偏多或推送消息量；不做接口探测（`prepare_session` 跳过探测）。

**静态资源** `--static-paths "/,/favicon.ico"`：把这些路径追加为探测接口（请求不带比赛头，直接 GET）；
200 才保留，默认行为流里单独成为「静态资源」动作（权重 2、思考倍率 0.5），用于顺带压前端入口/静态文件。

## 报告：时序图 + 基线对比

每次运行生成三份文件到报告目录（`reports\loadtest`）：

```
loadtest_YYYYMMDD_HHMMSS.md     # 文本（可贴群/入库）
loadtest_YYYYMMDD_HHMMSS.html   # 浏览器直接打开：KPI + 时序图（内嵌 SVG）+ 表格
loadtest_YYYYMMDD_HHMMSS.json   # 机器可读快照（基线对比用）
logs_analysis_*.md/html/json    # 网络日志分析报告（--analyze-logs）
profile_*.json                  # 流量画像（--learn-logs / --analyze-logs 生成，可 --profile 复用）
```

- **时序图**：每秒完成请求数（QPS，带阶段背景带）+ 每秒延迟 P50/P95 折线；
- **阶梯结果**（auto 模式）：逐档（粗扫/细化）目标、实际 QPS、延迟、错误率与未通过原因；
- **容量探测结论**（auto 模式）：服务器性能上限、临界档位、瓶颈信号、建议安全水位；
- **流量模型**：本次使用的动作、权重占比、思考倍率与接口清单；
- **与上次对比**：默认自动找报告目录里**同模式**的上一份 JSON 报告（`--baseline 文件` 可指定，
  `--no-compare` 关闭），输出总体指标对比表、参数差异提示、接口 P95 变化 Top 5；
  综合结论里会追加「较上次基线变差」的提示。

## 参数

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `--base-url` | 目标网址（http/https） | 交互询问 |
| `--username` / `--password` | 超级管理员账号 / 密码（不保存） | 交互询问 |
| `--mode` | `duration` / `requests` / `rps` / `auto` / `ws` | 交互询问，默认 duration |
| `--users` | 并发虚拟用户数（auto 的 rps 方式为 worker 上限） | duration/requests 10，auto 100 |
| `--duration` | 持续压测秒数（有 `--phases` 时忽略） | 交互询问，默认 30 |
| `--requests` | 固定请求总数（requests 模式） | `max(100, 并发×10)` |
| `--rps` | 固定 RPS（rps 模式基准） | 交互询问，默认 50 |
| `--think` | 思考时间均值（秒） | 交互询问，默认 1.0 |
| `--think-dist` | `lognormal`（默认长尾）/ `uniform`（±30%）/ `fixed` | lognormal |
| `--phases` | 多阶段压力曲线（见上） | 不使用（稳态） |
| `--weights` | 旧接口权重 JSON：`{"接口label": 权重}`，未列出默认 1 | 不使用 |
| `--journeys` | 自定义页面动作 JSON | 内置页面行为流 |
| `--profile` | 复用已保存的流量画像 JSON | 不使用 |
| `--learn-logs DAYS` | 从网络日志学习近 DAYS 天真实流量 | 不使用 |
| `--log-max-rows` | 日志画像最多采样行数 | 3000 |
| `--profile-out` | 画像保存路径 | 报告目录 `profile_*.json` |
| `--analyze-logs DAYS` | 智能分析最近 DAYS 天网络日志并出报告（独立运行） | 不使用 |
| `--analyze-max-rows` | 日志分析最多采样行数 | 10000 |
| `--slow-threshold-ms` | 日志分析慢请求阈值（ms） | 1000 |
| `--analyze-baseline` | 日志分析与指定分析 JSON 对比 | 自动找报告目录上一份 |
| `--analyze-path` / `--analyze-user` | 日志分析按接口关键字 / 用户过滤（`--cid` 可过滤比赛） | 不过滤 |
| `--analyze-from` / `--analyze-to` | 日志分析时间窗口（ISO），替代按天回溯 | 近 DAYS 天 |
| `--analyze-sample` | 日志采样方式：`uniform`（分时均匀抽样）/ `latest` | uniform |
| `--analyze-compare-loadtest` | 日志分析与某次压测报告 `loadtest_*.json` 对照 | 不使用 |
| `--from-analysis` | 从 logs_analysis_*.json 载入峰值/P95 建议填充容量探测参数 | 不使用 |
| `--auto-dimension` | 自动容量探测加压方式：`rps`（开环）/ `users`（并发用户+页面行为流） | rps |
| `--auto-start` / `--auto-factor` / `--auto-max` | 容量探测起始档 / 每档倍率 / 最高档（RPS 或用户） | 10 / 2.0 / 300 |
| `--auto-step-seconds` | 容量探测每档秒数 | 15 |
| `--auto-refine` | 临界区间二分细化次数（0=不细化） | 2 |
| `--auto-warmup-seconds` | 探测前预热秒数（0=不预热） | 2 |
| `--slo-p95` / `--slo-error-rate` | 容量探测停止阈值（ms / %） | 不填=按基线自动推导（基线 P95×3 且 ≥200ms）/ 1 |
| `--no-auto-confirm` | 关闭容量探测结束时对上限档的复测确认 | 开启（默认会复测） |
| `--auto-baseline-seconds` | 自动推导 SLO 的基线采样秒数（预热为 0 时使用） | 2 |
| `--client-procs` | 多进程发压进程数（仅 rps / auto 模式，1~32） | 1 |
| `--accounts` | 多账号池 JSON（用户名/密码列表），虚拟用户轮流绑定独立账号 | 不使用 |
| `--writes` / `--write-ratio` | 可选写路径（股票资金账户 CRUD，自动清理）/ 每轮写概率 | 关闭 / 0.1 |
| `--static-paths` | 追加探测/压测的静态资源路径（逗号分隔） | 不使用 |
| `--ws-path` / `--ws-url` | WebSocket 连接路径 / 完整地址覆盖（ws/wss） | `/ws/notifications` / 同源推导 |
| `--anonymize` | 报告匿名化：隐藏账号名与日志分析用户名 | 关闭 |
| `--client-procs` | 多进程发压进程数（仅 rps / auto 模式，1~32） | 1 |
| `--baseline` | 与指定 JSON 报告对比 | 自动找同模式上一份 |
| `--no-compare` | 不对比 | 关闭 |
| `--timeout` | 单请求超时秒数 | 60 |
| `--cid` | 指定比赛 ID | 自动挑第一个可用比赛 |
| `--report-dir` | 报告目录（bat 默认传脚本旁 `reports\loadtest`） | 脚本旁 |
| `--insecure` | HTTPS 忽略证书校验 | 关闭 |
| `--no-html` | 不生成 HTML（仍生成 MD + JSON） | 关闭 |
| `--last` / `--edit` | 载入上次配置 / 载入后逐项询问 | 自动尝试 |
| `--yes` | 跳过参数询问和开始前确认 | 关闭 |
| `--config` / `--save-config` / `--no-save` | 读取 / 另存 / 不保存配置 | `%USERPROFILE%\.bcm_loadtest.json` |
| `--fail-on-error` | 有错误时退出码非 0（CI 门禁） | 关闭 |
| `--gui` | 打开图形界面（bat 双击默认） | 关闭 |

## 图形界面

双击 `loadtest.bat`（无参数）即打开 tkinter 窗口（标准库自带，零依赖）：

- 连接：网址、账号、密码（不回显、不保存）、比赛 ID、超时、忽略 HTTPS 证书；
- 模式与负载：五种模式切换（含 WebSocket 长连接）、并发/时长/请求数/RPS、思考均值与分布、发压进程（rps / auto 可设多进程）；
- 流量与节奏：页面行为流 / 接口权重文件；勾选「从网络日志学习真实流量」按近 N 天 / 最多 M 条生成画像；
  点「分析网络日志」生成分析报告（复用同样的天数 / 采样行数 / 报告目录设置），
  点「载入分析建议…」选 `logs_analysis_*.json` 自动填入模式/起始/最高档/P95 阈值；
- 多阶段压力曲线：表格增删阶段（名称/秒数/起始倍率/结束倍率），可一键「填入示例」；
- 自动容量探测与 SLO 阈值：加压方式（目标 RPS / 并发用户）、起始档位、倍率、最高档位、
  每档秒数、细化次数、预热秒数、P95 阈值（留空=按基线自动推导）、错误率阈值、上限档复测确认；
- 输出：报告目录、生成 HTML、与上次同模式报告对比、开启写路径、报告匿名化；
  账号池文件（浏览 JSON）、静态资源、WS 路径；
- 运行时显示进度条、实时吞吐柱状图、日志框；可「停止」（等待在途请求结束）、完成后「打开报告」；
- 表单参数保存到 `%USERPROFILE%\.bcm_loadtest.json`（与命令行共用，密码不保存）。

## 结果能代表生产吗？

**不能直接等同。** 这是「当前环境 + 当前数据 + 只读接口」的压测，适合相对比较与瓶颈定位，
不适合直接当作生产 SLO 结论。v2 相比旧版更接近真实：页面成组请求、长尾思考、阶段突增、
可按真实日志占比重排流量；但仍然：

| 维度 | 本工具 | 真实生产 |
| --- | --- | --- |
| 账号 | 单个超管账号，权限/缓存/连接全共享 | 大量不同角色账号各自会话与权限 |
| 请求 | 只读 GET；开环模式为接口级 | 读写混合、写事务与锁竞争 |
| 链路 | 直连 Django（可能绕过 nginx/TLS/PgBouncer） | 反向代理/证书/连接池/网络延迟 |
| 并发 | 单个/多个压测进程（`--client-procs`）的线程池 | 多入口、长连接、WebSocket、限流/WAF |
| 数据 | 开发库小、缓存热 | 生产库大、冷热不均 |

它**能**发现：单接口明显慢、N+1/慢 SQL、版本前后吞吐/延迟回归、多并发下的吞吐拐点、
阶段突增下的长尾与错误、按真实访问占比时的热点接口。**不能**回答：写事务锁竞争、
「生产 1000 人在线会不会卡」之类的绝对容量问题（需独立压测机 + 同构 staging + 生产量级数据）。

## 压测哪些接口

登录后按以下范围**自动探测**，只保留返回 200 的只读接口（全部 GET，不写数据）：

- **全局**：健康检查、比赛列表、当前用户、版本、更新日志、我的获奖/票据/奖牌/设备、
  收件箱/发件箱/通讯录、商社、用户、插件注册表、网络日志、设备、限流配置/记录、奖牌管理；
- **比赛**：比赛详情/meta/权限/仪表盘、公司、队伍、成员、邀请、作业、合同类型/列表/增量、
  产业与产业字段、比赛包、财年、区域/地图概览/区域字段、消费者需求、股票行情/同步/市场/盘口/
  委托/账户、字段日志、审计流水、结算配置/候选/结果、获奖名单/发放、定时器、比赛消息；
- **数据管理**：fuels、warehouses、vehicles、maps、materials、products、parts、
  infrastructures、tech_tree、production_lines；
- **详情样本**：先取列表第一条，再探测公司实体表/财务报表/产业字段/区域、合同详情/效果/台账、
  区域详情/总览卡片、财年备份、股票详情/K 线、队伍详情。

> 取不到样本或接口返回 403/404 时自动跳过；可用接口数量、跳过原因会在控制台输出。
> 完整环境可覆盖约 65~80 个只读接口。

## 报告怎么看

- **总体**：总请求、QPS、错误数/错误率（连接失败 + 5xx；4xx 不计入 error 但列入状态码）、
  P50/P95/P99；P95 <200ms 健康，200–500ms 关注，>500ms 偏高；P99 远高于 P50（>5×）说明排队/长尾；
- **分接口**：找 P95 最高的接口优先看；`状态码` 里出现 429 说明限流、403 说明权限、5xx 说明服务端异常；
- **时序图 / 阶梯结果**：看延迟何时抬升、QPS 是否打满目标；拐点看「最后通过档位」；
- **流量模型**：确认本次实际按什么动作/占比在发请求（`--learn-logs` 后占比来自真实日志）；
- **与上次对比**：先看「参数差异」是否一致，再看指标变化与接口 P95 Top 5；
- **结论与建议**：自动给出的阈值判断、容量拐点、对比回归与排查提示。

## 实现说明（维护用）

- `loadtest.py`：核心（探测、行为流、阶段、自动容量探测/复测、多进程发压、多账号池、可选写路径、
  WebSocket 长连接、静态资源、日志画像、网络日志分析、统计与报告）；
- `loadtest_gui.py`：tkinter 图形界面（复用 loadtest.py，无需第三方库）；
- `loadtest.bat` 是**单文件版**：前半段是批处理（找 Python → 用 PowerShell 把内嵌的
  `loadtest.py` / `loadtest_gui.py` 源码抽到 `%TEMP%` 执行 → 删除临时目录），后半段依次是两份源码；
- 修改源码后运行 `python build_bat.py` 重新生成 `.bat`；
- 自测：`python test_loadtest.py`（标准库 unittest，含本地模拟服务端端到端用例）；
- 报告目录不可写时（如 bat 放在只读位置），会自动退回 `%USERPROFILE%\bcm_loadtest_reports`。

## 注意

- 只读压测（全 GET），不会创建/修改/删除数据；请求带 `BCM-LoadTest/2.0` UA 与随机 `X-Trace-Id`，
  便于在服务端网络日志里识别与过滤压测流量；
- 默认 10 并发 × 30s，建议先小规模试跑再逐步加压；
- 压测时后端请用 `run_servers.py --no-reload`（开发热重载会中途重启 worker，长尾数据不准）；
- 超管密码不要写进脚本/仓库，建议交互输入；
- `--learn-logs` 需要服务端日志接口支持 `hasUa` / `excludeUa` 过滤（本仓库新版已支持）；
  旧服务端会退回客户端过滤，最近压测日志很多时可能只采到少量真实请求。
